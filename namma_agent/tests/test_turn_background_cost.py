"""Phase 15.4 (BUG-27) — the model calls a turn causes after its reply is saved
(the memory writer, the chat title, compaction, skill capture, the chat's summary)
are added to that reply's footer.

Live check 2 (2026-12-13, gpt-4.1-mini): every footer matched OpenAI's numbers for
its own calls, but the footers added up to about 91% of the bill — 21 memory,
title and summary calls ($0.0054) belonged to no turn.
"""
from __future__ import annotations

import queue
import threading
from types import SimpleNamespace

import pytest

from namma_agent.core import pricing, usage
from namma_agent.core.agent import Agent
from namma_agent.core.memory import Database
from namma_agent.core.persona import load_persona
from namma_agent.core.providers.base import LLMResponse, Provider, ToolCall
from namma_agent.core.tools import ToolRegistry


class ScriptedProvider(Provider):
    name = "scripted"

    def __init__(self, responses, model="claude-sonnet-5-5"):
        super().__init__(model=model)
        self._responses = list(responses)
        self.ledgers = []  # the turn ledger each call ran under

    def is_available(self):
        return True

    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        self.ledgers.append(usage.current_ledger())
        resp = self._responses.pop(0)
        resp.model = self.model
        if stream and on_token and resp.content:
            on_token(resp.content)
        return resp


def _u(inp=0, out=0, read=0, write=0):
    return {"input_tokens": inp, "output_tokens": out, "cache_read_tokens": read,
            "cache_write_tokens": write}


def _cost(model, u):
    return pricing.cost_usd(model, u)


@pytest.fixture(autouse=True)
def _clean():
    pricing.set_overrides({})
    yield
    pricing.set_overrides({})
    usage.set_sink(None)
    usage.set_turn_listener(None)


def _rows(db, turn_id):
    return db.conn.execute(
        "SELECT kind, model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens "
        "FROM usage_log WHERE turn_id=?", (turn_id,)).fetchall()


def _agent(db, provider, registry=None):
    """An agent and the list of ledgers its calls ran under; after the turn, the
    last one is the turn's ledger — what the memory writer, compaction and skill
    capture are handed (tests above check each hand-off)."""
    agent = Agent(provider, registry or ToolRegistry(), db, load_persona())
    agent.inr_per_usd = 85.0
    return agent, provider.ledgers


def test_a_memory_call_after_the_reply_is_added_to_that_reply():
    db = Database(":memory:")
    usage.set_sink(db)
    heard = []
    usage.set_turn_listener(heard.append)
    agent, queued = _agent(
        db, ScriptedProvider([LLMResponse(content="Hello.", usage=_u(1000, 100, 4000))]))
    result = agent.process_turn("hi")
    before = db.session_turns(result.session_id)[-1]
    assert before["meta"]["tokens"] == 1100

    # Later, on the memory writer's thread, under the ledger the turn handed it.
    mem = ScriptedProvider([LLMResponse(content="[]", usage=_u(300, 50))], model="claude-haiku-5-5")
    done = threading.Event()

    def worker():
        with usage.use_ledger(queued[-1]), usage.usage_scope("memory"):
            mem.generate([{"role": "user", "content": "x"}])
        done.set()
    threading.Thread(target=worker).start()
    assert done.wait(5)

    meta = db.session_turns(result.session_id)[-1]["meta"]
    turn_cost = _cost("claude-sonnet-5-5", _u(1000, 100, 4000))
    mem_cost = _cost("claude-haiku-5-5", _u(300, 50))
    assert meta["tokens"] == 1100 + 350
    assert meta["by_kind"]["memory"] == {"calls": 1, "tokens": 350, "cost": pytest.approx(mem_cost)}
    assert meta["background"]["tokens"] == 350
    assert meta["cost"] == pytest.approx(turn_cost + mem_cost)
    assert meta["cost_inr"] == pytest.approx(round((turn_cost + mem_cost) * 85, 2))
    # The reply's own share now includes the background work it caused (BUG-27),
    # so the Usage page total matches the footers.
    assert meta["own_tokens"] == 1100 + 350
    assert meta["own_cost"] == pytest.approx(turn_cost + mem_cost)
    # The usage rows of this prompt add up to the footer, background included.
    rows = _rows(db, meta["usage_id"])
    assert {r["kind"] for r in rows} == {"turn", "memory"}
    assert sum(r["input_tokens"] + r["output_tokens"] + r["cache_write_tokens"]
               for r in rows) == meta["tokens"]
    # Open chats are told, so the footer updates without a reload.
    assert heard and heard[-1]["assistant_turn_id"] == before["id"]
    assert heard[-1]["session_id"] == result.session_id
    assert heard[-1]["stats"]["tokens"] == 1450


