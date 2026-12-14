"""Phase 16.1–16.3 — automation run history: the store, the recorder that cannot
forget, and every runner wired to it (routines, watchers, reminders, background
tasks). All offline: tmp stores, stub turns, stub deliveries."""
from __future__ import annotations

import sqlite3
import time

import pytest

from namma_agent.core.automation_runs import NullRecorder, RunRecorder, current_run
from namma_agent.core.memory import Database
from namma_agent.core.routines import RoutineRunner, load_routines, save_routines
from namma_agent.core.watchers import WatcherRunner, check_trigger, load_watchers, save_watchers


@pytest.fixture
def db():
    return Database(":memory:")


# ── 16.1 store ────────────────────────────────────────────────────────────────

def test_schema_is_added_to_an_existing_database(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, "
                "created_at TEXT, updated_at TEXT)")
    old.commit()
    old.close()
    d = Database(str(path))
    rid = d.start_automation_run("routine", 1, "brief")
    assert d.get_automation_run(rid)["status"] == "running"
    idx = {r[1] for r in d.conn.execute("PRAGMA index_list(automation_runs)")}
    assert {"idx_autoruns_automation", "idx_autoruns_status"} <= idx


def test_start_finish_round_trip(db):
    rid = db.start_automation_run("routine", 7, "Morning brief", trigger="manual",
                                  event={"why": "test"}, started_at=1000.0)
    row = db.finish_automation_run(
        rid, "succeeded", finished_at=1012.5, summary="all good", session_id="s1",
        tool_steps=3, tokens_in=900, tokens_out=120, cost=0.0021,
        delivery=[{"channel": "telegram", "ok": True, "error": ""}])
    assert row["status"] == "succeeded" and row["duration_ms"] == 12500
    assert row["trigger"] == "manual" and row["automation_id"] == "7"
    assert row["delivery"][0]["channel"] == "telegram"
    assert row["event"] == {"why": "test"}
    assert (row["tool_steps"], row["tokens_in"], row["tokens_out"]) == (3, 900, 120)


def test_finish_rejects_unknown_status_and_fields(db):
    rid = db.start_automation_run("routine", 1)
    with pytest.raises(ValueError):
        db.finish_automation_run(rid, "done")
    with pytest.raises(ValueError):
        db.finish_automation_run(rid, "running")
    with pytest.raises(ValueError):
        db.finish_automation_run(rid, "failed", colour="red")
    assert db.finish_automation_run("nope", "failed") is None


def _run(db, kind, aid, status, at, **kw):
    rid = db.start_automation_run(kind, aid, f"{kind} {aid}", started_at=at)
    return db.finish_automation_run(rid, status, finished_at=at + 2, **kw)


def test_list_filters_and_paging(db):
    _run(db, "routine", 1, "succeeded", 100)
    _run(db, "routine", 1, "failed", 200, error="bad key")
    _run(db, "routine", 2, "succeeded", 300)
    _run(db, "watcher", 1, "gated_out", 400)
    assert [r["started_at"] for r in db.list_automation_runs()] == [400, 300, 200, 100]
    assert len(db.list_automation_runs(kind="routine")) == 3
    assert len(db.list_automation_runs(kind="routine", automation_id=1)) == 2
    assert [r["error"] for r in db.list_automation_runs(status="failed")] == ["bad key"]
    assert len(db.list_automation_runs(since=250)) == 2
    assert [r["started_at"] for r in db.list_automation_runs(limit=2, offset=1)] == [300, 200]


def test_stats(db):
    assert db.automation_run_stats("routine", 1)["last_status"] is None
    _run(db, "routine", 1, "succeeded", 100)
    _run(db, "routine", 1, "failed", 200)
    _run(db, "routine", 1, "skipped", 250)       # never ran: not rated
    _run(db, "routine", 1, "no_output", 300)
    st = db.automation_run_stats("routine", 1)
    assert st["runs"] == 4 and st["last_status"] == "no_output"
    assert st["last_run_at"] == 300 and st["success_rate"] == pytest.approx(1 / 3, abs=1e-3)
    assert st["avg_duration_ms"] == 2000
    _run(db, "watcher", 9, "gated_out", 100)     # the gate doing its job is a success
    assert db.automation_run_stats("watcher", 9)["success_rate"] == 1.0


def test_failures_in_a_row(db):
    _run(db, "routine", 1, "failed", 100)
    _run(db, "routine", 1, "succeeded", 200)
    _run(db, "routine", 1, "failed", 300)
    _run(db, "routine", 1, "skipped", 350)
    _run(db, "routine", 1, "failed", 400)
    assert db.automation_failures_in_a_row("routine", 1) == 2


def test_stale_running_rows_are_cancelled(db):
    rid = db.start_automation_run("routine", 1, started_at=time.time() - 5)
    assert db.close_stale_automation_runs() == 1
    row = db.get_automation_run(rid)
    assert row["status"] == "cancelled" and "stopped" in row["error"]
    assert row["duration_ms"] >= 4000


