"""Phase 26.11: a hosted brain with local hands.

When the desktop app is linked to a hosted agent (the owner's VPS, a home server), the agent's
brain runs there, but the screen, mouse and keyboard are on the user's Windows PC. The desktop app
starts its bundled backend in **hands-only** mode (``python -m namma_agent hands``: no agent, no
memory, a loopback server for the shell's frames and layer) and that process links to this server's
``/ws`` with the desktop's device key:

* hands → brain ``desktop_hello`` {protocol, label, platform, tools}; brain → hands
  ``desktop_ready`` {protocol} (or ``desktop_refused`` {error} for a protocol it can't speak).
* brain → hands ``desktop_tool_call`` {id, name: look | do, args, mode, session_id};
  hands → brain ``desktop_event`` {id, kind, …} while it runs (a notice, a countdown, a pause,
  an audit row) and ``desktop_tool_result`` {id, ok, content, error, image, marks, front_app, …}.
* brain → hands ``desktop_control`` {op: stop | resume | countdown | end, …} for the panel's
  Stop, Resume and countdown answers, and the run's end.

The brain keeps Doom's tools (``doom_look`` / ``doom_do``) and their gate: the approval cards, the
risk classes, the policy facts. Only the acting moves: the tool handlers forward here when hands
are linked. The hands check everything again on their own (blocked keys, secure prompts, password
fields, the app lists) and stop on Esc twice or the user's mouse without asking the brain.

Pictures pass through this server on their way to the model and stay in its RAM (``screen_feed``'s
look store), never in a file, the database or a log. One desktop at a time: the newest hello wins;
when its socket closes the waiting call fails at once and nothing is retried.
"""
from __future__ import annotations

import base64
import itertools
import logging
import queue
import threading
import time
from typing import Any, Callable, Optional

logger = logging.getLogger("namma_agent")

#: The hands ↔ brain protocol. Raise it for a change an older side can't follow.
PROTOCOL = 1
#: Oldest hands protocol this brain still speaks.
MIN_PROTOCOL = 1
TOOLS = ("look", "do")
LOOK_TIMEOUT_S = 45.0
#: A batch can wait on the user (a pause, a secure prompt, a countdown): long, but not forever.
DO_TIMEOUT_S = 15 * 60.0
#: Largest picture the hands may send (base64 characters, ~3 MB of JPEG).
MAX_IMAGE_B64 = 4_000_000
LINK_LOST = "Lost the connection to the desktop app, so Doom stopped. Nothing was retried."
UPDATE_SERVER = "Update your server to use Doom: it's older than this desktop app."
UPDATE_APP = "Update the desktop app to use Doom with this server: the app is older than the server."


class HandsError(RuntimeError):
    pass


class _Call:
    def __init__(self, on_event: Optional[Callable[[dict], None]]):
        self.q: queue.Queue = queue.Queue()
        self.on_event = on_event


