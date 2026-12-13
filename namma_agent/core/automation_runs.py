"""RunRecorder — every automation run leaves a record (Phase 16.2).

    with recorder.run("routine", rid, name, trigger="schedule") as run:
        content = do_the_work()
        run.set(summary=content[:300])
        if not content:
            run.status = "no_output"

The row is written as ``running`` when the block starts and is ALWAYS finished:
an exception inside the block becomes ``failed`` with its text (and is re-raised,
so the runner decides what happens next). Nothing the recorder does — a locked
database, a bad value — may break the run itself: its own errors are logged and
swallowed.

While the block runs it holds a usage ledger, so every model call the run makes
(the agent turn, its sub-agents, a watcher's gate call) is added up into
``tokens_in`` / ``tokens_out`` / ``cost``. The agent turn reports its tool steps
through :func:`current_run` (see ``service._routine_turn``).
"""
from __future__ import annotations

import contextvars
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Optional

from namma_agent.core.logger import logger

#: The automation run the current code is executing inside, if any.
_CURRENT: contextvars.ContextVar[Optional["RunHandle"]] = contextvars.ContextVar(
    "namma_automation_run", default=None)

#: listener(event, row) — event is "started" or "finished".
Listener = Callable[[str, dict], None]


def current_run() -> Optional["RunHandle"]:
    return _CURRENT.get()


class RunHandle:
    """The open run: set its outcome and details before the block ends."""

    def __init__(self, kind: str, automation_id: Any, name: str, trigger: str):
        self.id: Optional[str] = None
        self.kind = kind
        self.automation_id = str(automation_id)
        self.name = name
        self.trigger = trigger
        self.status: Optional[str] = None  # None at the end = succeeded
        self.fields: dict[str, Any] = {}
        self.tool_steps = 0
        self.row: Optional[dict] = None  # the finished row, after the block
        self.paused = ""  # set when this failure auto-paused the automation (16.4)

    def set(self, **fields: Any) -> "RunHandle":
        """summary / error / gate_decision / gate_reason / session_id / delivery."""
        self.fields.update({k: v for k, v in fields.items() if v is not None})
        return self

    def note_turn(self, result: Any) -> None:
        """Count the tool steps of an agent turn this run executed."""
        try:
            steps = getattr(result, "steps", None) or []
            n = sum(1 for s in steps if isinstance(s, dict) and s.get("kind") == "tool")
            if not n:
                n = len(getattr(result, "tools_used", None) or [])
            self.tool_steps += n
            sid = getattr(result, "session_id", None)
            if sid and "session_id" not in self.fields:
                self.fields["session_id"] = sid
        except Exception as exc:  # noqa: BLE001 — never break the run
            logger.debug("[runs] note_turn failed: %s", exc)

    def fail(self, error: str) -> None:
        self.status = "failed"
        self.fields["error"] = error


def delivery_failed_everywhere(delivery: Any) -> bool:
    return (isinstance(delivery, list) and bool(delivery)
            and not any(isinstance(d, dict) and d.get("ok") for d in delivery))


class RunRecorder:
    """Writes automation runs to the database. ``db`` may be a getter, so a
    recorder built before the database is ready still finds it."""

    def __init__(self, db: Any, listener: Optional[Listener] = None):
        self._db = db
        self._listener = listener

    def set_listener(self, listener: Optional[Listener]) -> None:
        self._listener = listener

    def failures_in_a_row(self, kind: str, automation_id: Any) -> int:
        try:
            return int(self._store().automation_failures_in_a_row(kind, automation_id))
        except Exception as exc:  # noqa: BLE001
            logger.debug("[runs] failure count failed: %s", exc)
            return 0

    def record(self, kind: str, automation_id: Any, name: str, status: str, at: float,
               trigger: str = "schedule", **fields: Any) -> Optional[str]:
        """Write a run that is over the moment it is known — a ``missed`` schedule
        (16.5). Returns its id, or None when it could not be written."""
        try:
            db = self._store()
            rid = db.start_automation_run(kind, automation_id, name=name, trigger=trigger,
                                          started_at=at)
            row = db.finish_automation_run(rid, status, finished_at=at, **fields)
            self._emit("finished", row)
            return rid
        except Exception as exc:  # noqa: BLE001
            logger.warning("[runs] could not record a %s %s run: %s", status, kind, exc)
            return None

    def _store(self):
        return self._db if hasattr(self._db, "start_automation_run") else self._db()

    def _emit(self, event: str, row: Optional[dict]) -> None:
        if self._listener is None or not row:
            return
        try:
            self._listener(event, row)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[runs] listener failed: %s", exc)

    @contextmanager
    def run(self, kind: str, automation_id: Any, name: str = "",
            trigger: str = "schedule", event: Any = None) -> Iterator[RunHandle]:
        from namma_agent.core.usage import close_ledger, open_ledger

        handle = RunHandle(kind, automation_id, name, trigger)
        db = None
        try:
            db = self._store()
            handle.id = db.start_automation_run(kind, automation_id, name=name, trigger=trigger,
                                     event=event)
            self._emit("started", db.get_automation_run(handle.id))
        except Exception as exc:  # noqa: BLE001 — recording must not stop the run
            logger.warning("[runs] could not record the start of %s %s: %s",
                           kind, automation_id, exc)
        ledger, ledger_tok = open_ledger()
        run_tok = _CURRENT.set(handle)
        try:
            yield handle
        except BaseException as exc:
            handle.fail(f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__)
            raise
        finally:
            _CURRENT.reset(run_tok)
            close_ledger(ledger_tok)
            self._finish(db, handle, ledger)

    def _finish(self, db: Any, handle: RunHandle, ledger: Any) -> None:
        if db is None or handle.id is None:
            return
        try:
            s = ledger.summary()
            u = s.get("usage") or {}
            fields = dict(handle.fields)
            fields.setdefault("tool_steps", handle.tool_steps)
            fields.setdefault("tokens_in", int(u.get("input_tokens", 0))
                              + int(u.get("cache_read_tokens", 0))
                              + int(u.get("cache_write_tokens", 0)))
            fields.setdefault("tokens_out", int(u.get("output_tokens", 0)))
            if s.get("cost") is not None:
                fields.setdefault("cost", s["cost"])
            status = handle.status or "succeeded"
            handle.row = db.finish_automation_run(handle.id, status, finished_at=time.time(), **fields)
            if handle.row is not None and handle.paused:
                handle.row = {**handle.row, "paused": handle.paused}
            self._emit("finished", handle.row)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[runs] could not record the end of run %s: %s", handle.id, exc)