def test_prune_keeps_the_newest_n_or_the_recent_days(db):
    day = 86400
    now = 1000 * day
    for i in range(5):                      # 5 old runs of routine 1
        _run(db, "routine", 1, "succeeded", now - 200 * day + i)
    _run(db, "routine", 1, "succeeded", now - 1 * day)   # recent
    for i in range(2):                      # 2 old runs of routine 2
        _run(db, "routine", 2, "succeeded", now - 300 * day + i)
    db.start_automation_run("routine", 3, started_at=now - 400 * day)  # running: kept
    removed = db.prune_automation_runs(keep_per_automation=3, max_age_days=90, now=now)
    # routine 1: newest 3 kept (the recent one + 2 newest old); 3 old removed.
    # routine 2: both within its newest 3, kept even though old.
    assert removed == 3
    assert len(db.list_automation_runs(kind="routine", automation_id=1)) == 3
    assert len(db.list_automation_runs(kind="routine", automation_id=2)) == 2
    assert len(db.list_automation_runs(automation_id=3)) == 1


# ── 16.2 recorder ─────────────────────────────────────────────────────────────

def test_crash_inside_the_block_still_writes_a_failed_row(db):
    rec = RunRecorder(db)
    with pytest.raises(RuntimeError):
        with rec.run("routine", 1, "brief") as run:
            raise RuntimeError("provider exploded")
    row = db.get_automation_run(run.id)
    assert row["status"] == "failed" and "provider exploded" in row["error"]
    assert row["finished_at"] is not None


def test_recorder_collects_the_runs_model_spend(db):
    from namma_agent.core.usage import close_ledger, current_ledger, open_ledger

    rec = RunRecorder(db)
    with rec.run("routine", 1) as run:
        # the agent turn opens its own ledger, nested under the run's
        ledger, tok = open_ledger()
        ledger.add("turn", "claude-haiku-4-5",
                   {"input_tokens": 1000, "output_tokens": 100, "cache_read_tokens": 500})
        close_ledger(tok)
        current_ledger().add("watcher", "claude-haiku-4-5", {"input_tokens": 200})
    row = db.get_automation_run(run.id)
    assert row["tokens_in"] == 1700 and row["tokens_out"] == 100
    assert row["cost"] == pytest.approx(0.0015 + 0.00005 + 0.0002, abs=1e-6)


def test_nested_runs_each_get_their_own_row(db):
    rec = RunRecorder(db)
    with rec.run("watcher", 1, "outer") as outer:
        assert current_run() is outer
        with rec.run("routine", 2, "inner") as inner:
            assert current_run() is inner
            inner.status = "no_output"
        assert current_run() is outer
    assert current_run() is None
    assert db.get_automation_run(outer.id)["status"] == "succeeded"
    assert db.get_automation_run(inner.id)["status"] == "no_output"


def test_a_broken_database_never_breaks_the_run():
    class Broken:
        def start_automation_run(self, *a, **k):
            raise sqlite3.OperationalError("database is locked")

    ran = []
    with RunRecorder(Broken()).run("routine", 1) as run:
        ran.append(True)
    assert ran == [True] and run.id is None

    class BrokenFinish(Database):
        def finish_automation_run(self, *a, **k):
            raise sqlite3.OperationalError("disk full")

    with RunRecorder(BrokenFinish(":memory:")).run("routine", 1):
        ran.append(True)
    assert ran == [True, True]


def test_listener_sees_start_and_finish_and_its_errors_are_swallowed(db):
    seen = []

    def listener(event, row):
        seen.append((event, row["status"]))
        raise ValueError("ui gone")

    with RunRecorder(db, listener=listener).run("routine", 1):
        pass
    assert seen == [("started", "running"), ("finished", "succeeded")]


def test_note_turn_counts_tool_steps(db):
    class Result:
        session_id = "s9"
        steps = [{"kind": "thinking"}, {"kind": "tool"}, {"kind": "tool"}]
        tools_used = ["a", "b"]

    with RunRecorder(db).run("routine", 1) as run:
        current_run().note_turn(Result())
    row = db.get_automation_run(run.id)
    assert row["tool_steps"] == 2 and row["session_id"] == "s9"


# ── 16.3 routines ─────────────────────────────────────────────────────────────

@pytest.fixture
def rcfg(tmp_path):
    return {"routines": {"store_path": str(tmp_path / "routines.json")}}


def _routine(**over):
    base = {"id": 1, "name": "Morning brief", "prompt": "brief me",
            "schedule": {"kind": "interval", "every_minutes": 60}, "enabled": True,
            "created_at": 0.0, "last_run_ts": None, "session_id": None}
    base.update(over)
    return base


def _routine_runner(db, rcfg, turn, delivery=None):
    delivered = []

    def deliver(name, content):
        delivered.append((name, content))
        if isinstance(delivery, Exception):
            raise delivery
        return delivery

    return RoutineRunner(turn, deliver, config=rcfg, recorder=RunRecorder(db)), delivered