def test_the_memory_writer_hands_the_turn_to_its_worker():
    """The real writer queues the exchange with the turn's ledger and its worker
    thread runs the extraction under it."""
    from namma_agent.core.engram.writer import EngramWriter

    w = EngramWriter.__new__(EngramWriter)
    w._lock, w._worker, w._q = threading.Lock(), None, queue.Queue()
    seen = []
    w.process = lambda text, reply, source, explicit=False: seen.append(usage.current_ledger())
    ledger, tok = usage.open_ledger()
    try:
        w._enqueue("I live in Pune", "Noted.", "chat:x", False)
    finally:
        usage.close_ledger(tok)
    w._enqueue("no turn here", "", "manual", True)
    w._q.join()
    assert seen == [ledger, None]


def test_skill_capture_runs_in_the_turns_context():
    from namma_agent.core.skill_capture import SkillCapture

    sc = SkillCapture.__new__(SkillCapture)
    sc._lock, sc._running = threading.Lock(), False
    sc.should_consider = lambda tools: True
    seen = []
    sc.capture = lambda tools: seen.append(usage.current_ledger())
    ledger, tok = usage.open_ledger()
    try:
        thread = sc.consider(["read_file", "write_file"])
    finally:
        usage.close_ledger(tok)
    thread.join(5)
    assert seen == [ledger]


def test_a_sub_agents_later_call_reaches_its_parents_reply_too():
    """A child turn saved inside the parent's turn: a later call under the child's
    ledger goes to the child's reply AND (if the parent is saved too) the parent's."""
    db = Database(":memory:")
    usage.set_sink(db)
    child_prov = ScriptedProvider([LLMResponse(content="child done", usage=_u(200, 20))],
                                  model="claude-haiku-5-5")
    child_ledgers = child_prov.ledgers
    child = Agent(child_prov, ToolRegistry(), db, load_persona())
    child.usage_kind = "delegate"
    reg = ToolRegistry()
    reg.register("delegate_task", "run a sub-agent", {"type": "object", "properties": {}},
                 lambda a: child.process_turn("sub goal").content)
    parent = Agent(ScriptedProvider([
        LLMResponse(content="", tool_calls=[ToolCall(id="d", name="delegate_task", args={})],
                    usage=_u(1000, 100)),
        LLMResponse(content="All done.", usage=_u(1000, 100)),
    ]), reg, db, load_persona())
    result = parent.process_turn("big job")
    parent_meta = db.session_turns(result.session_id)[-1]["meta"]
    assert parent_meta["tokens"] == 2200 + 220

    later = ScriptedProvider([LLMResponse(content="ok", usage=_u(40, 10))], model="claude-haiku-5-5")
    with usage.use_ledger(child_ledgers[0]), usage.usage_scope("memory"):
        later.generate([{"role": "user", "content": "x"}])
    assert db.session_turns(result.session_id)[-1]["meta"]["tokens"] == 2200 + 220 + 50
    child_turn = db.conn.execute(
        "SELECT meta FROM turns WHERE role='assistant' AND content='child done'").fetchone()
    import json
    assert json.loads(child_turn["meta"])["tokens"] == 220 + 50