class NullRecorder:
    """Records nothing (runners built without a database, e.g. in unit tests)."""

    def failures_in_a_row(self, kind: str, automation_id: Any) -> int:
        return 0

    def record(self, *args: Any, **kwargs: Any) -> None:
        return None

    @contextmanager
    def run(self, kind: str, automation_id: Any, name: str = "",
            trigger: str = "schedule", event: Any = None) -> Iterator[RunHandle]:
        handle = RunHandle(kind, automation_id, name, trigger)
        tok = _CURRENT.set(handle)
        try:
            yield handle
        except BaseException as exc:
            handle.fail(str(exc) or type(exc).__name__)
            raise
        finally:
            _CURRENT.reset(tok)


def automations_config(config: Optional[dict]) -> dict:
    """``automations:`` settings with their defaults (config.yaml documents them)."""
    cfg = dict((config or {}).get("automations") or {})
    return {
        "notify_failures": bool(cfg.get("notify_failures", True)),
        "max_consecutive_failures": max(0, int(cfg.get("max_consecutive_failures", 3) or 0)),
        "retention_runs": max(1, int(cfg.get("retention_runs", 200) or 200)),
        "retention_days": max(1.0, float(cfg.get("retention_days", 90) or 90)),
    }


def maybe_pause(recorder: Any, run: RunHandle, record: dict,
                config: Optional[dict]) -> bool:
    """Auto-pause (16.4): call inside the run block, once the run's outcome is
    known. When this run failed and makes ``max_consecutive_failures`` failures in
    a row, the automation record is disabled with the reason, and the run's error
    says so. Returns True when it paused."""
    if run.status != "failed":
        return False
    limit = automations_config(config)["max_consecutive_failures"]
    if limit <= 0:
        return False
    n = recorder.failures_in_a_row(run.kind, run.automation_id) + 1  # + this run
    if n < limit:
        return False
    reason = f"Paused after {n} failed runs in a row"
    record["enabled"] = False
    record["paused_reason"] = reason
    record["paused_at"] = time.time()
    run.paused = reason
    err = str(run.fields.get("error") or "").strip()
    run.fields["error"] = f"{err} — {reason}." if err else f"{reason}."
    logger.warning("[runs] %s %s %s", run.kind, run.automation_id, reason.lower())
    return True


_KIND_LABEL = {"routine": "Routine", "watcher": "Watcher", "reminder": "Reminder",
               "background": "Background task"}


def failure_notice(row: dict) -> Optional[str]:
    """The notice a finished run deserves (16.4): a failed run, or one whose
    delivery failed on every channel. None when the run needs no notice.
    Background tasks already report into their chat, so they get none here."""
    if not row or row.get("kind") == "background":
        return None
    label = f"{_KIND_LABEL.get(row.get('kind'), 'Automation')} “{row.get('name') or row.get('automation_id')}”"
    if row.get("status") == "failed":
        err = str(row.get("error") or "unknown error")
        if row.get("paused"):
            err = err.split(" — Paused after")[0]  # the notice says it below
        err = err.strip().rstrip(".")
        if len(err) > 200:
            err = err[:199].rstrip() + "…"
        text = f"⚠️ {label} failed: {err}."
    elif delivery_failed_everywhere(row.get("delivery")):
        errs = "; ".join(f"{d.get('channel')}: {d.get('error') or 'failed'}"
                         for d in row["delivery"] if isinstance(d, dict))
        text = f"⚠️ {label} ran, but its result reached no channel ({errs[:300]})."
    else:
        return None
    if row.get("paused"):
        text += f" {row['paused']}, so it is turned off until you turn it back on."
    return text


def final_status(run: RunHandle) -> str:
    """The status a finished block ended with (also without a database)."""
    if run.row:
        return str(run.row.get("status"))
    return run.status or "succeeded"


__all__ = ["RunRecorder", "NullRecorder", "RunHandle", "current_run", "final_status",
           "delivery_failed_everywhere", "maybe_pause", "failure_notice",
           "automations_config"]
