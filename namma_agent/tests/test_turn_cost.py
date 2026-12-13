"""Phase 15.4 (BUG-27) — a turn's footer shows its real tokens and cost, sub-agents
included.

Owner report, 2026-12-12: the token stats were often wrong, there was no cost, and
what the sub-agents spent was never added to the turn.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from namma_agent.core import pricing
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

    def is_available(self):
        return True

    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        resp = self._responses.pop(0)
        resp.model = self.model
        return resp


def _u(inp=0, out=0, read=0, write=0):
    return {"input_tokens": inp, "output_tokens": out, "cache_read_tokens": read,
            "cache_write_tokens": write}


@pytest.fixture(autouse=True)
def _no_overrides():
    pricing.set_overrides({})
    yield
    pricing.set_overrides({})


# -- prices -------------------------------------------------------------------

def test_builtin_price_and_longest_key_wins():
    # Opus 5.5: $4 in / $20 out / $0.20 cache read — not Opus 5's $5 / $25.
    cost = pricing.cost_usd("claude-opus-5-5", _u(1_000_000, 1_000_000, 1_000_000))
    assert cost == pytest.approx(4 + 20 + 0.20)
    assert pricing.cost_usd("claude-opus-5", _u(1_000_000)) == pytest.approx(5)


def test_default_cache_rates_are_derived_from_input():
    # Sonnet 4.6 has no explicit cache rates: read 10%, write 125% of $3.
    cost = pricing.cost_usd("claude-sonnet-4-6", _u(read=1_000_000, write=1_000_000))
    assert cost == pytest.approx(0.3 + 3.75)


def test_long_prompt_rate():
    small = pricing.cost_usd("claude-haiku-5-5", _u(50_000, 1_000))
    big = pricing.cost_usd("claude-haiku-5-5", _u(150_000, 1_000))
    assert small == pytest.approx((50_000 * 0.10 + 1_000 * 0.50) / 1e6)
    assert big == pytest.approx((150_000 * 0.50 + 1_000 * 2.50) / 1e6)


def test_unknown_model_has_no_cost_until_configured():
    assert pricing.cost_usd("gpt-5-mini", _u(1000, 1000)) is None
    pricing.set_overrides({"gpt-5-mini": {"input": 0.25, "output": 2},
                           "broken": {"input": "x"}, "half": {"input": 1}})
    assert pricing.cost_usd("openai/gpt-5-mini", _u(1_000_000, 1_000_000)) == pytest.approx(2.25)
    assert pricing.price_for("broken") is None and pricing.price_for("half") is None


def test_config_overrides_builtin():
    pricing.set_overrides({"claude-opus-5-5": {"input": 1, "output": 1}})
    assert pricing.cost_usd("claude-opus-5-5", _u(1_000_000)) == pytest.approx(1)


# -- the turn's ledger ---------------------------------------------------------

def test_turn_stats_sum_every_step_with_cost():
    reg = ToolRegistry()
    reg.register("noop", "noop", {"type": "object", "properties": {}}, lambda a: "ok")
    prov = ScriptedProvider([
        LLMResponse(content="", tool_calls=[ToolCall(id="a", name="noop", args={})],
                    usage=_u(1000, 100, 5000, 200)),
        LLMResponse(content="Done.", usage=_u(500, 300, 6000)),
    ])
    db = Database(":memory:")
    agent = Agent(prov, reg, db, load_persona())
    result = agent.process_turn("go")
    st = result.stats
    assert st["usage"] == _u(1500, 400, 11000, 200)
    assert st["tokens"] == 1500 + 400 + 200
    assert st["cached"] == 11000
    expected = (1500 * 2 + 400 * 10 + 11000 * 0.10 + 200 * 2.5) / 1e6
    assert st["cost"] == pytest.approx(expected)
    assert st["calls"] == 2
    # Saved with the reply, so the footer survives a reload.
    meta = db.session_turns(result.session_id)[-1]["meta"]
    assert meta["cost"] == pytest.approx(expected) and meta["tokens"] == 2100


def test_unknown_model_cost_is_none_not_zero():
    prov = ScriptedProvider([LLMResponse(content="hi", usage=_u(10, 5))], model="mystery-1")
    result = Agent(prov, ToolRegistry(), Database(":memory:"), load_persona()).process_turn("x")
    assert result.stats["cost"] is None
    assert result.stats["unpriced"] == ["mystery-1"]
    assert result.stats["tokens"] == 15


def test_sub_agent_spend_is_added_to_the_parent_turn():
    db = Database(":memory:")
    child_prov = ScriptedProvider([LLMResponse(content="child done", usage=_u(2000, 1000))],
                                  model="claude-haiku-5-5")
    child = Agent(child_prov, ToolRegistry(), db, load_persona())
    child.usage_kind = "delegate"

    reg = ToolRegistry()
    reg.register("delegate_task", "run a sub-agent", {"type": "object", "properties": {}},
                 lambda a: child.process_turn("sub goal").content)
    parent_prov = ScriptedProvider([
        LLMResponse(content="", tool_calls=[ToolCall(id="d", name="delegate_task", args={})],
                    usage=_u(1000, 100)),
        LLMResponse(content="All done.", usage=_u(1000, 100)),
    ])
    parent = Agent(parent_prov, reg, db, load_persona())
    result = parent.process_turn("big job")
    st = result.stats
    assert st["tokens"] == 2200 + 3000
    assert st["own_tokens"] == 2200
    assert set(st["by_kind"]) == {"turn", "delegate"}
    assert st["by_kind"]["delegate"]["tokens"] == 3000
    child_cost = (2000 * 0.10 + 1000 * 0.50) / 1e6
    parent_cost = (2000 * 2 + 200 * 10) / 1e6
    assert st["cost"] == pytest.approx(parent_cost + child_cost)
    # Usage totals count each loop once (the child's turn is saved on its own).
    assert db.usage_stats(days=7)["total"]["tokens"] == 2200 + 3000


def test_gemini_thinking_tokens_count_as_output():
    from namma_agent.core.providers.google_provider import GoogleProvider
    usage = SimpleNamespace(prompt_token_count=100, cached_content_token_count=40,
                            candidates_token_count=10, thoughts_token_count=25)
    resp = SimpleNamespace(candidates=[], usage_metadata=usage)
    gp = GoogleProvider.__new__(GoogleProvider)
    gp.name, gp.model = "google", "gemini-x"
    out = gp._parse(resp)
    assert out.usage["output_tokens"] == 35
    assert out.usage["input_tokens"] == 60


def test_openai_compat_estimates_missing_stream_usage():
    from namma_agent.core.providers.openai_compat import _estimate_usage
    u = _estimate_usage([{"role": "user", "content": "x" * 400}], None, "y" * 80)
    assert u["estimated"] is True and u["output_tokens"] == 20 and u["input_tokens"] >= 100


# -- turn and run ids, rupees, the price editor (2026-12-13) --------------------

def test_every_usage_row_of_a_prompt_shares_its_turn_id():
    """A prompt's own calls and its sub-agent's calls carry one turn id; the
    sub-agent's also carry its run id, and the rows add up to the footer."""
    from namma_agent.core import usage

    db = Database(":memory:")
    usage.set_sink(db)
    try:
        child_prov = ScriptedProvider([LLMResponse(content="child done", usage=_u(2000, 1000))],
                                      model="claude-haiku-5-5")
        child = Agent(child_prov, ToolRegistry(), db, load_persona())
        child.usage_kind = "delegate"

        def delegate(_args):
            with usage.run_scope("run-42"):
                return child.process_turn("sub goal").content

        reg = ToolRegistry()
        reg.register("delegate_task", "run a sub-agent", {"type": "object", "properties": {}},
                     delegate)
        parent = Agent(ScriptedProvider([
            LLMResponse(content="", tool_calls=[ToolCall(id="d", name="delegate_task", args={})],
                        usage=_u(1000, 100)),
            LLMResponse(content="All done.", usage=_u(1000, 100)),
        ]), reg, db, load_persona())
        result = parent.process_turn("big job")
    finally:
        usage.set_sink(None)
    turn_id = result.stats["usage_id"]
    rows = db.conn.execute("SELECT kind, run_id, input_tokens, output_tokens FROM usage_log "
                           "WHERE turn_id=?", (turn_id,)).fetchall()
    assert len(rows) == 3
    assert {r["run_id"] for r in rows if r["kind"] == "delegate"} == {"run-42"}
    assert {r["run_id"] for r in rows if r["kind"] == "turn"} == {None}
    assert sum(r["input_tokens"] + r["output_tokens"] for r in rows) == result.stats["tokens"]


