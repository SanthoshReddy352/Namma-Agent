"""Phase 16.9 — the automation_history tool reads recorded runs: "did my morning
brief run today?", "why did the price watcher fail?". Offline: an in-memory
database with seeded runs and a fixed clock."""
from __future__ import annotations

from datetime import datetime

import pytest

from namma_agent.core.automation_history import (
    describe_run,
    history_report,
    period_start,
    register_automation_history_tool,
)
from namma_agent.core.memory import Database
from namma_agent.core.tools import ToolRegistry

# Sat 12 Dec 2026, 10:00 local time — runs are seeded relative to it.
NOW = datetime(2026, 12, 12, 10, 0).timestamp()
HOUR = 3600


def _seed(db, kind, aid, name, status, hours_ago, secs=1.0, **kw):
    started = NOW - hours_ago * HOUR
    rid = db.start_automation_run(kind, aid, name, trigger=kw.pop("trigger", "schedule"),
                                  started_at=started)
    db.finish_automation_run(rid, status, finished_at=started + secs, **kw)
    return rid


@pytest.fixture
def db():
    d = Database(":memory:")
    _seed(d, "routine", 1, "Morning brief", "succeeded", 2, 12.4,
          summary="Two meetings, one moved to 3 pm.", tool_steps=3,
          tokens_in=8800, tokens_out=540, cost=0.0037, session_id="sess-1",
          delivery=[{"channel": "telegram", "ok": True, "error": ""},
                    {"channel": "whatsapp", "ok": False, "error": "not ready"}])
    _seed(d, "routine", 1, "Morning brief", "failed", 26, 1.3,
          error="401 invalid api key")
    _seed(d, "watcher", 4, "Price watcher", "failed", 5, 0.4,
          trigger="event", error="page returned HTTP 503")
    _seed(d, "watcher", 4, "Price watcher", "gated_out", 30, 0.7, trigger="event",
          gate_decision="ignore", gate_reason="price moved by only 0.1%")
    _seed(d, "reminder", 7, "Call the bank", "succeeded", 1, 0.2)
    _seed(d, "routine", 2, "Weekly review", "missed", 24 * 9, 0,
          summary="The app was not running at this time.")
    return d


def _automations():
    return [
        {"kind": "routine", "id": 1, "name": "Morning brief", "enabled": True,
         "runs": 2, "success_rate": 0.5, "next_run_at": NOW + 22 * HOUR},
        {"kind": "routine", "id": 2, "name": "Weekly review", "enabled": False,
         "paused_reason": "Paused after 3 failed runs in a row", "runs": 1},
        {"kind": "routine", "id": 3, "name": "Evening digest", "enabled": True, "runs": 0,
         "next_run_at": NOW + 9 * HOUR},
        {"kind": "watcher", "id": 4, "name": "Price watcher", "enabled": True, "runs": 2},
    ]


def test_period_start_today_is_local_midnight():
    assert period_start("today", NOW) == datetime(2026, 12, 12).timestamp()
    assert period_start("24h", NOW) == NOW - 86400
    assert period_start("all", NOW) is None


def test_did_my_morning_brief_run_today(db):
    ok, text, data = history_report(db, {"name": "morning brief", "period": "today"},
                                    _automations, now=NOW)
    assert ok
    assert "Morning brief (routine #1) · on · 2 runs recorded, 50% ok" in text
    assert "next run tomorrow 08:00" in text
    assert "succeeded · today 08:00 · took 12.4 s" in text
    assert "telegram delivered, whatsapp FAILED (not ready)" in text
    # Yesterday's failure is outside "today". (Look for its error text, not just
    # "401": a run's random id can contain those digits — a chance CI failure.)
    assert "invalid api key" not in text
    assert [r["status"] for r in data["runs"]] == ["succeeded"]


def test_why_did_the_price_watcher_fail(db):
    ok, text, data = history_report(db, {"name": "price", "status": "failed"},
                                    _automations, now=NOW)
    assert ok and len(data["runs"]) == 1
    assert "Price watcher (watcher): FAILED · today 05:00" in text
    assert "on a change" in text
    assert "error: page returned HTTP 503" in text


def test_gate_reason_is_shown_for_filtered_runs(db):
    _, text, _ = history_report(db, {"kind": "watcher"}, now=NOW)
    assert "filtered out (not worth telling you)" in text
    assert "gate decided: ignore — price moved by only 0.1%" in text


def test_no_filter_lists_every_kind_newest_first(db):
    _, text, data = history_report(db, {}, now=NOW)
    assert [r["kind"] for r in data["runs"]] == ["reminder", "routine", "watcher",
                                                 "routine", "watcher"]
    # The missed run 9 days ago is outside the default 7 days.
    assert "Weekly review" not in text
    _, text, data = history_report(db, {"period": "all"}, now=NOW)
    assert "missed (the app was not running)" in text


def test_paused_and_never_run_automations_are_explained(db):
    _, text, _ = history_report(db, {"name": "weekly"}, _automations, now=NOW)
    assert "PAUSED: Paused after 3 failed runs in a row" in text
    assert "No recorded runs for “weekly” in the last 7 days." in text
    assert "Try period 'all'" in text
    _, text, _ = history_report(db, {"name": "evening"}, _automations, now=NOW)
    assert "Evening digest (routine #3) · on · no runs recorded yet · next run today 19:00" in text