def test_a_reply_without_sub_agents_keeps_its_own_line_in_the_breakdown():
    """Live check 3: a plain reply saves no by_kind; the first background call
    made one with only the title and memory, so the tooltip lost "this reply"."""
    db = Database(":memory:")
    sid = db.create_session()
    tid = db.add_turn(sid, "assistant", "hi", meta={"tokens": 9747, "calls": 1, "cost": 0.004})
    db.add_turn_usage(tid, kind="title", usage=_u(120, 6), cost=0.00005)
    stats = db.add_turn_usage(tid, kind="memory", usage=_u(700, 5), cost=0.0003)
    assert stats["by_kind"]["turn"] == {"calls": 1, "tokens": 9747, "cost": 0.004}
    assert set(stats["by_kind"]) == {"turn", "title", "memory"}
    assert stats["tokens"] == 9747 + 126 + 705


def test_an_unpriced_background_call_marks_the_cost_partial():
    db = Database(":memory:")
    sid = db.create_session()
    tid = db.add_turn(sid, "assistant", "hi", meta={"tokens": 100, "cost": 0.001})
    stats = db.add_turn_usage(tid, kind="title", model="mystery-1", usage=_u(10, 5), cost=None)
    assert stats["tokens"] == 115 and stats["cost"] == pytest.approx(0.001)
    assert stats["cost_partial"] is True and stats["unpriced"] == ["mystery-1"]
    assert db.add_turn_usage(9999, kind="title", usage=_u(1, 1), cost=0.0) is None
    assert db.add_turn_usage(tid, kind="title", usage=_u(), cost=0.0) is None


def _service(responses, model="claude-haiku-5-5"):
    from namma_agent.service import NammaAgentService
    return NammaAgentService(config={"persona": "core", "conversation": {}},
                             provider=ScriptedProvider(responses, model=model),
                             registry=ToolRegistry(), db=Database(":memory:"))


def test_the_chat_title_is_added_to_the_first_reply():
    svc = _service([LLMResponse(content="Homemade Pizza Dough", usage=_u(120, 8))])
    events = []
    svc.broadcast.subscribe(lambda e, p: events.append((e, p)))
    sid = svc.db.create_session()
    svc.db.add_turn(sid, "user", "how do I make pizza dough?")
    reply = svc.db.add_turn(sid, "assistant", "Mix flour, water, yeast and salt.",
                            meta={"tokens": 1000, "cost": 0.002, "usage_id": "abc123"})
    assert svc.auto_title(sid) == "Homemade Pizza Dough"
    meta = svc.db.session_turns(sid)[-1]["meta"]
    assert meta["tokens"] == 1128 and meta["by_kind"]["title"]["calls"] == 1
    assert meta["cost"] == pytest.approx(0.002 + _cost("claude-haiku-5-5", _u(120, 8)))
    assert [r["kind"] for r in _rows(svc.db, "abc123")] == ["title"]
    sent = [p for e, p in events if e == "turn_usage"]
    assert sent and sent[-1]["assistant_turn_id"] == reply and sent[-1]["session_id"] == sid


def test_a_chats_summary_is_added_to_its_last_reply():
    svc = _service([LLMResponse(content="They planned a trip.", usage=_u(500, 40))])
    sid = svc.db.create_session()
    svc.db.add_turn(sid, "user", "plan a trip to Goa")
    svc.db.add_turn(sid, "assistant", "Day 1: beaches.", meta={"tokens": 10})
    svc.db.add_turn(sid, "user", "and day 2?")
    last = svc.db.add_turn(sid, "assistant", "Day 2: forts.", meta={"tokens": 20, "usage_id": "t2"})

    def summarize(turns):
        with usage.usage_scope("summary"):
            return svc.provider.generate([{"role": "user", "content": "summarize"}]).content
    svc.registry._summarize_turns = summarize
    assert svc._summarize_pending(limit=5) == 1
    meta = {t["id"]: t["meta"] for t in svc.db.session_turns(sid) if t["role"] == "assistant"}
    assert meta[last]["tokens"] == 20 + 540 and meta[last]["by_kind"]["summary"]["calls"] == 1
    assert "background" not in (next(m for i, m in meta.items() if i != last) or {})


# -- reconciliation: provider-shaped usage → the footer, exactly ------------------

