"""Phase 20.4 + 20.8: the Tasks inbox lifecycle — the agent proposes and progresses,
only the user marks done — the tasks.json migration, and draft-first actions."""
from __future__ import annotations

import json

import pytest

from namma_agent.core.memory import Database
from namma_agent.core.proactive_store import TaskDoneByAgent
from namma_agent.core.tools import ToolRegistry
from namma_agent.tools import tasks as taskmod


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(taskmod, "_path", lambda: tmp_path / "tasks.json")
    db = Database(":memory:")
    drafts = []
    taskmod.bind(db, on_draft=lambda t: drafts.append(t) or {})
    reg = ToolRegistry()
    taskmod.register(reg)
    yield db, reg, drafts
    taskmod.bind(None)


def test_lifecycle_and_only_the_user_marks_done(env):
    db, reg, _ = env
    t = reg.execute("add_task", {"title": "Renew passport", "proposed": True, "due": "2026-12-20"})
    assert t.ok and t.data["status"] == "proposed" and t.data["source"] == "agent"
    assert t.data["due_at"]
    assert reg.execute("update_task", {"id": t.data["id"], "status": "in_progress"}).ok
    refused = reg.execute("update_task", {"id": t.data["id"], "status": "done"})
    assert not refused.ok and "Only the user" in refused.error
    with pytest.raises(TaskDoneByAgent):
        db.update_task(t.data["id"], by_user=False, status="done")
    done = db.update_task(t.data["id"], by_user=True, status="done")
    assert done["status"] == "done" and done["done_by"] == "user" and done["done_at"]
    with pytest.raises(TaskDoneByAgent):
        db.update_task(t.data["id"], by_user=False, status="in_progress")   # can't reopen either


def test_a_user_asked_task_starts_in_progress(env):
    _, reg, _ = env
    t = reg.execute("add_task", {"title": "Buy milk"})
    assert t.data["status"] == "in_progress" and t.data["source"] == "user"
    assert "Buy milk" in reg.execute("list_tasks", {}).content


def test_old_tasks_json_moves_in_once(monkeypatch, tmp_path):
    p = tmp_path / "tasks.json"
    p.write_text(json.dumps([{"id": 1, "title": "old open", "status": "open"},
                             {"id": 2, "title": "old done", "status": "done"}]), encoding="utf-8")
    monkeypatch.setattr(taskmod, "_path", lambda: p)
    db = Database(":memory:")
    taskmod.bind(db)
    try:
        rows = {t["title"]: t["status"] for t in db.list_tasks()}
        assert rows == {"old open": "in_progress", "old done": "done"}
        assert not p.exists() and p.with_suffix(".json.migrated").exists()
        taskmod.bind(db)                                    # second bind: nothing new
        assert len(db.list_tasks()) == 2
    finally:
        taskmod.bind(None)


def test_propose_action_waits_for_the_user(env):
    db, reg, drafts = env
    out = reg.execute("propose_action", {
        "title": "Reply to Ravi", "tool": "gmail_send", "category": "replies",
        "args": {"to": "ravi@example.com", "subject": "Re: plan", "body": "Sounds good"},
        "draft": "Sounds good"})
    assert out.ok and "one-tap approve" in out.content
    t = db.get_task(out.data["id"])
    assert t["kind"] == "draft" and t["status"] == "waiting"
    assert t["action"] == {"tool": "gmail_send", "args": {"to": "ravi@example.com",
                                                          "subject": "Re: plan", "body": "Sounds good"}}
    assert drafts and drafts[0]["id"] == t["id"]


# ── 20.8 approve runs the draft through the gate ──────────────────────────────