def test_routine_success_records_delivery_and_last_status(db, rcfg):
    save_routines([_routine()], rcfg)
    ok = [{"channel": "telegram", "ok": True, "error": ""}]
    runner, delivered = _routine_runner(db, rcfg, lambda p, s: ("Here is your day", "sess-r"),
                                        delivery=ok)
    runner.tick(10_000.0)
    stored = load_routines(rcfg)[0]
    row = db.get_automation_run(stored["last_run_id"])
    assert row["status"] == "succeeded" and row["trigger"] == "schedule"
    assert row["delivery"] == ok and row["session_id"] == "sess-r"
    assert row["summary"] == "Here is your day"
    assert stored["last_status"] == "succeeded" and stored["last_run_ts"] == 10_000.0
    assert delivered == [("Morning brief", "Here is your day")]


def test_routine_failure_is_recorded_and_still_sets_last_run(db, rcfg):
    save_routines([_routine()], rcfg)

    def turn(prompt, sid):
        raise RuntimeError("401 invalid api key")

    runner, delivered = _routine_runner(db, rcfg, turn)
    runner.tick(10_000.0)
    stored = load_routines(rcfg)[0]
    row = db.get_automation_run(stored["last_run_id"])
    assert row["status"] == "failed" and "invalid api key" in row["error"]
    assert stored["last_status"] == "failed" and stored["last_run_ts"] == 10_000.0
    assert delivered == []


def test_routine_with_no_output(db, rcfg):
    save_routines([_routine()], rcfg)
    runner, delivered = _routine_runner(db, rcfg, lambda p, s: ("", "sess-r"))
    runner.tick(10_000.0)
    stored = load_routines(rcfg)[0]
    assert db.get_automation_run(stored["last_run_id"])["status"] == "no_output"
    assert stored["last_status"] == "no_output" and delivered == []


def test_routine_delivery_partial_failure_is_recorded(db, rcfg):
    save_routines([_routine()], rcfg)
    mixed = [{"channel": "telegram", "ok": False, "error": "chat not found"},
             {"channel": "desktop", "ok": True, "error": ""}]
    runner, _ = _routine_runner(db, rcfg, lambda p, s: ("hi", "s"), delivery=mixed)
    runner.tick(10_000.0)
    row = db.list_automation_runs(kind="routine")[0]
    assert row["status"] == "succeeded" and row["delivery"] == mixed


def test_routine_delivery_crash_is_recorded_not_raised(db, rcfg):
    save_routines([_routine()], rcfg)
    runner, _ = _routine_runner(db, rcfg, lambda p, s: ("hi", "s"),
                                delivery=ConnectionError("network down"))
    runner.tick(10_000.0)
    row = db.list_automation_runs(kind="routine")[0]
    assert row["status"] == "succeeded"
    assert row["delivery"] == [{"channel": "all", "ok": False, "error": "network down"}]


def test_run_routine_now_is_a_manual_trigger(db, rcfg):
    from namma_agent.core.routines import register_routine_tools
    from namma_agent.core.tools import ToolRegistry

    save_routines([_routine()], rcfg)
    runner, _ = _routine_runner(db, rcfg, lambda p, s: ("done", "s"))
    reg = ToolRegistry()
    register_routine_tools(reg, runner, config=rcfg)
    assert reg.execute("run_routine_now", {"id": 1}).ok
    assert db.list_automation_runs()[0]["trigger"] == "manual"


def test_routine_runner_without_a_database_still_works(rcfg):
    save_routines([_routine()], rcfg)
    runner = RoutineRunner(lambda p, s: ("", "s"), lambda n, c: None, config=rcfg)
    assert isinstance(runner.recorder, NullRecorder)
    runner.tick(10_000.0)
    stored = load_routines(rcfg)[0]
    assert stored["last_status"] == "no_output" and stored["last_run_id"] is None


# ── 16.3 watchers ─────────────────────────────────────────────────────────────

@pytest.fixture
def wcfg(tmp_path):
    return {"watchers": {"store_path": str(tmp_path / "watchers.json")}}


def _file_watcher(tmp_path, wcfg, fire=True, **over):
    w = {"id": 1, "name": "inbox folder", "intent": "new files", "action_prompt": "",
         "gate": True, "enabled": True, "created_at": 0.0, "last_check_ts": None,
         "last_fired_ts": None, "last_result": None, "state": {}, "session_id": None,
         "trigger": {"type": "file", "path": str(tmp_path / "*.txt")}}
    w.update(over)
    check_trigger(w, lambda n, a: None, 0)          # baseline
    if fire:
        (tmp_path / "new.txt").write_text("x", encoding="utf-8")
    save_watchers([w], wcfg)


def _watcher_runner(db, wcfg, gate, turn=lambda p, s: ("acted on it", "sess-w"),
                    delivery=None):
    return WatcherRunner(turn, lambda n, c: delivery, lambda n, a: None, gate=gate,
                         config=wcfg, recorder=RunRecorder(db))


def test_gate_ignore_is_recorded_as_gated_out_with_its_reason(db, tmp_path, wcfg):
    _file_watcher(tmp_path, wcfg)
    runner = _watcher_runner(db, wcfg, lambda n, i, s: ("ignore", "only a temp file"))
    (_, outcome), = runner.tick(1000.0)
    assert outcome == "ignored"
    row = db.list_automation_runs(kind="watcher")[0]
    assert row["status"] == "gated_out" and row["gate_decision"] == "ignore"
    assert row["gate_reason"] == "only a temp file" and row["trigger"] == "event"
    assert "new.txt" in row["event"]["summary"]
    assert load_watchers(wcfg)[0]["last_status"] == "gated_out"


