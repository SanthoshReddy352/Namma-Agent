"""Phase 15.2 (BUG-25) — sub-agents finish their work and report honestly.

Owner's app, 2026-12-12: 8 of 37 runs ended partial at a parent-chosen 8 steps;
delegate_task still read "ok", so the parent redid the work or delegated the same
goal again.
"""
from __future__ import annotations

import itertools

import pytest

from namma_agent.core.delegation import MIN_CHILD_STEPS, _same_goal
from namma_agent.core.providers.base import LLMResponse, ToolCall
from namma_agent.tests.test_delegation import _wire

_ids = itertools.count()


def _searcher(goal, messages, tools):
    """Searches forever — except when asked for its report (the wrap-up round)."""
    last = messages[-1]
    if last.get("role") == "user" and "Do not call any more tools" in str(last.get("content")):
        return LLMResponse(content="Found A and B. Still missing: C.")
    if last.get("role") == "user" and "CONTINUE: you stopped" in str(last.get("content", "")):
        return LLMResponse(content="Finished: A, B and C.")
    return LLMResponse(content="", tool_calls=[ToolCall(id=f"c{next(_ids)}",
                                                        name="web_search", args={})])


def _rounds(prov):
    return sum(1 for c in prov.calls if "web_search" in c["tools"])


def test_a_small_requested_step_budget_is_raised_to_the_floor(tmp_path):
    reg, mgr, prov, *_ = _wire(_searcher, config={"delegation": {"max_steps": 40}},
                               tmp_path=tmp_path)
    reg.execute("delegate_task", {"goal": "dig deep", "budget": {"max_steps": 8}})
    # 15 tool rounds + 1 wrap-up round, not 8.
    assert len(prov.calls) == MIN_CHILD_STEPS + 1


def test_a_child_at_its_limit_writes_a_report_instead_of_a_canned_note(tmp_path):
    reg, *_ = _wire(_searcher, tmp_path=tmp_path)
    r = reg.execute("delegate_task", {"goal": "dig deep"})
    res = r.data["results"][0]
    assert res["status"] == "partial" and res["exit_reason"] == "step_limit"
    assert res["summary"] == "Found A and B. Still missing: C."
    assert "tool-step limit" not in res["summary"]


def test_partial_result_tells_the_parent_to_resume_not_redo(tmp_path):
    reg, *_ = _wire(_searcher, tmp_path=tmp_path)
    r = reg.execute("delegate_task", {"goal": "dig deep"})
    rid = r.data["results"][0]["id"]
    assert "NOT FINISHED" in r.content
    assert f'resume="{rid}"' in r.content


def test_resume_continues_the_same_session_with_a_bigger_budget(tmp_path):
    reg, mgr, prov, db, *_ = _wire(_searcher, tmp_path=tmp_path)
    first = reg.execute("delegate_task", {"goal": "dig deep"}).data["results"][0]
    old = db.get_run(first["id"])
    second = reg.execute("delegate_task", {"resume": first["id"]})
    res = second.data["results"][0]
    assert second.ok and res["status"] == "completed"
    assert res["summary"] == "Finished: A, B and C."
    new = db.get_run(res["id"])
    assert new["child_session_id"] == old["child_session_id"]
    assert new["meta"]["resumed_from"] == first["id"]
    assert new["meta"]["budget"]["max_steps"] == old["meta"]["step_limit"] * 2
    # The resumed child saw its earlier report in its history.
    history = "\n".join(str(m.get("content")) for m in prov.calls[-1]["messages"])
    assert "Still missing: C" in history


def test_only_unfinished_runs_can_be_resumed(tmp_path):
    reg, *_ = _wire(lambda g, m, t: LLMResponse(content="done"), tmp_path=tmp_path)
    rid = reg.execute("delegate_task", {"goal": "easy"}).data["results"][0]["id"]
    r = reg.execute("delegate_task", {"resume": rid})
    assert not r.ok and "only a partial" in r.error
    r = reg.execute("delegate_task", {"resume": "nope"})
    assert not r.ok and "no sub-agent run" in r.error


def test_delegating_the_same_goal_again_suggests_resume(tmp_path):
    from namma_agent.core.interactive import set_current_session
    reg, mgr, prov, db, *_ = _wire(_searcher, tmp_path=tmp_path)
    sid = db.create_session()
    set_current_session(sid)
    try:
        first = reg.execute("delegate_task", {"goal": "Compare BGMI tournaments in 2026"})
        rid = first.data["results"][0]["id"]
        again = reg.execute("delegate_task", {"goal": "compare bgmi tournaments 2026"})
        assert not again.ok and f'resume="{rid}"' in again.error
        other = reg.execute("delegate_task", {"goal": "find cricket scores"})
        assert other.ok
    finally:
        set_current_session(None)


@pytest.mark.parametrize("a,b,same", [
    ("Compare BGMI tournaments in 2026", "compare bgmi tournaments 2026!", True),
    ("research Qdrant pricing", "research Milvus pricing", False),
    ("", "x", False),
])
def test_same_goal(a, b, same):
    assert _same_goal(a, b) is same


def test_child_errors_are_saved_on_the_run(tmp_path):
    def boom(goal, messages, tools):
        raise RuntimeError("provider exploded")

    reg, mgr, prov, db, *_ = _wire(boom, tmp_path=tmp_path)
    r = reg.execute("delegate_task", {"goal": "x"})
    res = r.data["results"][0]
    assert res["status"] == "failed"
    assert "provider exploded" in db.get_run(res["id"])["error"]


def test_a_child_uses_the_parents_rupee_rate(tmp_path, monkeypatch):
    """Live check: the parent's footer showed ₹ but its sub-agents' turns saved none."""
    import namma_agent.core.agent as agent_mod
    made = []
    real = agent_mod.Agent

    class Recording(real):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            made.append(self)
    reg, mgr, *_ = _wire(lambda g, m, t: LLMResponse(content="done"), tmp_path=tmp_path)
    mgr.parent_agent.inr_per_usd = 85.0
    monkeypatch.setattr(agent_mod, "Agent", Recording)    # children are built after this
    reg.execute("delegate_task", {"goal": "x"})
    assert made and all(a.inr_per_usd == 85.0 for a in made)