def test_reconcile_anthropic_with_cache():
    from namma_agent.core.providers.anthropic_provider import AnthropicProvider
    ap = AnthropicProvider.__new__(AnthropicProvider)
    ap.name, ap.model = "anthropic", "claude-sonnet-5-5"
    raw = SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")], stop_reason="end_turn",
                          usage=SimpleNamespace(input_tokens=1200, output_tokens=300,
                                                cache_read_input_tokens=9000,
                                                cache_creation_input_tokens=800))
    u = ap._parse_blocks(raw).usage
    st = Agent(ScriptedProvider([LLMResponse(content="ok", usage=u)]), ToolRegistry(),
               Database(":memory:"), load_persona()).process_turn("x").stats
    # Sonnet 5.5: $2 in, $10 out, $0.10 cache read, cache write 1.25 × input.
    assert st["tokens"] == 1200 + 300 + 800 and st["cached"] == 9000
    assert st["cost"] == pytest.approx((1200 * 2 + 300 * 10 + 9000 * 0.10 + 800 * 2.5) / 1e6)


def test_reconcile_openai_with_cached_tokens():
    """Live check 2's numbers for one call: prompt 27,873 of which 27,136 cached."""
    from namma_agent.core.providers.openai_compat import OpenAICompatProvider
    pricing.set_overrides({"gpt-4.1-mini": {"input": 0.4, "output": 1.6, "cache_read": 0.1}})
    raw = SimpleNamespace(prompt_tokens=27873, completion_tokens=117,
                          prompt_tokens_details=SimpleNamespace(cached_tokens=27136))
    u = OpenAICompatProvider._usage(raw)
    assert u == {"input_tokens": 737, "output_tokens": 117, "cache_read_tokens": 27136}
    st = Agent(ScriptedProvider([LLMResponse(content="ok", usage=u)], model="gpt-4.1-mini"),
               ToolRegistry(), Database(":memory:"), load_persona()).process_turn("x").stats
    assert st["tokens"] == 737 + 117 and st["cached"] == 27136
    # Saved to 6 places: $0.003196 — the footer live check 2 showed as $0.0032.
    assert st["cost"] == pytest.approx((737 * 0.4 + 117 * 1.6 + 27136 * 0.1) / 1e6, abs=1e-6)


def test_reconcile_a_turn_with_two_sub_agents_and_background_calls():
    """The whole prompt: its own loop, two sub-agents, then a memory and a title
    call — the saved footer equals the sum of every usage row it caused."""
    db = Database(":memory:")
    usage.set_sink(db)
    children = [Agent(ScriptedProvider([LLMResponse(content=f"child {i}", usage=_u(300 + i, 30))],
                                       model="claude-haiku-5-5"), ToolRegistry(), db, load_persona())
                for i in range(2)]
    for c in children:
        c.usage_kind = "delegate"
    reg = ToolRegistry()
    calls = iter(children)
    reg.register("delegate_task", "run a sub-agent", {"type": "object", "properties": {}},
                 lambda a: next(calls).process_turn("goal").content)
    agent, queued = _agent(db, ScriptedProvider([
        LLMResponse(content="", tool_calls=[ToolCall(id="a", name="delegate_task", args={}),
                                            ToolCall(id="b", name="delegate_task", args={})],
                    usage=_u(1000, 100, 2000)),
        LLMResponse(content="Both done.", usage=_u(900, 80, 2500)),
    ]), registry=reg)
    result = agent.process_turn("two jobs")
    bg = ScriptedProvider([LLMResponse(content="[]", usage=_u(250, 20)),
                           LLMResponse(content="Title", usage=_u(90, 6))], model="claude-haiku-5-5")
    with usage.use_ledger(queued[-1]):
        with usage.usage_scope("memory"):
            bg.generate([])
        with usage.usage_scope("title"):
            bg.generate([])
    meta = db.session_turns(result.session_id)[-1]["meta"]
    rows = _rows(db, meta["usage_id"])
    assert sorted(r["kind"] for r in rows) == ["delegate", "delegate", "memory", "title",
                                               "turn", "turn"]
    assert meta["tokens"] == sum(r["input_tokens"] + r["output_tokens"] + r["cache_write_tokens"]
                                 for r in rows)
    assert meta["cached"] == sum(r["cache_read_tokens"] for r in rows)
    assert meta["cost"] == pytest.approx(sum(
        _cost(r["model"], {k: r[k] for k in ("input_tokens", "output_tokens",
                                             "cache_read_tokens", "cache_write_tokens")})
        for r in rows), abs=2e-6)  # each saved cost is rounded to 6 places
    assert set(meta["by_kind"]) == {"turn", "delegate", "memory", "title"}


