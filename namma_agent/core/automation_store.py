"""Automation run history store (Phase 16.1).

One row per automation run — a routine, a watcher check that fired, a reminder,
a background task — so the user can always see whether it ran, when, how, and
whether it worked. Mixed into :class:`namma_agent.core.memory.Database`; the
recorder that writes these rows is :mod:`namma_agent.core.automation_runs`.

Times are epoch seconds (the routine and watcher stores use the same).
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any, Optional

AUTOMATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS automation_runs (
    id             TEXT PRIMARY KEY,
    kind           TEXT NOT NULL,              -- routine | watcher | reminder | background
    automation_id  TEXT NOT NULL,
    name           TEXT,
    trigger        TEXT NOT NULL DEFAULT 'schedule',  -- schedule | event | manual | catch_up
    started_at     REAL NOT NULL,
    finished_at    REAL,
    duration_ms    INTEGER,
    status         TEXT NOT NULL,
    summary        TEXT,
    error          TEXT,
    gate_decision  TEXT,
    gate_reason    TEXT,
    session_id     TEXT,
    tool_steps     INTEGER DEFAULT 0,
    tokens_in      INTEGER DEFAULT 0,
    tokens_out     INTEGER DEFAULT 0,
    cost           REAL,
    delivery       TEXT,                       -- JSON [{channel, ok, error}]
    event          TEXT                        -- JSON summary of the trigger payload
);
CREATE INDEX IF NOT EXISTS idx_autoruns_automation
    ON automation_runs(kind, automation_id, started_at);
CREATE INDEX IF NOT EXISTS idx_autoruns_status ON automation_runs(status);
"""

#: Every status a run can have. ``running`` is the only unfinished one.
RUN_STATUSES = ("running", "succeeded", "failed", "no_output", "gated_out",
                "skipped", "missed", "cancelled")
RUN_KINDS = ("routine", "watcher", "reminder", "background")
RUN_TRIGGERS = ("schedule", "event", "manual", "catch_up")

#: Outcomes that count toward the success rate, and which of them are successes.
#: A watcher the gate judged not worth a ping did its job, so it counts as a
#: success; skipped / missed / cancelled runs never ran and are left out.
_RATED = ("succeeded", "gated_out", "failed", "no_output")
_SUCCESS = ("succeeded", "gated_out")

_SUMMARY_MAX = 2000
_ERROR_MAX = 2000

_FINISH_FIELDS = ("summary", "error", "gate_decision", "gate_reason", "session_id",
                  "tool_steps", "tokens_in", "tokens_out", "cost", "delivery")


def _json_or_none(value: Any) -> Optional[str]:
    if value is None:
        return None
    try:
        return json.dumps(value, default=str)
    except (TypeError, ValueError):
        return json.dumps(str(value))


def _row(r) -> dict:
    d = dict(r)
    for k in ("delivery", "event"):
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except (TypeError, ValueError):
                pass
    return d


