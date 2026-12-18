"""Phase 26.3: what the desktop shell's on-screen layer draws while the agent uses the computer.

Windows has one system cursor and it's the user's, so the agent gets its own: before each desktop
action the backend publishes ``desktop_layer {op: "cursor", x, y, action, rect?, to?}`` and waits
the glide, so the user sees where the agent is going before the real input lands (and sees it for
accessibility actions too, which never move the mouse). The same event channel carries the "{name}
is using your computer" border (``op: "border"``; the tkinter border is now only for a backend with
no shell) and Guide-mode ink (``op: "ink"`` / ``"clear"``).

Points are physical pixels in virtual-desktop space (what SendInput and UI Automation use); the
shell converts them per display. Everything here is best-effort and never raises: no shell, no
layer, and the action goes ahead as before.
"""
from __future__ import annotations

import itertools
import threading
import time
from typing import Optional

from namma_agent.core import desktop

GLIDE_MS = 280          # the cursor's trip to its target (26.5's Action speed will set this)
INK_KINDS = ("pointer", "circle", "arrow", "note", "text")

_lock = threading.Lock()
_ids = itertools.count(1)


def available() -> bool:
    """True when a desktop shell is listening (it draws the layer)."""
    return desktop.enabled() and desktop.has_sink()


def _publish(payload: dict) -> bool:
    return desktop.publish("desktop_layer", {**payload, "ts": time.time()})


def _pt(v) -> Optional[int]:
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None


def before_action(x, y, action: str, *, rect=None, to=None, amount: int = 0, label: str = "",
                  glide_ms: int = GLIDE_MS) -> bool:
    """Glide the agent's cursor to (x, y), outline ``rect`` ([x, y, w, h]) if given, and wait for
    the glide so the real input lands after it. True when the layer drew it.

    The text being typed is never sent: the layer only shows a caret."""
    px, py = _pt(x), _pt(y)
    if px is None or py is None:
        return False
    msg: dict = {"op": "cursor", "x": px, "y": py, "action": str(action or "move"), "ms": int(glide_ms)}
    if rect is not None:
        r = [_pt(v) for v in list(rect)[:4]]
        if len(r) == 4 and None not in r and r[2] > 0 and r[3] > 0:
            msg["rect"] = r
    if to is not None:
        t = [_pt(v) for v in list(to)[:2]]
        if len(t) == 2 and None not in t:
            msg["to"] = t
    if amount:
        msg["amount"] = int(amount)
    if label:
        msg["label"] = str(label)[:80]
    if not _publish(msg):
        return False
    if glide_ms > 0:
        time.sleep(glide_ms / 1000)
    return True


def border(on: bool, label: str = "") -> bool:
    return _publish({"op": "border", "on": bool(on), "label": str(label or "")[:120]})


def ink(kind: str, x, y, *, to=None, r=None, text: str = "") -> Optional[str]:
    """Draw one Guide-mode mark at a physical point. Returns its id, or None when nothing drew it."""
    if kind not in INK_KINDS:
        raise ValueError(f"kind must be one of {', '.join(INK_KINDS)}")
    px, py = _pt(x), _pt(y)
    if px is None or py is None:
        raise ValueError("x and y must be numbers")
    with _lock:
        ink_id = f"ink-{next(_ids)}"
    msg: dict = {"op": "ink", "id": ink_id, "kind": kind, "x": px, "y": py, "text": str(text or "")[:200]}
    if kind == "arrow":
        t = [_pt(v) for v in list(to or [])[:2]]
        if len(t) != 2 or None in t:
            raise ValueError("an arrow needs to=[x, y], where it points")
        msg["to"] = t
    if kind == "circle" and r is not None:
        msg["r"] = max(8, _pt(r) or 40)
    return ink_id if _publish(msg) else None


def clear(what: str = "ink") -> bool:
    return _publish({"op": "clear", "what": "ink" if what == "ink" else "all"})
