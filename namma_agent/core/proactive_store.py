"""Proactive engine storage (Phase 20): the nudge log, the learned per-category
weights, and the tasks inbox.

Mixed into :class:`namma_agent.core.memory.Database` (expects ``self.conn`` and
``self._lock``). Times are epoch seconds.

* ``nudges`` — every candidate the attention budget saw (Phase 20.1), with its
  score, the decision (``now`` / ``batch`` / ``drop`` / ``explicit``), why, how it
  was delivered, and the user's feedback. Batched rows wait here until a brief
  folds them in.
* ``attention_weights`` — feedback counts per category, from which the
  deterministic weight is computed (:func:`namma_agent.core.attention.weight_from`).
* ``tasks`` — the Tasks inbox (Phase 20.4): tasks, follow-ups (20.5), commitments
  (20.6) and drafts (20.8). The agent proposes and progresses them; only the user
  marks one done (:meth:`set_task_status` with ``by_user=True``).
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any, Optional

PROACTIVE_SCHEMA = """
CREATE TABLE IF NOT EXISTS nudges (
    id          TEXT PRIMARY KEY,
    created_at  REAL NOT NULL,
    source      TEXT NOT NULL,          -- routine | watcher | reminder | learning | brief | follow_up | commitment | task
    category    TEXT NOT NULL,
    title       TEXT,
    body        TEXT,
    urgency     REAL,
    relevance   REAL,
    confidence  REAL,
    weight      REAL,
    cost        REAL,
    score       REAL,
    decision    TEXT NOT NULL,          -- now | batch | drop | explicit
    why         TEXT,
    status      TEXT NOT NULL,          -- delivered | failed | batched | folded | dropped
    delivery    TEXT,                   -- JSON [{channel, ok, error}]
    folded_at   REAL,
    feedback    TEXT,                   -- acted | opened | dismissed | not_useful
    feedback_at REAL,
    dedupe      TEXT,
    task_id     INTEGER,
    run_id      TEXT                    -- the Phase 16 automation run it came from
);
CREATE INDEX IF NOT EXISTS idx_nudges_created ON nudges(created_at);
CREATE INDEX IF NOT EXISTS idx_nudges_status ON nudges(status);
CREATE INDEX IF NOT EXISTS idx_nudges_dedupe ON nudges(dedupe);

CREATE TABLE IF NOT EXISTS attention_weights (
    category    TEXT PRIMARY KEY,
    acted       REAL NOT NULL DEFAULT 0,
    opened      REAL NOT NULL DEFAULT 0,
    dismissed   REAL NOT NULL DEFAULT 0,
    not_useful  REAL NOT NULL DEFAULT 0,
    updated_at  REAL
);

CREATE TABLE IF NOT EXISTS tasks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    detail      TEXT,
    kind        TEXT NOT NULL DEFAULT 'task',      -- task | follow_up | commitment | draft
    status      TEXT NOT NULL DEFAULT 'proposed',  -- proposed | in_progress | waiting | done | dismissed
    source      TEXT,                               -- user | agent | follow_up | commitment | migrated
    source_ref  TEXT,                               -- thread id, message id, nudge id …
    direction   TEXT,                               -- commitments: mine | owed
    who         TEXT,
    category    TEXT,
    due_at      REAL,
    draft       TEXT,                               -- a ready-to-send draft (text)
    action      TEXT,                               -- JSON {tool, args}: run on approve
    result      TEXT,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL,
    done_at     REAL,
    done_by     TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_ref ON tasks(kind, source_ref);
