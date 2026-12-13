"""Phase 20 over HTTP: Settings → Proactivity (validated save, feedback, focus,
reset, brief now) and the Tasks view (only the user's PATCH marks done; a
commitment the user confirms becomes an Engram node)."""
from __future__ import annotations

import pytest

from namma_agent.core.memory import Database


@pytest.fixture
def env(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from namma_agent.core.tools import ToolRegistry
    from namma_agent.server.api import create_app
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_server import ScriptedProvider
    from namma_agent.tools import tasks as taskmod

    monkeypatch.setattr(taskmod, "_path", lambda: tmp_path / "tasks.json")
    svc = NammaAgentService(config={"persona": "core", "conversation": {},
                                    "routines": {"store_path": str(tmp_path / "r.json")},
                                    "watchers": {"store_path": str(tmp_path / "w.json")}},
                            provider=ScriptedProvider([]), registry=ToolRegistry(),
                            db=Database(":memory:"))
    svc.attention._deliver = lambda c: [{"channel": "desktop", "ok": True, "error": ""}]
    svc.attention._context = lambda: {}
    svc.proactive.sources = {}
    events = []
    svc.broadcast.subscribe(lambda e, p: events.append((e, p)))
    yield svc, TestClient(create_app(svc)), events
    taskmod.bind(None)


def test_settings_save_is_validated_and_persisted(env):
    svc, c, _ = env
    bad = c.put("/api/proactivity", json={"quiet_hours": {"start": "25:00", "end": "07:00"},
                                          "daily_budget": "lots"}).json()
    assert bad["ok"] is False and len(bad["errors"]) == 2
    assert "proactivity" not in svc.config
    ok = c.put("/api/proactivity", json={"daily_budget": 3, "brief": {"location": "Mysuru"},
                                         "auto_categories": ["Receipts", " "]}).json()
    assert ok["ok"] and ok["settings"]["daily_budget"] == 3 and ok["budget"] == 3
    assert ok["settings"]["brief"]["morning"] == "08:00"            # merged, not replaced
    assert ok["settings"]["brief"]["location"] == "Mysuru"
    assert svc.config["proactivity"]["auto_categories"] == ["receipts"]


def test_nudges_feedback_focus_reset_and_brief(env):
    svc, c, events = env
    svc._deliver_watcher("Price drop", "₹1,999")
    nudge = c.get("/api/proactivity").json()["nudges"][0]
    assert nudge["why"] and any(e == "nudge" for e, _ in events)
    out = c.post(f"/api/proactivity/nudges/{nudge['id']}/feedback", json={"outcome": "not_useful"}).json()
    assert out["ok"] and out["weight"] < 1.0
    assert c.post("/api/proactivity/nudges/x/feedback", json={"outcome": "meh"}).json()["ok"] is False
    assert c.post("/api/proactivity/focus", json={"on": True, "minutes": 30}).json()["focus"] is True
    assert c.post("/api/proactivity/weights/reset", json={}).json()["weights"] == []
    assert svc.attention.weight("watcher") == 1.0
    brief = c.post("/api/proactivity/brief", json={"slot": "evening"}).json()
    assert brief["ok"] and brief["title"].startswith("Evening brief")


def test_tasks_crud_and_only_the_user_closes(env):
    svc, c, _ = env
    t = c.post("/api/tasks", json={"title": "Pay rent", "due": "2026-12-31"}).json()["task"]
    assert t["status"] == "in_progress" and t["due_at"]
    done = c.patch(f"/api/tasks/{t['id']}", json={"status": "done"}).json()["task"]
    assert done["status"] == "done" and done["done_by"] == "user"
    assert c.get("/api/tasks").json()["recently_done"][0]["id"] == t["id"]
    assert c.patch("/api/tasks/999", json={"status": "done"}).status_code == 404
    assert c.post(f"/api/tasks/{t['id']}", json={"status": "bogus"}).json()["ok"] is False
    assert c.delete(f"/api/tasks/{t['id']}").json()["ok"]


def test_confirming_a_commitment_remembers_it_and_dismissing_forgets(env):
    svc, c, _ = env
    t = svc.db.add_task("Send the deck", kind="commitment", status="proposed", direction="mine",
                        who="Ravi", source_ref="m1:send-the-deck", source="commitment")
    out = c.patch(f"/api/tasks/{t['id']}", json={"status": "in_progress"}).json()["task"]
    eid = out["action"]["engram_id"]
    item = svc.engram.store.get_item(eid)
    assert "I promised Ravi to Send the deck" in item["text"]
    assert item["source"] == "commitment:m1:send-the-deck"
    c.patch(f"/api/tasks/{t['id']}", json={"status": "dismissed"})
    assert svc.engram.store.get_item(eid).get("expired_at")


def test_phone_dnd_is_focus_that_lapses_and_never_ends_yours(env):
    svc, c, _ = env
    clock = [1000.0]
    svc.attention._clock = lambda: clock[0]
    out = c.post("/api/proactivity/device", json={"dnd": True}).json()
    assert out["focus"] is True and out["focus_source"] == "phone"
    clock[0] += 21 * 60                                         # the phone went quiet
    assert svc.attention.focus_active() is False
    svc.set_focus(True, 30)
    c.post("/api/proactivity/device", json={"dnd": False})
    assert svc.attention.focus_source() == "you"


def test_opening_a_runs_result_counts_as_opened(env):
    svc, c, _ = env
    with svc.run_recorder.run("routine", 7, "Morning news") as run:
        svc._deliver_routine("Morning news", "headlines")
    row = svc.db.nudge_for_run(run.id)
    assert row is not None and row["run_id"] == run.id
    out = c.post(f"/api/proactivity/runs/{run.id}/opened").json()
    assert out["ok"] and out["nudge"]["feedback"] == "opened"
    assert c.post("/api/proactivity/runs/nope/opened").json()["ok"] is False
    assert c.get("/api/proactivity/brief/latest").json() == {"brief": None}
    c.post("/api/proactivity/brief", json={"slot": "morning"})
    assert c.get("/api/proactivity/brief/latest").json()["brief"]["source"] == "brief"