class AutomationRunsMixin:
    """``automation_runs`` table methods. Expects ``self.conn`` and ``self._lock``."""

    def start_automation_run(self, kind: str, automation_id: Any, name: str = "",
                  trigger: str = "schedule", event: Any = None,
                  started_at: Optional[float] = None) -> str:
        """Record a run as ``running`` and return its id."""
        run_id = uuid.uuid4().hex[:16]
        with self._lock:
            self.conn.execute(
                "INSERT INTO automation_runs (id, kind, automation_id, name, trigger, "
                "started_at, status, event) VALUES (?,?,?,?,?,?,?,?)",
                (run_id, str(kind), str(automation_id), str(name or "")[:200],
                 str(trigger or "schedule"),
                 float(started_at if started_at is not None else time.time()),
                 "running", _json_or_none(event)))
            self.conn.commit()
        return run_id

    def finish_automation_run(self, run_id: str, status: str, *,
                   finished_at: Optional[float] = None, **fields: Any) -> Optional[dict]:
        """Close a run with its final status and details; returns the row."""
        if status not in RUN_STATUSES or status == "running":
            raise ValueError(f"not a finished run status: {status!r}")
        unknown = set(fields) - set(_FINISH_FIELDS)
        if unknown:
            raise ValueError(f"unknown run fields: {sorted(unknown)}")
        end = float(finished_at if finished_at is not None else time.time())
        vals: dict[str, Any] = {}
        for k, v in fields.items():
            if v is None:
                continue
            if k == "delivery":
                v = _json_or_none(v)
            elif k == "summary":
                v = str(v)[:_SUMMARY_MAX]
            elif k == "error":
                v = str(v)[:_ERROR_MAX]
            elif k in ("tool_steps", "tokens_in", "tokens_out"):
                v = int(v or 0)
            elif k == "cost":
                v = float(v)
            vals[k] = v
        with self._lock:
            row = self.conn.execute("SELECT started_at FROM automation_runs WHERE id=?",
                                    (run_id,)).fetchone()
            if row is None:
                return None
            duration = max(0, int(round((end - float(row["started_at"])) * 1000)))
            cols = ["status=?", "finished_at=?", "duration_ms=?"] + [f"{k}=?" for k in vals]
            self.conn.execute(
                f"UPDATE automation_runs SET {', '.join(cols)} WHERE id=?",  # noqa: S608
                (status, end, duration, *vals.values(), run_id))
            self.conn.commit()
        return self.get_automation_run(run_id)

    def get_automation_run(self, run_id: str) -> Optional[dict]:
        with self._lock:
            r = self.conn.execute("SELECT * FROM automation_runs WHERE id=?",
                                  (run_id,)).fetchone()
        return _row(r) if r is not None else None

    def list_automation_runs(self, kind: Optional[str] = None, automation_id: Any = None,
                  status: Optional[str] = None, since: Optional[float] = None,
                  limit: int = 50, offset: int = 0) -> list[dict]:
        """Newest first, filtered by any of kind / automation / status / since."""
        where, args = [], []
        if kind:
            where.append("kind=?")
            args.append(kind)
        if automation_id is not None and automation_id != "":
            where.append("automation_id=?")
            args.append(str(automation_id))
        if status:
            where.append("status=?")
            args.append(status)
        if since is not None:
            where.append("started_at>=?")
            args.append(float(since))
        sql = "SELECT * FROM automation_runs"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY started_at DESC, rowid DESC LIMIT ? OFFSET ?"
        args += [max(1, min(int(limit or 50), 500)), max(0, int(offset or 0))]
        with self._lock:
            rows = self.conn.execute(sql, args).fetchall()
        return [_row(r) for r in rows]

    def automation_run_stats(self, kind: str, automation_id: Any) -> dict:
        """Last status and time, success rate and average duration of one automation."""
        with self._lock:
            last = self.conn.execute(
                "SELECT id, status, started_at, finished_at, duration_ms FROM automation_runs "
                "WHERE kind=? AND automation_id=? ORDER BY started_at DESC, rowid DESC LIMIT 1",
                (kind, str(automation_id))).fetchone()
            agg = self.conn.execute(
                "SELECT count(*) AS n, "
                f"sum(CASE WHEN status IN ({','.join('?' * len(_SUCCESS))}) THEN 1 ELSE 0 END) AS ok, "
                "avg(duration_ms) AS avg_ms FROM automation_runs "
                f"WHERE kind=? AND automation_id=? AND status IN ({','.join('?' * len(_RATED))})",
                (*_SUCCESS, kind, str(automation_id), *_RATED)).fetchone()
            total = self.conn.execute(
                "SELECT count(*) AS n FROM automation_runs WHERE kind=? AND automation_id=?",
                (kind, str(automation_id))).fetchone()["n"]
        rated = int(agg["n"] or 0)
        return {
            "runs": int(total or 0),
            "last_run_id": last["id"] if last else None,
            "last_status": last["status"] if last else None,
            "last_run_at": float(last["started_at"]) if last else None,
            "last_duration_ms": (int(last["duration_ms"]) if last and last["duration_ms"]
                                 is not None else None),
            "success_rate": round(int(agg["ok"] or 0) / rated, 3) if rated else None,
            "avg_duration_ms": int(round(agg["avg_ms"])) if agg["avg_ms"] is not None else None,
        }

    def automation_failures_in_a_row(self, kind: str, automation_id: Any) -> int:
        """Failed runs in a row, counting back from the newest rated run."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT status FROM automation_runs WHERE kind=? AND automation_id=? "
                f"AND status IN ({','.join('?' * len(_RATED))}) "
                "ORDER BY started_at DESC, rowid DESC LIMIT 50",
                (kind, str(automation_id), *_RATED)).fetchall()
        n = 0
        for r in rows:
            if r["status"] != "failed":
                break
            n += 1
        return n

    def close_stale_automation_runs(self, reason: str = "the app stopped during this run") -> int:
        """Runs left ``running`` by a previous process (it stopped mid-run) become
        ``cancelled``. Call once at startup, before any runner starts."""
        now = time.time()
        with self._lock:
            cur = self.conn.execute(
                "UPDATE automation_runs SET status='cancelled', finished_at=?, "
                "duration_ms=CAST((? - started_at) * 1000 AS INTEGER), "
                "error=COALESCE(error, ?) WHERE status='running'",
                (now, now, reason))
            self.conn.commit()
        return cur.rowcount or 0

    def prune_automation_runs(self, keep_per_automation: int = 200, max_age_days: float = 90,
                   now: Optional[float] = None) -> int:
        """Delete runs that are BOTH older than ``max_age_days`` and beyond the newest
        ``keep_per_automation`` of their automation (whichever keeps more wins).
        Running rows are never pruned."""
        cutoff = (time.time() if now is None else float(now)) - float(max_age_days) * 86400
        keep = max(0, int(keep_per_automation))
        with self._lock:
            cur = self.conn.execute(
                "DELETE FROM automation_runs WHERE status != 'running' AND started_at < ? "
                "AND id NOT IN (SELECT id FROM (SELECT id, ROW_NUMBER() OVER ("
                "PARTITION BY kind, automation_id ORDER BY started_at DESC, rowid DESC) AS rn "
                "FROM automation_runs) WHERE rn <= ?)",
                (cutoff, keep))
            self.conn.commit()
        return cur.rowcount or 0