def test_gate_notify_records_delivery(db, tmp_path, wcfg):
    _file_watcher(tmp_path, wcfg)
    ok = [{"channel": "app", "ok": True, "error": ""}]
    runner = _watcher_runner(db, wcfg, lambda n, i, s: "notify", delivery=ok)
    runner.tick(1000.0)
    row = db.list_automation_runs(kind="watcher")[0]
    assert row["status"] == "succeeded" and row["gate_decision"] == "notify"
    assert row["delivery"] == ok


def test_gate_act_failure_and_empty_action(db, tmp_path, wcfg):
    def boom(p, s):
        raise RuntimeError("model down")

    _file_watcher(tmp_path, wcfg, action_prompt="summarise it")
    _watcher_runner(db, wcfg, lambda n, i, s: "act", turn=boom).tick(1000.0)
    row = db.list_automation_runs(kind="watcher")[0]
    assert row["status"] == "failed" and "model down" in row["error"]

    (tmp_path / "another.txt").write_text("y", encoding="utf-8")
    w = load_watchers(wcfg)
    w[0]["last_check_ts"] = None
    save_watchers(w, wcfg)
    _watcher_runner(db, wcfg, lambda n, i, s: "act", turn=lambda p, s: ("", "s")).tick(2000.0)
    assert db.list_automation_runs(kind="watcher")[0]["status"] == "no_output"


def test_gate_failure_falls_back_to_notify_and_says_so(db, tmp_path, wcfg):
    _file_watcher(tmp_path, wcfg)

    def gate(n, i, s):
        raise TimeoutError("gate timed out")

    _watcher_runner(db, wcfg, gate).tick(1000.0)
    row = db.list_automation_runs(kind="watcher")[0]
    assert row["gate_decision"] == "notify" and "gate failed" in row["gate_reason"]


def test_quiet_polls_are_counted_not_recorded(db, tmp_path, wcfg):
    _file_watcher(tmp_path, wcfg, fire=False)
    runner = _watcher_runner(db, wcfg, lambda n, i, s: "notify")
    runner.tick(1000.0)
    w = load_watchers(wcfg)
    w[0]["last_check_ts"] = None
    save_watchers(w, wcfg)
    runner.tick(2000.0)
    assert db.list_automation_runs() == []
    assert load_watchers(wcfg)[0]["quiet_checks"] == 2


def test_check_errors_are_recorded_once_per_new_error(db, wcfg):
    from namma_agent.core.tools import ToolResult

    w = {"id": 4, "name": "mail", "intent": "", "action_prompt": "", "gate": True,
         "enabled": True, "trigger": {"type": "email", "query": "from:boss"},
         "state": {"seen": []}, "last_result": None, "session_id": None}
    runner = WatcherRunner(lambda p, s: ("", ""), lambda n, c: None,
                           lambda n, a: ToolResult(ok=False, content="", error="gmail not linked"),
                           config=wcfg, recorder=RunRecorder(db))
    assert runner.check_watcher(w, now=1.0) == "error"
    assert runner.check_watcher(w, now=2.0) == "error"
    rows = db.list_automation_runs(kind="watcher")
    assert len(rows) == 1 and rows[0]["status"] == "failed"
    assert "gmail not linked" in rows[0]["error"]
    assert w["last_status"] == "failed"
    # Run / Retry by hand always gets its own row, even with the same error
    # (phone check 2026-12-14: Retry said "the newest run shows in History"
    # and nothing new appeared).
    assert runner.check_watcher(w, now=3.0, trigger="manual") == "error"
    rows = db.list_automation_runs(kind="watcher")
    assert len(rows) == 2 and rows[0]["trigger"] == "manual"


# ── 16.3 reminders ────────────────────────────────────────────────────────────

@pytest.fixture
def reminders(monkeypatch, tmp_path):
    from namma_agent.tools import scheduler as sched

    monkeypatch.setattr(sched, "_store_path", lambda: tmp_path / "reminders.json")
    sched._save([{"id": 1, "text": "stretch", "due_ts": 1, "fired": False},
                 {"id": 2, "text": "call mum", "due_ts": 2, "fired": False}])
    return sched


def test_each_fired_reminder_is_recorded(db, reminders):
    from namma_agent.core import reminder_runner as rr

    def on_fire(it):
        if it["id"] == 2:
            return [{"channel": "telegram", "ok": False, "error": "blocked"}]
        return [{"channel": "voice", "ok": True, "error": ""}]

    rr.fire_due(10_000, on_fire, recorder=RunRecorder(db))
    rows = {r["automation_id"]: r for r in db.list_automation_runs(kind="reminder")}
    assert rows["1"]["status"] == "succeeded" and rows["1"]["name"] == "stretch"
    assert rows["2"]["status"] == "failed" and "every channel" in rows["2"]["error"]
    assert all(it["fired"] for it in reminders._load())


