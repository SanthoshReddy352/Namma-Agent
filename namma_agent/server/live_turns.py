"""What a running turn has shown so far, per chat (owner report 2026-11-29).

A client that opens a chat while its turn is still running — the phone after
switching chats, the desktop after a reload, any device for a turn another one
started — used to see nothing until the reply finished: chat history holds only
finished turns, and the live events had gone by. Every published event passes
through :meth:`LiveTurns.feed`, which keeps the in-flight turn's streamed text,
its activity timeline (thinking, progress notes, tool steps, notices, plan —
folded by the agent's own ``_record_step``, so live and saved steps match) and
its pending approvals. ``GET /api/sessions/{id}`` returns it as ``live`` until
the turn ends.
"""
from __future__ import annotations

import copy
import threading
import time
from typing import Optional

_ENDS = {"turn_result", "turn_cancelled", "error"}


class LiveTurns:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._turns: dict[str, dict] = {}

    def feed(self, event: dict) -> None:
        etype = event.get("type") or ""
        sid = event.get("session_id") or ""
        with self._lock:
            if etype == "approval_resolved":
                # Carries only the approval id: drop it wherever it is pending.
                aid = str(event.get("id") or "")
                for st in self._turns.values():
                    st["approvals"] = [a for a in st["approvals"] if a["id"] != aid]
                return
            if not sid:
                return
            if etype == "session_started":
                self._turns[sid] = {
                    "running": True, "turn_ref": event.get("turn_ref"), "client_ref": event.get("client_ref"),
                    "model": event.get("model") or "", "started_at": time.time(),
                    "text": "", "steps": [], "approvals": [],
                }
                return
            st = self._turns.get(sid)
            if st is None:
                return
            if etype in _ENDS or (etype == "stopped" and not event.get("running")):
                self._turns.pop(sid, None)
                return
            if etype == "token":
                st["text"] += event.get("text") or ""
                return
            if etype == "preamble" and isinstance(event.get("visible"), str):
                st["text"] = event["visible"]
            if etype == "approval_request":
                st["approvals"].append({"id": str(event.get("id")), "tool": event.get("tool"),
                                        "args": event.get("args") or {}})
                return
            from namma_agent.core.agent import _record_step
            try:
                _record_step(st["steps"], etype, event)
            except Exception:  # noqa: BLE001 — a display snapshot must never break publishing
                pass

    def set_prompt(self, session_id: str, text: str) -> None:
        """The running turn's question. The agent saves it to the chat only after
        building the turn's context, so a window that opens the chat in that gap
        (Quick Ask's "Open in full chat", another device) gets it from here."""
        with self._lock:
            st = self._turns.get(session_id)
            if st is not None:
                st["prompt"] = str(text or "")

    def get(self, session_id: str) -> Optional[dict]:
        with self._lock:
            st = self._turns.get(session_id)
            return copy.deepcopy(st) if st else None