def test_cost_in_rupees_when_a_rate_is_set():
    agent = Agent(ScriptedProvider([LLMResponse(content="hi", usage=_u(1_000_000, 0))]),
                  ToolRegistry(), Database(":memory:"), load_persona())
    agent.inr_per_usd = 85.0
    st = agent.process_turn("hello").stats
    assert st["cost"] == pytest.approx(2.0)          # Sonnet 5.5: $2 per M input
    assert st["cost_inr"] == pytest.approx(170.0)


def test_no_rupees_without_a_rate_or_a_price():
    agent = Agent(ScriptedProvider([LLMResponse(content="hi", usage=_u(1000, 0))],
                                   model="mystery-model"),
                  ToolRegistry(), Database(":memory:"), load_persona())
    agent.inr_per_usd = 85.0
    assert "cost_inr" not in agent.process_turn("hello").stats


def test_price_editor_validates_the_table():
    assert pricing.clean_table({"gpt-5-mini": {"input": "0.25", "output": 2}}) == {
        "gpt-5-mini": {"input": 0.25, "output": 2.0}}
    with pytest.raises(ValueError, match="both needed"):
        pricing.clean_table({"x": {"input": 1}})
    with pytest.raises(ValueError, match="negative"):
        pricing.clean_table({"x": {"input": -1, "output": 1}})
    with pytest.raises(ValueError, match="number"):
        pricing.clean_table({"x": {"input": "cheap", "output": 1}})


def test_saving_prices_replaces_the_table(tmp_path):
    """Removing a row in Settings really removes it (no deep merge)."""
    from namma_agent.config import replace_config_key, update_config
    base = tmp_path / "config.yaml"
    base.write_text("pricing: {}\n", encoding="utf-8")
    update_config({"pricing": {"a": {"input": 1, "output": 2}, "b": {"input": 1, "output": 2}}},
                  path=str(base))
    merged = replace_config_key("pricing", {"b": {"input": 3, "output": 4}}, path=str(base))
    assert merged["pricing"] == {"b": {"input": 3, "output": 4}}