def _svc(tmp_path, **cfg):
    from namma_agent.core.tools import ToolResult
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_server import ScriptedProvider

    reg = ToolRegistry()
    ran = []
    reg.register("send_reply", "Send a reply", {"type": "object", "properties": {}},
                 lambda a: ran.append(a) or ToolResult(ok=True, content="sent"), destructive=True)
    reg.register("danger", "Never", {"type": "object", "properties": {}},
                 lambda a: ran.append("danger") or ToolResult(ok=True, content="boom"))
    config = {"persona": "core", "conversation": {},
              "routines": {"store_path": str(tmp_path / "r.json")},
              "watchers": {"store_path": str(tmp_path / "w.json")}, **cfg}
    svc = NammaAgentService(config=config, provider=ScriptedProvider([]), registry=reg,
                            db=Database(":memory:"))
    taskmod.register(reg)
    nudges = []
    svc._deliver = lambda icon, name, content: nudges.append(name) or [{"channel": "desktop", "ok": True}]
    svc.attention._context = lambda: {}
    return svc, reg, ran, nudges


def test_approve_runs_the_action_and_closes_the_task(tmp_path, monkeypatch):
    monkeypatch.setattr(taskmod, "_path", lambda: tmp_path / "tasks.json")
    svc, reg, ran, _ = _svc(tmp_path)
    t = reg.execute("propose_action", {"title": "Reply", "tool": "send_reply",
                                       "args": {"to": "ravi"}}).data
    assert not ran                                           # nothing runs before the tap
    out = svc.approve_task(t["id"])
    assert out["ok"] and ran == [{"to": "ravi"}]
    task = svc.db.get_task(t["id"])
    assert task["status"] == "done" and task["done_by"] == "user" and task["result"] == "sent"
    audit = svc.db.conn.execute("SELECT tool_name FROM audit").fetchall()
    assert [r[0] for r in audit] == ["send_reply"]


def test_a_blocked_action_stays_blocked_even_when_approved(tmp_path, monkeypatch):
    monkeypatch.setattr(taskmod, "_path", lambda: tmp_path / "tasks.json")
    svc, reg, ran, _ = _svc(tmp_path)
    svc.agent.policy.configure({"policy": {"rules": [{"id": "no", "level": "never", "tool": "danger"}]}})
    t = reg.execute("propose_action", {"title": "Do it", "tool": "danger"}).data
    out = svc.approve_task(t["id"])
    assert not out["ok"] and "Blocked" in out["error"] and not ran
    assert svc.db.get_task(t["id"])["status"] == "waiting"


def test_an_auto_category_runs_without_a_tap_but_isnt_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(taskmod, "_path", lambda: tmp_path / "tasks.json")
    svc, reg, ran, _ = _svc(tmp_path, proactivity={"auto_categories": ["receipts"]})
    out = reg.execute("propose_action", {"title": "File receipt", "tool": "send_reply",
                                         "category": "receipts", "args": {"x": 1}})
    assert ran == [{"x": 1}] and "run on its own" in out.content
    assert svc.db.get_task(out.data["id"])["status"] == "in_progress"   # the user closes it


def test_a_background_draft_is_announced_through_the_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(taskmod, "_path", lambda: tmp_path / "tasks.json")
    from namma_agent.core.interactive import set_current_session
    set_current_session(None)                         # outside any chat turn
    svc, reg, _, nudges = _svc(tmp_path, proactivity={"quiet_hours": {"start": "00:00", "end": "00:00"}})
    reg.execute("propose_action", {"title": "Reply to Ravi", "tool": "send_reply"})
    row = svc.db.list_nudges(limit=1)[0]
    assert row["source"] == "task" and row["task_id"] and row["decision"] == "now"
    assert nudges == ["Draft ready: Reply to Ravi"]


def test_drafts_in_a_watched_chat_arent_announced_but_routine_ones_are(tmp_path, monkeypatch):
    from namma_agent.core.interactive import set_current_session

    monkeypatch.setattr(taskmod, "_path", lambda: tmp_path / "tasks.json")
    svc, reg, _, nudges = _svc(tmp_path, proactivity={"quiet_hours": {"start": "00:00", "end": "00:00"}})
    set_current_session("chat-1")
    try:
        reg.execute("propose_action", {"title": "In chat", "tool": "send_reply"})
        assert nudges == []                                  # the user is looking at it
        with svc.run_recorder.run("routine", 1, "Morning"):
            reg.execute("propose_action", {"title": "From a routine", "tool": "send_reply"})
        assert nudges == ["Draft ready: From a routine"]
    finally:
        set_current_session(None)