def test_a_crashing_reminder_is_recorded_and_still_marked_fired(db, reminders):
    from namma_agent.core import reminder_runner as rr

    def on_fire(it):
        raise OSError("tts missing")

    rr.fire_due(10_000, on_fire, recorder=RunRecorder(db))
    assert {r["status"] for r in db.list_automation_runs(kind="reminder")} == {"failed"}
    assert all(it["fired"] for it in reminders._load())


# ── 16.3 background tasks ─────────────────────────────────────────────────────

class _Rec:
    def __init__(self):
        self.status, self.fields, self.tool_steps = None, {}, 0

    def set(self, **f):
        self.fields.update({k: v for k, v in f.items() if v is not None})

    def fail(self, e):
        self.status = "failed"
        self.fields["error"] = e


@pytest.mark.parametrize("run,status", [
    ({"status": "completed", "summary": "found 3 files", "steps": 4}, None),
    ({"status": "partial", "summary": "half done"}, None),
    ({"status": "completed", "summary": "  "}, "no_output"),
    ({"status": "cancelled", "summary": ""}, "cancelled"),
    ({"status": "failed", "error": "budget exhausted"}, "failed"),
])
def test_background_run_status_mapping(run, status):
    from namma_agent.core.delegation import _record_background

    rec = _Rec()
    _record_background(rec, {"session_id": "s", **run})
    assert rec.status == status
    if run["status"] == "partial":
        assert rec.fields["summary"].startswith("(partial)")
    if status == "failed":
        assert rec.fields["error"] == "budget exhausted"


# ── 16.3 delivery results ─────────────────────────────────────────────────────

def test_comms_send_results_reports_each_channel():
    from namma_agent.comms.manager import CommsManager

    class Ch:
        def __init__(self, available, result):
            self.available, self.result = available, result

        def send(self, text):
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

    m = CommsManager.__new__(CommsManager)
    chans = {"telegram": Ch(True, True), "whatsapp": Ch(True, False),
             "signal": Ch(True, RuntimeError("signal-cli missing")), "slack": Ch(False, True)}
    m._channels = lambda: chans
    res = m.send_results("hi")
    assert res == [{"channel": "telegram", "ok": True, "error": ""},
                   {"channel": "whatsapp", "ok": False, "error": "not ready"},
                   {"channel": "signal", "ok": False, "error": "signal-cli missing"}]
    assert m.send_each("hi") == ["telegram"]


def test_gate_verdict_parser():
    from namma_agent.service import _parse_gate_verdict as parse

    assert parse("notify - price fell below 500") == ("notify", "price fell below 500")
    assert parse("IGNORE — only whitespace changed") == ("ignore", "only whitespace changed")
    assert parse("**Act** - run the follow-up") == ("act", "run the follow-up")
    assert parse("act") == ("act", "")
    assert parse("hmm")[0] == "notify"


# ── 16.4 live events, failure notices, auto-pause ─────────────────────────────

def _svc(tmp_path, **cfg):
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_server import ScriptedProvider

    config = {"persona": "core", "conversation": {},
              "routines": {"store_path": str(tmp_path / "routines.json")},
              "watchers": {"store_path": str(tmp_path / "watchers.json")}, **cfg}
    svc = NammaAgentService(config=config, provider=ScriptedProvider([]),
                            registry=ToolRegistry(), db=Database(":memory:"))
    events, notices = [], []
    svc.broadcast.subscribe(lambda e, p: events.append((e, p)))
    svc._send_failure_notice = lambda row, text: notices.append((row["id"], text))
    return svc, events, notices


def test_run_events_reach_open_windows_and_match_the_schema(tmp_path):
    from namma_agent.server.event_log import validate

    svc, events, _ = _svc(tmp_path)
    with svc.run_recorder.run("routine", 3, "Morning brief") as run:
        run.set(summary="ok")
    runs = [p for e, p in events if e == "automation_run"]
    assert [p["event"] for p in runs] == ["started", "finished"]
    assert runs[1]["run"]["id"] == run.id and runs[1]["run"]["status"] == "succeeded"
    assert runs[1]["run"]["kind"] == "routine"
    assert all(validate({"type": "automation_run", **p}) == [] for p in runs)


@pytest.mark.parametrize("kind,status,delivery,expect", [
    ("routine", "failed", None, True),
    ("routine", "succeeded", None, False),
    ("routine", "succeeded", [{"channel": "telegram", "ok": False, "error": "x"}], True),
    ("routine", "succeeded", [{"channel": "telegram", "ok": False, "error": "x"},
                              {"channel": "desktop", "ok": True, "error": ""}], False),
    ("reminder", "failed", None, True),
    ("background", "failed", None, False),        # already reported into its chat
    ("watcher", "gated_out", None, False),
])
def test_a_notice_is_sent_once_per_failure(tmp_path, kind, status, delivery, expect):
    svc, _, notices = _svc(tmp_path)
    with svc.run_recorder.run(kind, 1, "job") as run:
        if status == "failed":
            run.fail("boom")
        else:
            run.status = status
        run.set(delivery=delivery)
    assert len(notices) == (1 if expect else 0)
    if expect:
        assert notices[0][0] == run.id and "job" in notices[0][1]