def test_unknown_name_lists_the_known_automations(db):
    ok, text, data = history_report(db, {"name": "stock alert"}, _automations, now=NOW)
    assert ok and data["runs"] == []
    assert "No recorded runs for “stock alert”" in text
    assert "Known automations:" in text and "Price watcher" in text and "Evening digest" in text


def test_run_id_gives_full_detail(db):
    run = db.list_automation_runs(kind="routine", status="succeeded")[0]
    ok, text, data = history_report(db, {"run_id": run["id"], "name": "ignored"}, now=NOW)
    assert ok and data["run"]["id"] == run["id"]
    assert "tool steps: 3" in text and "tokens: 9340, cost $0.0037" in text
    assert "chat transcript: session sess-1" in text
    ok, text, _ = history_report(db, {"run_id": "nope"}, now=NOW)
    assert not ok and "No run with id nope" in text


def test_limit_and_bad_values_are_clamped(db):
    _, _, data = history_report(db, {"limit": 2, "period": "all"}, now=NOW)
    assert len(data["runs"]) == 2
    _, _, data = history_report(db, {"limit": "lots", "kind": "planet", "status": "odd",
                                     "period": "forever"}, now=NOW)
    assert len(data["runs"]) == 5  # defaults: any kind, any status, 7 days


def test_long_errors_are_clipped_in_lists_not_in_detail():
    row = {"id": "r1", "kind": "routine", "name": "B", "status": "failed",
           "started_at": NOW, "duration_ms": 900, "error": "x" * 600}
    short = "\n".join(describe_run(row, NOW))
    full = "\n".join(describe_run(row, NOW, detailed=True))
    assert "…" in short and len(short) < 400
    assert "x" * 600 in full


def test_a_failing_automations_callable_does_not_break_the_answer(db):
    def boom():
        raise RuntimeError("store locked")
    ok, text, _ = history_report(db, {"name": "morning"}, boom, now=NOW)
    assert ok and "Morning brief (routine)" in text


def test_tool_is_registered_read_only_and_runs(db):
    reg = ToolRegistry()
    register_automation_history_tool(reg, lambda: db, automations=_automations)
    spec = reg.get("automation_history")
    assert spec is not None and not spec.destructive
    res = reg.execute("automation_history", {"name": "price", "status": "failed", "period": "all"})
    assert res.ok and "HTTP 503" in res.content
    reg2 = ToolRegistry()
    register_automation_history_tool(reg2, lambda: None)
    res = reg2.execute("automation_history", {})
    assert not res.ok and "not available" in res.error


def test_service_lists_routines_and_watchers_for_the_tool(tmp_path):
    from namma_agent.core.routines import save_routines
    from namma_agent.core.watchers import save_watchers
    from namma_agent.tests.test_automation_runs import _svc

    svc, _, _ = _svc(tmp_path)
    assert svc._automations_for_history() == []  # features not running
    cfg = svc.config
    save_routines([{"id": 1, "name": "Morning brief", "prompt": "p",
                    "schedule": {"kind": "daily", "at": "08:00"}, "enabled": True,
                    "created_at": NOW}], cfg)
    save_watchers([{"id": 4, "name": "Price watcher", "intent": "i",
                    "trigger": {"type": "file", "path": str(tmp_path / "*.pdf")},
                    "enabled": False, "paused_reason": "Paused after 3 failed runs",
                    "created_at": NOW}], cfg)
    svc.routines = svc.watchers = object()  # stand-ins: the features are on
    rid = svc.db.start_automation_run("routine", 1, "Morning brief")
    svc.db.finish_automation_run(rid, "failed", error="boom")
    items = svc._automations_for_history()
    assert [(a["kind"], a["name"]) for a in items] == [("routine", "Morning brief"),
                                                     ("watcher", "Price watcher")]
    assert items[0]["runs"] == 1 and items[0]["last_status"] == "failed"
    ok, text, _ = history_report(svc.db, {"name": "price"}, svc._automations_for_history)
    assert ok and "PAUSED: Paused after 3 failed runs" in text


def test_history_tool_is_always_loaded_for_small_models():
    # Deferred tools are invisible to small models (they rarely call tool_search):
    # live, gpt-4.1-mini answered "did my routine run?" from reminders instead.
    from namma_agent.core.tool_search import DEFAULT_CORE
    assert "automation_history" in DEFAULT_CORE


def test_a_named_lookup_lists_at_least_five_runs(db):
    # Live: limit 1 showed only the alert, so the model guessed why the earlier
    # temp file was skipped instead of quoting the gate's reason.
    _, text, data = history_report(db, {"name": "price", "limit": 1}, now=NOW)
    assert len(data["runs"]) == 2
    assert "gate decided: ignore — price moved by only 0.1%" in text
    _, _, data = history_report(db, {"limit": 1}, now=NOW)
    assert len(data["runs"]) == 1  # unnamed lookups keep the asked limit
