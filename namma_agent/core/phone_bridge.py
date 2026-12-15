"""Phase 21.0: the linked phone's own tools, usable by this agent.

The Android app, while connected over ``/ws``, sends ``phone_hello`` with the tools
it offers (alarms, media keys, Do Not Disturb, photo search, opening apps, ...). Each
becomes a ``phone_<name>`` tool here. Calling one sends ``phone_tool_call`` down that
phone's socket and waits for its ``phone_tool_result``.

Trust stays where it is: a tool the phone marks destructive is registered
destructive, so this agent's approval gate (and the Phase 17 rules) asks first;
sub-agents and untrusted senders never get destructive tools. The phone runs only
tools it advertised, and asks for its own Android permissions itself.

One phone at a time: the most recent to say hello. When its socket closes the tools
go away, so the model never sees a phone tool it can't reach.
"""

from __future__ import annotations

import itertools
import logging
import queue
import re
import threading
from typing import Any, Callable, Optional

logger = logging.getLogger("namma_agent")

PREFIX = "phone_"
CATEGORY = "phone"
#: Phone tools whose results other people wrote (notifications, the clipboard): taint sources (17.4).
UNTRUSTED_CATEGORY = "phone_untrusted"
# Long enough for an Android permission prompt the user has to answer.
CALL_TIMEOUT_S = 90.0
_NAME_OK = re.compile(r"^[a-z][a-z0-9_]{1,48}$")


class PhoneBridge:
    def __init__(self, registry, timeout_s: float = CALL_TIMEOUT_S):
        self._registry = registry
        self._timeout = timeout_s
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._pending: dict[str, queue.Queue] = {}
        self._push: Optional[Callable[[dict], None]] = None
        self._conn: Optional[object] = None
        self._label = ""
        self._names: list[str] = []
        # Phase 23.4: tools the phone offers to this server's code only (the sealed
        # OTP reader's bank SMS), never registered as tools the model can call.
        self._internal: set[str] = set()
        global _active
        _active = self

    # -- connection life ---------------------------------------------------

    def attach(self, conn: object, push: Callable[[dict], None], label: str,
               tools: list[dict]) -> list[str]:
        """A phone said hello: (re)register its tools. Returns the tool names."""
        specs = [t for t in (tools or []) if isinstance(t, dict) and _NAME_OK.match(str(t.get("name", "")))]
        with self._lock:
            self._drop_tools()
            self._conn, self._push, self._label = conn, push, (label or "your phone").strip()[:60]
            names = []
            self._internal = {str(t["name"]) for t in specs if t.get("internal")}
            for spec in specs[:60]:
                if spec.get("internal"):
                    continue
                name = PREFIX + spec["name"]
                self._registry.register(
                    name,
                    f"On the user's phone ({self._label}): {str(spec.get('description', '')).strip()}",
                    _schema(spec.get("parameters")),
                    self._handler(spec["name"]),
                    destructive=bool(spec.get("destructive")),
                    category=UNTRUSTED_CATEGORY if spec.get("untrusted") else CATEGORY,
                )
                names.append(name)
            self._names = names
        logger.info("[phone] %s linked %d tools", self._label, len(names))
        return list(names)

    def detach(self, conn: object) -> None:
        """A socket closed. Only the phone that registered the tools removes them."""
        with self._lock:
            if conn is not self._conn:
                return
            self._drop_tools()
            self._conn = self._push = None
            waiting = list(self._pending.values())
            self._pending.clear()
        for q in waiting:
            q.put({"ok": False, "error": "The phone disconnected before it answered."})
        logger.info("[phone] disconnected; phone tools removed")

    def resolve(self, msg: dict) -> None:
        """``phone_tool_result`` from the phone."""
        with self._lock:
            q = self._pending.pop(str(msg.get("id", "")), None)
        if q is not None:
            q.put(msg)

    @property
    def connected(self) -> bool:
        return self._push is not None

    @property
    def tool_names(self) -> list[str]:
        return list(self._names)

    # -- calls ---------------------------------------------------------------

    def call(self, name: str, args: dict) -> Any:
        # The phone is the owner's: a message from anyone else (a trusted or unknown
        # Telegram/WhatsApp sender) never reaches it, whatever path called the tool.
        from namma_agent.core.trust import get_message_trust
        if get_message_trust() != "owner":
            raise PermissionError("Only the owner's own messages can use the phone.")
        with self._lock:
            push = self._push
            if push is None:
                raise RuntimeError("The phone isn't connected right now. Open the app on it and try again.")
            call_id = f"pc{next(self._ids)}"
            q: queue.Queue = queue.Queue()
            self._pending[call_id] = q
        push({"type": "phone_tool_call", "id": call_id, "name": name, "args": args or {}})
        try:
            reply = q.get(timeout=self._timeout)
        except queue.Empty:
            with self._lock:
                self._pending.pop(call_id, None)
            raise RuntimeError(f"The phone didn't answer within {int(self._timeout)} s "
                               "(the app may be in the background, or a permission prompt is waiting).")
        if not reply.get("ok"):
            raise RuntimeError(str(reply.get("error") or "The phone couldn't do that."))
        text = str(reply.get("result") or "Done.")
        image = reply.get("image")
        if isinstance(image, str) and image:
            return _image_result(name, text, image)
        return text

    def call_internal(self, name: str, args: dict) -> Any:
        """Call a tool the phone offered to this server's code only (never the model)."""
        if name not in self._internal:
            raise RuntimeError(f"The phone doesn't offer '{name}'.")
        return self.call(name, args)

    def _handler(self, phone_name: str) -> Callable[[dict], Any]:
        return lambda args: self.call(phone_name, args)

    def _drop_tools(self) -> None:
        for name in self._names:
            self._registry.unregister(name)
        self._names = []


_active: Optional["PhoneBridge"] = None


def active_bridge() -> Optional["PhoneBridge"]:
    """The bridge of this process (None before the service made one)."""
    return _active


#: Largest picture the phone may send (base64 characters, ~3 MB of JPEG).
MAX_IMAGE_B64 = 4_000_000


def _image_result(name: str, text: str, b64: str):
    """A phone tool's picture (21.5 hands-mode screenshot): saved as a JPEG and handed
    on as ``data["path"]``, which ``core/images.tool_image`` shows the model."""
    import base64
    import tempfile
    import time
    from pathlib import Path

    from namma_agent.core.tools import ToolResult
    raw = b""
    if len(b64) <= MAX_IMAGE_B64:
        try:
            raw = base64.b64decode(b64, validate=True)
        except (ValueError, TypeError):
            raw = b""
    if not raw.startswith(b"\xff\xd8"):
        return text + "\n(The phone sent a picture that couldn't be read.)"
    safe = re.sub(r"[^a-z0-9_]", "_", name.lower())[:40]
    out = Path(tempfile.gettempdir()) / f"namma_phone_{safe}_{int(time.time() * 1000)}.jpg"
    out.write_bytes(raw)
    # Another app's screen: what's on it was written by others.
    return ToolResult(ok=True, content=f"{text}\nScreenshot saved to {out}", data={"path": str(out)},
                      provenance="untrusted")


def _schema(params: Any) -> dict:
    if isinstance(params, dict) and params.get("type") == "object":
        return params
    return {"type": "object", "properties": {}}
