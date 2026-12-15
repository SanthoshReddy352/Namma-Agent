"""Undo for actions (Phase 23.6, plan D8).

A tool that changes something outside the app (a calendar event, a sent mail, a
reminder, a card payment) registers a **compensation**: given the call's args and
its result, it says how to take it back and for how long — delete the event,
cancel a mail that is still inside its send window, open the merchant's cancel
page. The agent records one after every successful call that has one; the Activity
view and Settings → Security show an **Undo** button while the window is open.

Files already have their own undo (checkpoints, Phase 7b); this covers the rest.

Compensations run the underlying connector function directly (not the gated tool):
the user pressing Undo is the approval.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from namma_agent.core.logger import logger

#: compensation(args, result) -> {"label", "kind", "params", "window_s"} or None
Compensation = Callable[[dict, Any], Optional[dict]]
#: undoer(params) -> {"ok": bool, "message": str}
Undoer = Callable[[dict], dict]

_COMPENSATIONS: dict[str, Compensation] = {}
_UNDOERS: dict[str, Undoer] = {}


def compensate(tool_name: str, fn: Compensation) -> None:
    """Register how to undo ``tool_name`` (called from a tool module's register())."""
    _COMPENSATIONS[tool_name] = fn


def undoer(kind: str, fn: Undoer) -> None:
    """Register what runs for one kind of undo."""
    _UNDOERS[kind] = fn


def has_compensation(tool_name: str) -> bool:
    return tool_name in _COMPENSATIONS


class UndoStore:
    """Undoable actions, one SQLite file (or memory for tests)."""

    def __init__(self, path: Optional[Path] = None, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._timers: dict[str, threading.Timer] = {}
        target = ":memory:"
        if path is not None:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            target = str(path)
        self._db = sqlite3.connect(target, check_same_thread=False)
        self._db.execute("""CREATE TABLE IF NOT EXISTS undo_actions (id TEXT PRIMARY KEY,
            session_id TEXT, tool TEXT NOT NULL, label TEXT NOT NULL, kind TEXT NOT NULL,
            params TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
            state TEXT NOT NULL DEFAULT 'open', message TEXT NOT NULL DEFAULT '')""")
        self._db.commit()

    def record(self, session_id: Optional[str], tool: str, args: dict, result: Any) -> Optional[dict]:
        """After a successful call: store its compensation, if it has one."""
        fn = _COMPENSATIONS.get(tool)
        if fn is None:
            return None
        try:
            spec = fn(args or {}, result)
        except Exception as exc:  # noqa: BLE001 — no undo is better than a broken turn
            logger.info("[undo] no compensation for %s: %s", tool, exc)
            return None
        if not spec or spec.get("kind") not in _UNDOERS:
            return None
        return self.add(session_id, tool, spec["label"], spec["kind"], spec.get("params") or {},
                        float(spec.get("window_s") or 600), uid=spec.get("id"))

    def add(self, session_id: Optional[str], tool: str, label: str, kind: str, params: dict,
            window_s: float, uid: Optional[str] = None) -> dict:
        now = self._clock()
        item = {"id": uid or uuid.uuid4().hex[:12], "session_id": session_id or "", "tool": tool,
                "label": label, "kind": kind, "created": now, "expires": now + window_s, "state": "open"}
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO undo_actions (id, session_id, tool, label, kind, params, "
                             "created, expires, state) VALUES (?,?,?,?,?,?,?,?, 'open')",
                             (item["id"], item["session_id"], tool, label, kind, json.dumps(params),
                              now, item["expires"]))
            self._db.commit()
        return item

    def attach(self, uid: str, session_id: str) -> None:
        """Name the chat an action belongs to (a tool opens its own window before the
        agent knows the chat)."""
        with self._lock:
            self._db.execute("UPDATE undo_actions SET session_id=? WHERE id=? AND session_id=''",
                             (session_id or "", uid))
            self._db.commit()

    def get(self, uid: str) -> Optional[dict]:
        r = self._db.execute("SELECT id, session_id, tool, label, kind, params, created, expires, state, "
                             "message FROM undo_actions WHERE id=?", (uid,)).fetchone()
        if not r:
            return None
        return {"id": r[0], "session_id": r[1], "tool": r[2], "label": r[3], "kind": r[4],
                "params": json.loads(r[5]), "created": r[6], "expires": r[7], "state": r[8], "message": r[9]}

    def open(self, session_id: Optional[str] = None) -> list[dict]:
        """Actions whose undo window is still open (newest first); params left out."""
        q = "SELECT id FROM undo_actions WHERE state='open' AND expires>?"
        args: list = [self._clock()]
        if session_id:
            q += " AND session_id=?"
            args.append(session_id)
        rows = self._db.execute(q + " ORDER BY created DESC LIMIT 50", args).fetchall()
        out = []
        for (uid,) in rows:
            item = self.get(uid)
            if item:
                item.pop("params", None)
                out.append(item)
        return out

    def is_open(self, uid: str) -> bool:
        item = self.get(uid)
        return bool(item and item["state"] == "open" and item["expires"] > self._clock())

    def _finish(self, uid: str, state: str, message: str) -> None:
        with self._lock:
            self._db.execute("UPDATE undo_actions SET state=?, message=? WHERE id=?", (state, message, uid))
            self._db.commit()

    def run(self, uid: str) -> dict:
        """Undo one action now (the user pressed Undo)."""
        item = self.get(uid)
        if item is None:
            return {"ok": False, "error": "Nothing to undo with that id."}
        if item["state"] != "open":
            return {"ok": False, "error": f"Already {item['state']}.", "session_id": item["session_id"]}
        if item["expires"] <= self._clock():
            self._finish(uid, "expired", "")
            return {"ok": False, "error": "The undo window has closed.", "session_id": item["session_id"]}
        timer = self._timers.pop(uid, None)
        if timer is not None:
            timer.cancel()
        # Mark it first: a delayed send checks this flag before it goes out.
        self._finish(uid, "undoing", "")
        try:
            out = _UNDOERS[item["kind"]](item["params"]) or {}
        except Exception as exc:  # noqa: BLE001
            out = {"ok": False, "message": f"{type(exc).__name__}: {exc}"}
        ok = bool(out.get("ok"))
        self._finish(uid, "undone" if ok else "failed", str(out.get("message") or ""))
        logger.info("[undo] %s (%s): %s", item["label"], item["kind"], "undone" if ok else out)
        return {"ok": ok, "message": out.get("message") or ("Undone." if ok else "Couldn't undo it."),
                "label": item["label"], "session_id": item["session_id"]}

    def later(self, uid: str, delay_s: float, fn: Callable[[], None]) -> None:
        """Run ``fn`` after ``delay_s`` unless the action was undone first (a mail's
        send window). ``fn`` runs on a timer thread; the action closes when it ran."""
        def fire() -> None:
            self._timers.pop(uid, None)
            item = self.get(uid)
            if not item or item["state"] != "open":
                return
            try:
                fn()
                self._finish(uid, "done", "")
            except Exception as exc:  # noqa: BLE001
                logger.warning("[undo] delayed step for %s failed: %s", uid, exc)
                self._finish(uid, "failed", str(exc)[:200])
        t = threading.Timer(max(0.0, delay_s), fire)
        t.daemon = True
        self._timers[uid] = t
        t.start()

    def close(self) -> None:
        for t in self._timers.values():
            t.cancel()
        self._db.close()


_store: Optional[UndoStore] = None
_store_lock = threading.Lock()


def get_undo() -> UndoStore:
    global _store
    with _store_lock:
        if _store is None:
            from namma_agent.config import data_dir
            _store = UndoStore(Path(data_dir()) / "undo.db")
        return _store


def set_undo(store: Optional[UndoStore]) -> None:
    global _store
    with _store_lock:
        _store = store