def _footer_total(db):
    """What the user sees under the top-level replies (sub-agent sessions aside)."""
    import json
    rows = db.conn.execute(
        "SELECT t.meta FROM turns t JOIN sessions s ON s.id=t.session_id "
        "WHERE t.role='assistant' AND t.meta IS NOT NULL").fetchall()
    return [json.loads(r["meta"]) for r in rows]


def test_usage_page_total_equals_the_footers_with_sub_agents_and_background():
    """BUG-27: the Usage page summed each reply's own loop only, so the memory,
    title and summary calls added to a footer after the reply never reached it."""
    db = Database(":memory:")
    usage.set_sink(db)
    children = [Agent(ScriptedProvider([LLMResponse(content=f"child {i}", usage=_u(300 + i, 30))],
                                       model="claude-haiku-5-5"), ToolRegistry(), db, load_persona())
                for i in range(2)]
    for c in children:
        c.usage_kind = "delegate"
    reg = ToolRegistry()
    calls = iter(children)
    reg.register("delegate_task", "run a sub-agent", {"type": "object", "properties": {}},
                 lambda a: next(calls).process_turn("goal").content)
    agent, queued = _agent(db, ScriptedProvider([
        LLMResponse(content="", tool_calls=[ToolCall(id="a", name="delegate_task", args={}),
                                            ToolCall(id="b", name="delegate_task", args={})],
                    usage=_u(1000, 100, 2000)),
        LLMResponse(content="Both done.", usage=_u(900, 80, 2500)),
    ]), registry=reg)
    result = agent.process_turn("two jobs")
    child_ledger = children[0].provider.ledgers[0]
    bg = ScriptedProvider([LLMResponse(content="[]", usage=_u(250, 20)),
                           LLMResponse(content="Title", usage=_u(90, 6)),
                           LLMResponse(content="[]", usage=_u(40, 4))], model="claude-haiku-5-5")
    with usage.use_ledger(queued[-1]):
        with usage.usage_scope("memory"):
            bg.generate([])
        with usage.usage_scope("title"):
            bg.generate([])
    # A late call under a sub-agent's ledger reaches both footers; counted once.
    with usage.use_ledger(child_ledger), usage.usage_scope("memory"):
        bg.generate([])

    parent = db.session_turns(result.session_id)[-1]["meta"]
    stats = db.usage_stats(days=7)["total"]
    assert stats["tokens"] == parent["tokens"]
    assert stats["cached"] == parent["cached"]
    assert stats["cost"] == pytest.approx(parent["cost"], abs=5e-6)
    assert stats["cost_partial"] is False
    assert stats["turns"] == 3          # the reply and its two sub-agents' replies


def test_usage_page_cost_for_turns_saved_before_own_cost():
    """Rows saved before own_cost: a plain reply's cost counts; one with
    sub-agents can't be split, so it's left out and the total is marked partial."""
    db = Database(":memory:")
    sid = db.create_session()
    db.add_turn(sid, "assistant", "a", meta={"tokens": 100, "own_tokens": 100, "cost": 0.01})
    db.add_turn(sid, "assistant", "b", meta={"tokens": 900, "own_tokens": 300, "cost": 0.05,
                                             "by_kind": {"turn": {}, "delegate": {}}})
    total = db.usage_stats(days=7)["total"]
    assert total["tokens"] == 400
    assert total["cost"] == pytest.approx(0.01)
    assert total["cost_partial"] is True