class HandsBridge:
    def __init__(self):
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._pending: dict[str, _Call] = {}
        self._push: Optional[Callable[[dict], None]] = None
        self._conn: Optional[object] = None
        self._label = ""
        self.protocol = 0
        self.front_app = ""          # the app in front at the last result (keys and text go there)
        self.front_title = ""        # 26.14: its title (does it name a file?)
        self.last_rtt_ms: Optional[float] = None
        global _active
        _active = self

    # ── connection life ──────────────────────────────────────────────────────

    def attach(self, conn: object, push: Callable[[dict], None], hello: dict) -> dict:
        """A desktop said hello. Returns the reply to send (desktop_ready or desktop_refused)."""
        try:
            proto = int(hello.get("protocol") or 0)
        except (TypeError, ValueError):
            proto = 0
        if proto < MIN_PROTOCOL:
            return {"type": "desktop_refused", "protocol": PROTOCOL, "error": UPDATE_APP}
        if proto > PROTOCOL:
            # The hands are newer than this server: they say "Update your server" themselves too.
            return {"type": "desktop_refused", "protocol": PROTOCOL, "error": UPDATE_SERVER}
        with self._lock:
            old = self._conn
            waiting = list(self._pending.values()) if old is not None and old is not conn else []
            if waiting:
                self._pending.clear()
            self._conn, self._push = conn, push
            self._label = " ".join(str(hello.get("label") or "your computer").split())[:60]
            self.protocol = proto
        for c in waiting:
            c.q.put({"ok": False, "error": LINK_LOST})
        logger.info("[hands] %s linked (protocol %d)", self._label, proto)
        return {"type": "desktop_ready", "protocol": PROTOCOL, "tools": list(TOOLS)}

    def detach(self, conn: object) -> bool:
        """A socket closed: only the desktop that linked drops the hands. Every waiting call fails
        at once with :data:`LINK_LOST` (never retried)."""
        with self._lock:
            if conn is not self._conn or conn is None:
                return False
            self._conn = self._push = None
            self.protocol = 0
            waiting = list(self._pending.values())
            self._pending.clear()
        for c in waiting:
            c.q.put({"ok": False, "error": LINK_LOST})
        logger.info("[hands] the desktop's link closed")
        return True

    @property
    def connected(self) -> bool:
        return self._push is not None

    @property
    def label(self) -> str:
        return self._label

    def resolve(self, msg: dict) -> None:
        """``desktop_tool_result`` from the hands."""
        with self._lock:
            c = self._pending.pop(str(msg.get("id", "")), None)
        if c is not None:
            c.q.put(msg)

    def event(self, msg: dict) -> None:
        """``desktop_event`` from the hands while a call runs: passed to that call's listener."""
        with self._lock:
            c = self._pending.get(str(msg.get("id", "")))
        if c is not None and c.on_event is not None:
            try:
                c.on_event(msg)
            except Exception as exc:  # noqa: BLE001 — a panel event never breaks the call
                logger.debug("[hands] event listener failed: %s", exc)

    def control(self, op: str, **fields) -> bool:
        """Tell the hands: stop, resume, a countdown answer, the run's end."""
        with self._lock:
            push = self._push
        if push is None:
            return False
        try:
            push({"type": "desktop_control", "op": op, **fields})
            return True
        except Exception:  # noqa: BLE001
            return False

    # ── calls ────────────────────────────────────────────────────────────────

    def call(self, name: str, args: dict, *, mode: str, session_id: str = "",
             on_event: Optional[Callable[[dict], None]] = None,
             should_cancel: Optional[Callable[[], bool]] = None, settings: Optional[dict] = None) -> dict:
        """Run one Doom tool on the hands and wait for its result dict. Raises :class:`HandsError`
        when the hands aren't linked, the link drops, or the run is stopped here."""
        from namma_agent.core.trust import get_message_trust
        if get_message_trust() != "owner":
            raise HandsError("Only the owner's own messages can use the computer.")
        if name not in TOOLS:
            raise HandsError(f"The desktop doesn't offer '{name}'.")
        with self._lock:
            push = self._push
            if push is None:
                raise HandsError("The desktop app isn't linked to this server right now: open it on your "
                                 "PC (Settings → hosted agent) and try again.")
            call_id = f"hc{next(self._ids)}"
            c = _Call(on_event)
            self._pending[call_id] = c
        started = time.monotonic()
        push({"type": "desktop_tool_call", "id": call_id, "name": name, "args": args or {},
              "mode": mode, "session_id": session_id, "settings": settings or {}})
        deadline = started + (LOOK_TIMEOUT_S if name == "look" else DO_TIMEOUT_S)
        stopped_sent = False
        while True:
            try:
                reply = c.q.get(timeout=0.25)
                break
            except queue.Empty:
                pass
            if should_cancel is not None and not stopped_sent and should_cancel():
                # Stop pressed here: the hands stop at once; their answer still ends the call.
                self.control("stop", reason="stop")
                stopped_sent = True
                deadline = min(deadline, time.monotonic() + 5.0)
            if time.monotonic() >= deadline:
                with self._lock:
                    self._pending.pop(call_id, None)
                self.control("stop", reason="timeout")
                raise HandsError("The desktop didn't answer in time, so Doom stopped it.")
        self.last_rtt_ms = round((time.monotonic() - started) * 1000, 1)
        if reply.get("ok") is False and reply.get("error") == LINK_LOST:
            raise HandsError(LINK_LOST)
        if reply.get("front_app") is not None:
            self.front_app = str(reply.get("front_app") or "")
        if reply.get("front_title") is not None:
            self.front_title = str(reply.get("front_title") or "")
        return reply


_active: Optional[HandsBridge] = None


def active() -> Optional[HandsBridge]:
    """The bridge of this process (None before the service made one)."""
    return _active


def ensure() -> HandsBridge:
    """The bridge of this process, made on the first hello (a server that never links hands has none)."""
    return _active if _active is not None else HandsBridge()


def linked() -> bool:
    b = _active
    return b is not None and b.connected


def picture(reply: dict) -> Optional[bytes]:
    """The JPEG in a hands result (base64), or None when there's none or it isn't a JPEG."""
    b64 = reply.get("image")
    if not isinstance(b64, str) or not b64 or len(b64) > MAX_IMAGE_B64:
        return None
    try:
        raw = base64.b64decode(b64, validate=True)
    except (ValueError, TypeError):
        return None
    return raw if raw.startswith(b"\xff\xd8") else None


def clean_marks(marks: Any) -> list[dict]:
    """The hands' marks, as much as the brain needs to judge a step: n, role, name, app, password."""
    out = []
    for m in marks if isinstance(marks, list) else []:
        if not isinstance(m, dict):
            continue
        try:
            n = int(m.get("n"))
        except (TypeError, ValueError):
            continue
        out.append({"n": n, "role": str(m.get("role") or "")[:40], "name": str(m.get("name") or "")[:200],
                    "app": str(m.get("app") or "")[:80], "handle": int(m.get("handle") or 0),
                    "password": bool(m.get("password")), "remote": True})
        if len(out) >= 400:
            break
    return out