def test_notices_can_be_turned_off(tmp_path):
    svc, _, notices = _svc(tmp_path, automations={"notify_failures": False})
    with svc.run_recorder.run("routine", 1, "job") as run:
        run.fail("boom")
    assert notices == []


def test_failure_notice_text():
    from namma_agent.core.automation_runs import failure_notice

    t = failure_notice({"kind": "routine", "name": "Brief", "status": "failed",
                        "error": "401 invalid key — Paused after 3 failed runs in a row.",
                        "paused": "Paused after 3 failed runs in a row"})
    assert t == ("⚠️ Routine “Brief” failed: 401 invalid key. Paused after 3 failed runs "
                 "in a row, so it is turned off until you turn it back on.")
    long = failure_notice({"kind": "routine", "name": "B", "status": "failed", "error": "x" * 500})
    assert long.endswith("….") and len(long) < 260
    t = failure_notice({"kind": "watcher", "name": "Price", "status": "succeeded",
                        "delivery": [{"channel": "telegram", "ok": False, "error": "blocked"}]})
    assert "reached no channel" in t and "telegram: blocked" in t


def _fail_turn(prompt, sid):
    raise RuntimeError("401 invalid api key")


def test_auto_pause_after_three_failures_in_a_row(db, rcfg):
    save_routines([_routine()], rcfg)
    seen = []
    rec = RunRecorder(db, listener=lambda e, row: seen.append(row) if e == "finished" else None)
    runner = RoutineRunner(_fail_turn, lambda n, c: None, config=rcfg, recorder=rec)
    for now in (10_000.0, 20_000.0):
        runner.tick(now)
        assert load_routines(rcfg)[0]["enabled"] is True
    runner.tick(30_000.0)
    stored = load_routines(rcfg)[0]
    assert stored["enabled"] is False and "3 failed runs in a row" in stored["paused_reason"]
    row = db.get_automation_run(stored["last_run_id"])
    assert row["status"] == "failed" and "Paused after 3" in row["error"]
    assert seen[-1]["paused"] and not seen[0].get("paused")
    runner.tick(40_000.0)                       # paused: no further runs
    assert len(db.list_automation_runs(kind="routine")) == 3


def test_a_success_resets_the_failure_streak(db, rcfg):
    save_routines([_routine()], rcfg)
    outcomes = iter([_fail_turn, _fail_turn, lambda p, s: ("ok", "s"), _fail_turn, _fail_turn])
    runner = RoutineRunner(lambda p, s: next(outcomes)(p, s), lambda n, c: None,
                           config=rcfg, recorder=RunRecorder(db))
    for i in range(5):
        runner.tick(10_000.0 * (i + 1))
    assert load_routines(rcfg)[0]["enabled"] is True


def test_auto_pause_can_be_turned_off(db, rcfg):
    cfg = {**rcfg, "automations": {"max_consecutive_failures": 0}}
    save_routines([_routine()], cfg)
    runner = RoutineRunner(_fail_turn, lambda n, c: None, config=cfg, recorder=RunRecorder(db))
    for i in range(5):
        runner.tick(10_000.0 * (i + 1))
    assert load_routines(cfg)[0]["enabled"] is True


def test_turning_a_paused_routine_back_on_clears_the_reason(db, rcfg):
    from namma_agent.core.routines import register_routine_tools
    from namma_agent.core.tools import ToolRegistry

    save_routines([_routine(enabled=False, paused_reason="Paused after 3 failed runs")], rcfg)
    runner = RoutineRunner(_fail_turn, lambda n, c: None, config=rcfg, recorder=RunRecorder(db))
    reg = ToolRegistry()
    register_routine_tools(reg, runner, config=rcfg)
    reg.execute("toggle_routine", {"id": 1, "enabled": True})
    runner.stop()
    stored = load_routines(rcfg)[0]
    assert stored["enabled"] is True and "paused_reason" not in stored


def test_watcher_auto_pause_after_failed_actions(db, tmp_path, wcfg):
    def boom(p, s):
        raise RuntimeError("model down")

    _file_watcher(tmp_path, wcfg, action_prompt="summarise it")
    runner = _watcher_runner(db, wcfg, lambda n, i, s: "act", turn=boom)
    for i in range(3):
        (tmp_path / f"f{i}.txt").write_text("x", encoding="utf-8")
        w = load_watchers(wcfg)
        w[0]["last_check_ts"] = None
        save_watchers(w, wcfg)
        runner.tick(1000.0 * (i + 1))
    stored = load_watchers(wcfg)[0]
    assert stored["enabled"] is False and "paused_reason" in stored


# ── 16.5 missed runs and catch-up ─────────────────────────────────────────────