"""

TASK_STATUSES = ("proposed", "in_progress", "waiting", "done", "dismissed")
TASK_KINDS = ("task", "follow_up", "commitment", "draft")
OPEN_STATUSES = ("proposed", "in_progress", "waiting")
FEEDBACK = ("acted", "opened", "dismissed", "not_useful")


class TaskDoneByAgent(ValueError):
    """Only the user marks a task done (Phase 20.4)."""


def _loads(raw: Optional[str]) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _nudge(r) -> dict:
    d = dict(r)
    d["delivery"] = _loads(d.get("delivery")) or []
    return d


def _task(r) -> dict:
    d = dict(r)
    d["action"] = _loads(d.get("action"))
    return d


class ProactiveStoreMixin:
    """``nudges``, ``attention_weights`` and ``tasks`` table methods."""

    # -- nudges ----------------------------------------------------------------

    def add_nudge(self, row: dict) -> str:
        nid = row.get("id") or uuid.uuid4().hex[:16]
        cols = ("id", "created_at", "source", "category", "title", "body", "urgency",
                "relevance", "confidence", "weight", "cost", "score", "decision", "why",
                "status", "delivery", "dedupe", "task_id", "run_id")
        vals = {**row, "id": nid, "created_at": row.get("created_at") or time.time()}
        vals["delivery"] = json.dumps(vals.get("delivery") or [], default=str)
        with self._lock:
            self.conn.execute(
                f"INSERT INTO nudges ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [vals.get(c) for c in cols])
            self.conn.commit()
        return nid

    def migrate_proactive(self) -> None:
        """Columns added after the tables first shipped."""
        with self._lock:
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(nudges)")}
            if "run_id" not in cols:
                self.conn.execute("ALTER TABLE nudges ADD COLUMN run_id TEXT")
                self.conn.commit()

    def nudge_for_run(self, run_id: str) -> Optional[dict]:
        if not run_id:
            return None
        with self._lock:
            r = self.conn.execute("SELECT * FROM nudges WHERE run_id=? ORDER BY created_at DESC "
                                  "LIMIT 1", (str(run_id),)).fetchone()
        return _nudge(r) if r else None

    def recent_own_text(self, since_iso: str, limit: int = 30) -> list[dict]:
        """The user's own words since ``since_iso`` — chat messages on any channel
        and project/learning notes — for the commitment tracker (Phase 20.6)."""
        out: list[dict] = []
        with self._lock:
            turns = self.conn.execute(
                "SELECT id, content, created_at FROM turns WHERE role='user' AND created_at>=? "
                "ORDER BY id DESC LIMIT ?", (since_iso, int(limit))).fetchall()
            notes = self.conn.execute(
                "SELECT id, scope_type, content, updated_at FROM scope_memory WHERE updated_at>=? "
                "ORDER BY id DESC LIMIT ?", (since_iso, int(limit))).fetchall()
        for r in turns:
            text = (r["content"] or "").strip()
            # Skip one-word replies and the app's own machine-written turns.
            if len(text) < 25 or text.startswith(("[", "/")):
                continue
            out.append({"id": f"turn:{r['id']}", "label": "You (chat message)", "sent": True,
                        "from": "you", "to": "", "subject": "", "date": r["created_at"],
                        "text": text[:1500]})
        for r in notes:
            out.append({"id": f"note:{r['id']}", "label": f"Your {r['scope_type']} note",
                        "sent": True, "from": "you", "to": "", "subject": "",
                        "date": r["updated_at"], "text": (r["content"] or "")[:1500]})
        return out

    def update_nudge(self, nudge_id: str, **fields: Any) -> None:
        allowed = {"status", "delivery", "folded_at", "feedback", "feedback_at", "task_id"}
        sets = {k: (json.dumps(v, default=str) if k == "delivery" else v)
                for k, v in fields.items() if k in allowed}
        if not sets:
            return
        with self._lock:
            self.conn.execute(
                f"UPDATE nudges SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?",
                [*sets.values(), nudge_id])
            self.conn.commit()

    def get_nudge(self, nudge_id: str) -> Optional[dict]:
        with self._lock:
            r = self.conn.execute("SELECT * FROM nudges WHERE id=?", (nudge_id,)).fetchone()
        return _nudge(r) if r else None

    def list_nudges(self, limit: int = 50, status: Optional[str] = None,
                    since: Optional[float] = None, source: Optional[str] = None) -> list[dict]:
        where, args = [], []
        if status:
            where.append("status=?")
            args.append(status)
        if since is not None:
            where.append("created_at>=?")
            args.append(float(since))
        if source:
            where.append("source=?")
            args.append(source)
        sql = "SELECT * FROM nudges" + (f" WHERE {' AND '.join(where)}" if where else "")
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        with self._lock:
            rows = self.conn.execute(sql, [*args, int(limit)]).fetchall()
        return [_nudge(r) for r in rows]

    def count_pushes(self, since: float) -> int:
        """Nudges the budget pushed (``now``) since ``since`` — explicit ones don't count."""
        with self._lock:
            r = self.conn.execute(
                "SELECT count(*) AS c FROM nudges WHERE decision='now' AND created_at>=?",
                (float(since),)).fetchone()
        return int(r["c"])

    def recent_dismissals(self, category: str, since: float) -> int:
        with self._lock:
            r = self.conn.execute(
                "SELECT count(*) AS c FROM nudges WHERE category=? AND feedback IN "
                "('dismissed','not_useful') AND feedback_at>=?",
                (category, float(since))).fetchone()
        return int(r["c"])

    def seen_dedupe(self, dedupe: str, since: float) -> bool:
        if not dedupe:
            return False
        with self._lock:
            r = self.conn.execute(
                "SELECT 1 FROM nudges WHERE dedupe=? AND created_at>=? LIMIT 1",
                (dedupe, float(since))).fetchone()
        return r is not None

    # -- attention weights -------------------------------------------------------

    def weight_counts(self, category: str) -> dict:
        with self._lock:
            r = self.conn.execute("SELECT * FROM attention_weights WHERE category=?",
                                  (category,)).fetchone()
        return dict(r) if r else {"category": category, "acted": 0.0, "opened": 0.0,
                                  "dismissed": 0.0, "not_useful": 0.0, "updated_at": None}

    def all_weight_counts(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM attention_weights ORDER BY category").fetchall()
        return [dict(r) for r in rows]

    def bump_weight(self, category: str, outcome: str, amount: float = 1.0) -> dict:
        if outcome not in FEEDBACK:
            raise ValueError(f"unknown feedback {outcome!r}")
        with self._lock:
            self.conn.execute(
                "INSERT INTO attention_weights (category, updated_at) VALUES (?, ?) "
                "ON CONFLICT(category) DO NOTHING", (category, time.time()))
            self.conn.execute(
                f"UPDATE attention_weights SET {outcome}={outcome}+?, updated_at=? "
                "WHERE category=?", (float(amount), time.time(), category))
            self.conn.commit()
        return self.weight_counts(category)

    def reset_weights(self, category: Optional[str] = None) -> None:
        with self._lock:
            if category:
                self.conn.execute("DELETE FROM attention_weights WHERE category=?", (category,))
            else:
                self.conn.execute("DELETE FROM attention_weights")
            self.conn.commit()

    # -- tasks -------------------------------------------------------------------

    def add_task(self, title: str, *, detail: str = "", kind: str = "task",
                 status: str = "proposed", source: str = "agent", source_ref: str = "",
                 direction: str = "", who: str = "", category: str = "",
                 due_at: Optional[float] = None, draft: str = "",
                 action: Optional[dict] = None) -> dict:
        title = (title or "").strip()
        if not title:
            raise ValueError("a task needs a title")
        if kind not in TASK_KINDS:
            raise ValueError(f"unknown task kind {kind!r}")
        if status not in TASK_STATUSES or status == "done":
            raise ValueError(f"a new task can't start as {status!r}")
        now = time.time()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO tasks (title, detail, kind, status, source, source_ref, direction, "
                "who, category, due_at, draft, action, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (title[:300], detail or "", kind, status, source, source_ref or "",
                 direction or "", who or "", category or "", due_at, draft or "",
                 json.dumps(action) if action else None, now, now))
            self.conn.commit()
            tid = cur.lastrowid
        return self.get_task(tid)

    def get_task(self, task_id: int) -> Optional[dict]:
        with self._lock:
            r = self.conn.execute("SELECT * FROM tasks WHERE id=?", (int(task_id),)).fetchone()
        return _task(r) if r else None

    def find_task(self, kind: str, source_ref: str) -> Optional[dict]:
        if not source_ref:
            return None
        with self._lock:
            r = self.conn.execute("SELECT * FROM tasks WHERE kind=? AND source_ref=? "
                                  "ORDER BY id DESC LIMIT 1", (kind, source_ref)).fetchone()
        return _task(r) if r else None

    def list_tasks(self, status: Optional[str] = None, kind: Optional[str] = None,
                   open_only: bool = False, limit: int = 200) -> list[dict]:
        where, args = [], []
        if status:
            where.append("status=?")
            args.append(status)
        elif open_only:
            where.append(f"status IN ({', '.join('?' * len(OPEN_STATUSES))})")
            args += list(OPEN_STATUSES)
        if kind:
            where.append("kind=?")
            args.append(kind)
        sql = "SELECT * FROM tasks" + (f" WHERE {' AND '.join(where)}" if where else "")
        sql += (" ORDER BY CASE status WHEN 'waiting' THEN 0 WHEN 'proposed' THEN 1 "
                "WHEN 'in_progress' THEN 2 ELSE 3 END, COALESCE(due_at, 9e18), id DESC LIMIT ?")
        with self._lock:
            rows = self.conn.execute(sql, [*args, int(limit)]).fetchall()
        return [_task(r) for r in rows]

    def update_task(self, task_id: int, *, by_user: bool, **fields: Any) -> dict:
        """Edit a task. ``status='done'`` only with ``by_user=True`` — the agent
        proposes and progresses tasks, it never closes them (Phase 20.4)."""
        task = self.get_task(task_id)
        if task is None:
            raise LookupError(f"no task {task_id}")
        allowed = {"title", "detail", "status", "due_at", "draft", "action", "result",
                   "who", "category", "direction"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        status = sets.get("status")
        if status is not None:
            if status not in TASK_STATUSES:
                raise ValueError(f"unknown status {status!r}")
            if status == "done" and not by_user:
                raise TaskDoneByAgent("only the user can mark a task done")
            if task["status"] == "done" and status != "done" and not by_user:
                raise TaskDoneByAgent("only the user can reopen a finished task")
            if status == "done":
                sets["done_at"] = time.time()
                sets["done_by"] = "user"
        if "action" in sets:
            sets["action"] = json.dumps(sets["action"]) if sets["action"] else None
        if not sets:
            return task
        sets["updated_at"] = time.time()
        with self._lock:
            self.conn.execute(
                f"UPDATE tasks SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?",
                [*sets.values(), int(task_id)])
            self.conn.commit()
        return self.get_task(task_id)

    def delete_task(self, task_id: int) -> bool:
        with self._lock:
            cur = self.conn.execute("DELETE FROM tasks WHERE id=?", (int(task_id),))
            self.conn.commit()
        return cur.rowcount > 0