def test_offline_window_gives_missed_rows_and_one_catch_up_run(db, rcfg):
    now = 1_000_000.0
    save_routines([_routine(last_run_ts=now - 5 * 3600)], rcfg)   # every 60 min
    turns = []
    runner = RoutineRunner(lambda p, s: (turns.append(p) or "caught up", "s"),
                           lambda n, c: None, config=rcfg, recorder=RunRecorder(db))
    (it, missed), = runner.catch_up(now)
    # due at -4h, -3h, -2h, -1h are missed; the one due right now is not (grace)
    assert missed == 4 and len(turns) == 1
    rows = db.list_automation_runs(kind="routine")
    assert [r["status"] for r in rows].count("missed") == 4
    run = next(r for r in rows if r["status"] != "missed")
    assert run["trigger"] == "catch_up" and run["status"] == "succeeded"
    assert load_routines(rcfg)[0]["last_run_ts"] == now
    assert runner.tick(now + 60) == []          # not run again by the next poll


def test_skip_policy_records_missed_but_does_not_run(db, rcfg):
    now = 1_000_000.0
    save_routines([_routine(last_run_ts=now - 3 * 3600, catch_up="skip")], rcfg)
    turns = []
    runner = RoutineRunner(lambda p, s: (turns.append(p) or "x", "s"), lambda n, c: None,
                           config=rcfg, recorder=RunRecorder(db))
    runner.catch_up(now)
    assert turns == []
    assert {r["status"] for r in db.list_automation_runs()} == {"missed"}
    stored = load_routines(rcfg)[0]
    assert stored["last_run_ts"] == now and stored["last_status"] == "missed"


def test_a_long_offline_window_lists_at_most_ten_missed_times(db, rcfg):
    now = 1_000_000.0
    save_routines([_routine(schedule={"kind": "interval", "every_minutes": 10},
                            last_run_ts=now - 86400, catch_up="skip")], rcfg)
    runner = RoutineRunner(lambda p, s: ("", "s"), lambda n, c: None, config=rcfg,
                           recorder=RunRecorder(db))
    (_, missed), = runner.catch_up(now)
    rows = db.list_automation_runs(status="missed")
    assert len(rows) == 10 and missed > 100
    assert f"{missed - 10} earlier" in rows[0]["summary"]


def test_nothing_missed_means_no_catch_up(db, rcfg):
    now = 1_000_000.0
    save_routines([_routine(last_run_ts=now - 1800), _routine(id=2, enabled=False,
                                                                last_run_ts=now - 86400)], rcfg)
    runner = RoutineRunner(lambda p, s: ("x", "s"), lambda n, c: None, config=rcfg,
                           recorder=RunRecorder(db))
    assert runner.catch_up(now) == []
    assert db.list_automation_runs() == []


def test_missed_occurrences_daily():
    from datetime import datetime

    from namma_agent.core.routines import missed_occurrences

    anchor = datetime(2026, 12, 1, 9, 0).timestamp()
    until = datetime(2026, 12, 4, 7, 0).timestamp()  # before the 4th's 08:00
    got = missed_occurrences({"kind": "daily", "at": "08:00"}, anchor, until)
    assert [datetime.fromtimestamp(t).day for t in got] == [2, 3]


# ── 16.6 API ──────────────────────────────────────────────────────────────────

def test_api_lists_filters_and_pages_runs(tmp_path):
    from fastapi.testclient import TestClient

    from namma_agent.server.api import create_app

    svc, _, _ = _svc(tmp_path)
    for i, (kind, status) in enumerate([("routine", "succeeded"), ("routine", "failed"),
                                        ("watcher", "gated_out")]):
        _run(svc.db, kind, 1, status, 100 + i)
    c = TestClient(create_app(svc))
    assert len(c.get("/api/automations/runs").json()["runs"]) == 3
    assert len(c.get("/api/automations/runs?kind=routine").json()["runs"]) == 2
    body = c.get("/api/automations/runs?status=failed").json()
    assert [r["status"] for r in body["runs"]] == ["failed"]
    page = c.get("/api/automations/runs?limit=1&offset=1").json()
    assert page["limit"] == 1 and page["runs"][0]["status"] == "failed"
    assert len(c.get("/api/automations/runs?since=101.5").json()["runs"]) == 1
    assert c.get("/api/automations/runs/nope").status_code == 404


def test_api_run_detail_carries_the_turns_reply_and_steps(tmp_path):
    from fastapi.testclient import TestClient

    from namma_agent.server.api import create_app

    svc, _, _ = _svc(tmp_path)
    sid = svc.db.create_session()
    rid = svc.db.start_automation_run("routine", 1, "Brief", started_at=time.time() - 1)
    svc.db.add_turn(sid, "user", "brief me")
    svc.db.add_turn(sid, "assistant", "Here you go",
                    meta={"steps": [{"kind": "tool", "name": "web_search"}]})
    svc.db.finish_automation_run(rid, "succeeded", session_id=sid)
    body = TestClient(create_app(svc)).get(f"/api/automations/runs/{rid}").json()
    assert body["reply"] == "Here you go" and body["steps"][0]["name"] == "web_search"


def test_api_retry(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from namma_agent.server.api import create_app

    svc, _, _ = _svc(tmp_path)
    c = TestClient(create_app(svc))
    row = _run(svc.db, "routine", 5, "failed", 100)
    assert c.post(f"/api/automations/runs/{row['id']}/retry").status_code == 404  # gone

    def run_now(rid):
        with svc.run_recorder.run("routine", rid, "Brief", trigger="manual"):
            pass
        return "done"

    monkeypatch.setattr(svc, "run_routine_now", run_now)
    body = c.post(f"/api/automations/runs/{row['id']}/retry").json()
    assert body["ok"] and body["run"]["trigger"] == "manual"
    rem = _run(svc.db, "reminder", 2, "failed", 100)
    assert c.post(f"/api/automations/runs/{rem['id']}/retry").status_code == 400
    assert c.post("/api/automations/runs/nope/retry").status_code == 404


def test_linked_devices_may_read_and_retry_runs():
    from namma_agent.server.gateway_api import device_may_call

    assert device_may_call("/api/automations/runs")
    assert device_may_call("/api/automations/runs/abc/retry")


def test_routine_and_watcher_lists_carry_run_stats(tmp_path):
    svc, _, _ = _svc(tmp_path)
    save_routines([_routine(last_run_ts=1000.0)], svc.config)
    _run(svc.db, "routine", 1, "succeeded", 100)
    _run(svc.db, "routine", 1, "failed", 200)
    r, = svc.list_routines()
    assert r["last_status"] == "failed" and r["last_run_at"] == 200
    assert r["success_rate"] == 0.5 and r["next_run_at"] == 1000.0 + 3600
    save_watchers([{"id": 1, "name": "w", "enabled": True, "last_check_ts": 500.0,
                    "trigger": {"type": "web", "url": "https://example.com"}}], svc.config)
    w, = svc.list_watchers()
    assert w["last_status"] is None and w["runs"] == 0 and w["next_run_at"] > 500.0


# ── 16.10 retention ───────────────────────────────────────────────────────────

def test_service_prunes_with_the_configured_retention(tmp_path, monkeypatch):
    svc, _, _ = _svc(tmp_path, automations={"retention_runs": 1, "retention_days": 1})
    old = time.time() - 10 * 86400
    for i in range(3):
        _run(svc.db, "routine", 1, "succeeded", old + i)
    assert svc._prune_automation_runs() == 2
    assert len(svc.db.list_automation_runs()) == 1


# ── 16.8 the phone: inbox notice and the fields the Android app reads ─────────

def test_failure_notice_reaches_the_phone_inbox_with_a_title(tmp_path, monkeypatch):
    from namma_agent.core import notifications
    from namma_agent.core.devices import AppInboxChannel, DeviceStore

    monkeypatch.setattr(notifications, "send_native_notification", lambda *a, **k: True)
    svc, _, _ = _svc(tmp_path)
    store = DeviceStore(tmp_path / "devices.sqlite3")
    store.redeem(store.create_code()["code"], "Phone", "android")
    app = AppInboxChannel(store)

    class Comms:
        def send_results(self, text, channel="all"):
            return [{"channel": "app", "ok": app.send(text), "error": ""}]

    svc.comms = Comms()
    svc.comms.app = app
    from namma_agent.service import NammaAgentService
    res = NammaAgentService._send_failure_notice(
        svc, {"id": "r1", "kind": "routine"}, "⚠️ Routine “Brief” failed: 401 invalid key.")
    assert {"channel": "app", "ok": True, "error": ""} in res
    item = store.inbox()[0]
    assert item["title"] == "Automation failed"
    assert item["body"] == "⚠️ Routine “Brief” failed: 401 invalid key."
    store.close()


def test_the_fields_the_android_app_reads_exist(tmp_path):
    from fastapi.testclient import TestClient

    from namma_agent.core.routines import save_routines
    from namma_agent.server.api import create_app

    svc, _, _ = _svc(tmp_path)
    save_routines([{"id": 1, "name": "Brief", "prompt": "p", "enabled": False,
                    "schedule": {"kind": "daily", "at": "08:00"}, "created_at": time.time(),
                    "paused_reason": "Paused after 3 failed runs in a row"}], svc.config)
    sid = svc.db.create_session()
    rid = svc.db.start_automation_run("routine", 1, "Brief", started_at=time.time() - 5)
    svc.db.finish_automation_run(rid, "failed", error="boom", session_id=sid,
                                 delivery=[{"channel": "app", "ok": False, "error": "x"}])
    c = TestClient(create_app(svc))
    row = c.get("/api/routines").json()["routines"][0]
    # AutomationRuns.runLine / statusLabel (mobile/android …/data/AutomationRuns.kt).
    assert {"id", "name", "enabled", "last_status", "last_run_at", "last_duration_ms",
            "next_run_at", "success_rate", "runs", "paused_reason"} <= set(row)
    assert "watchers" in c.get("/api/watchers").json()
    body = c.get("/api/automations/runs?kind=routine&id=1&limit=25&offset=0").json()
    run = body["runs"][0]
    assert {"id", "kind", "name", "status", "trigger", "started_at", "duration_ms", "error",
            "summary", "gate_decision", "gate_reason", "delivery", "tokens_in", "tokens_out",
            "cost", "tool_steps", "session_id"} <= set(run)
    assert set(run["delivery"][0]) == {"channel", "ok", "error"}
    detail = c.get(f"/api/automations/runs/{rid}").json()
    assert {"reply", "steps"} <= set(detail)
