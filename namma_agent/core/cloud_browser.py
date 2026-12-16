"""Phase 24.4 (Lab: ``cloud_browser``): watch the agent's browser live and take it over.

The agent's browser can be a Chromium on the user's own server (D-6: self-hosted
only; ``browser.cloud.cdp_url``, see ``deploy/cloud-browser/``) or the visible one on
this computer. Either way, while someone is watching:

* **Live view** — a CDP screencast (``Page.startScreencast``) of the agent's page.
  Frames go only to the clients that asked (``browser_watch``), at most ~6 a second.
* **Take over** — a client sends ``browser_takeover {on: true}``: the agent's browser
  commands are refused until the user hands it back, and the client's taps, scrolls
  and keys are sent to the page through CDP ``Input.*``.
* **Hand over** — the agent can ask for it (``browser_hand_over``: a sign-in, a
  captcha, a code it must not see). The request appears on every client; the tool
  waits until the user hands the browser back, or the wait runs out.

Inputs are accepted only while the user has control, and only from authenticated
clients of this agent. Nothing here types or clicks on its own.
"""
from __future__ import annotations

import base64
import threading
import time
from typing import Any, Callable, Optional

from namma_agent.core.logger import logger

FRAME_MIN_GAP_S = 0.16          # ≤ ~6 frames a second to the clients
HANDOVER_MAX_S = 600            # the longest the agent waits for the user
_KEYS = {  # key name → (CDP key, code, windowsVirtualKeyCode)
    "Enter": ("Enter", "Enter", 13), "Tab": ("Tab", "Tab", 9), "Backspace": ("Backspace", "Backspace", 8),
    "Delete": ("Delete", "Delete", 46), "Escape": ("Escape", "Escape", 27),
    "ArrowUp": ("ArrowUp", "ArrowUp", 38), "ArrowDown": ("ArrowDown", "ArrowDown", 40),
    "ArrowLeft": ("ArrowLeft", "ArrowLeft", 37), "ArrowRight": ("ArrowRight", "ArrowRight", 39),
    "Home": ("Home", "Home", 36), "End": ("End", "End", 35), "PageUp": ("PageUp", "PageUp", 33),
    "PageDown": ("PageDown", "PageDown", 34),
}


def input_commands(evt: dict, width: int, height: int) -> list[tuple[str, dict]]:
    """A client's input event → CDP ``Input.*`` commands. Coordinates arrive as 0..1 of
    the frame and become page pixels. Unknown events give nothing (pure, tested)."""
    kind = str(evt.get("kind") or "")

    def xy() -> tuple[float, float]:
        try:
            x = min(max(float(evt.get("x")), 0.0), 1.0) * width
            y = min(max(float(evt.get("y")), 0.0), 1.0) * height
        except (TypeError, ValueError):
            raise ValueError("bad coordinates") from None
        return round(x, 1), round(y, 1)
    if kind == "click":
        x, y = xy()
        base = {"x": x, "y": y, "button": "left", "clickCount": 1}
        return [("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y}),
                ("Input.dispatchMouseEvent", {"type": "mousePressed", **base}),
                ("Input.dispatchMouseEvent", {"type": "mouseReleased", **base})]
    if kind == "wheel":
        x, y = xy()
        try:
            dy = max(-3000.0, min(3000.0, float(evt.get("dy") or 0)))
        except (TypeError, ValueError):
            dy = 0.0
        return [("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": dy})]
    if kind == "text":
        text = str(evt.get("text") or "")[:500]
        return [("Input.insertText", {"text": text})] if text else []
    if kind == "key":
        k = _KEYS.get(str(evt.get("key") or ""))
        if not k:
            return []
        key, code, vk = k
        common = {"key": key, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
        down = {"type": "keyDown", **common}
        if key == "Enter":
            down["text"] = "\r"
        return [("Input.dispatchKeyEvent", down), ("Input.dispatchKeyEvent", {"type": "keyUp", **common})]
    return []


class LiveBrowser:
    """One per process. ``controller()`` returns the agent's BrowserController (or None)."""

    def __init__(self, controller: Callable[[], Any], clock=time.monotonic):
        self._controller = controller
        self._clock = clock
        self._lock = threading.Lock()
        self._watchers: dict[str, Callable[[dict], None]] = {}
        self._publish: Callable[[dict], None] = lambda _m: None
        self._session = None
        self._session_page = None
        self._pending_ack: Optional[int] = None
        self._latest: Optional[dict] = None
        self._last_sent = 0.0
        self._size = (1280, 800)
        self._handback = threading.Event()
        self._request: Optional[dict] = None

    # ── wiring ──────────────────────────────────────────────────────────────
    def set_publisher(self, fn: Callable[[dict], None]) -> None:
        self._publish = fn

    def state(self) -> dict:
        ctrl = self._controller()
        return {
            "running": bool(ctrl is not None and ctrl.running()),
            "cloud": bool(ctrl is not None and getattr(ctrl, "cdp_url", "")),
            "url": ctrl.current_url() if ctrl is not None else "",
            "control": "user" if (ctrl is not None and ctrl.user_control) else "agent",
            "request": self._request,
            "watchers": len(self._watchers),
        }

    # ── live view ───────────────────────────────────────────────────────────
    def watch(self, client: str, push: Optional[Callable[[dict], None]]) -> dict:
        """Start (push given) or stop (None) sending frames to one client."""
        with self._lock:
            if push is None:
                self._watchers.pop(client, None)
            else:
                self._watchers[client] = push
            n = len(self._watchers)
        ctrl = self._controller()
        if ctrl is None or not ctrl.running():
            return {**self.state(), "note": "The agent's browser isn't open yet."}
        if n and self._hook not in ctrl.idle_hooks:
            ctrl.idle_hooks.append(self._hook)
        if not n:
            self._stop(ctrl)
            if ctrl.user_control:
                # Nobody is watching any more (the panel closed, the phone went away):
                # never leave the agent paused behind a takeover no one can hand back.
                self.takeover(False, "closed")
        elif self._latest is not None and push is not None:
            push(self._latest)                    # the newest frame at once
        return self.state()

    def attach(self, ctrl) -> None:
        """A browser just started: begin frames for anyone already watching."""
        if self._watchers and self._hook not in ctrl.idle_hooks:
            ctrl.idle_hooks.append(self._hook)
        self._session = self._session_page = None

    def _stop(self, ctrl) -> None:
        if self._hook in ctrl.idle_hooks:
            ctrl.idle_hooks.remove(self._hook)
        sess = self._session
        self._session = self._session_page = None
        if sess is not None:
            try:
                ctrl._call(lambda _p: sess.send("Page.stopScreencast"), timeout=10, agent=False)  # noqa: SLF001
            except Exception:  # noqa: BLE001
                pass

    def _hook(self, page) -> None:
        """Runs on the browser's thread while it is idle: (re)start the screencast for
        the current page, acknowledge the last frame, and pump CDP events."""
        if not self._watchers:
            return
        if self._session is None or self._session_page is not page:
            self._start(page)
        if self._pending_ack is not None and self._session is not None:
            ack, self._pending_ack = self._pending_ack, None
            try:
                self._session.send("Page.screencastFrameAck", {"sessionId": ack})
            except Exception:  # noqa: BLE001
                self._session = None
        page.wait_for_timeout(30)                 # lets CDP events (frames) arrive

    def _start(self, page) -> None:
        try:
            sess = page.context.new_cdp_session(page)
        except Exception as exc:  # noqa: BLE001 — Firefox has no CDP
            logger.info("[live-browser] no CDP session: %s", exc)
            self._session = None
            return
        sess.on("Page.screencastFrame", self._on_frame)
        vp = page.viewport_size or {}
        try:
            w, h = page.evaluate("[innerWidth, innerHeight]")
            self._size = (int(w) or 1280, int(h) or 800)
        except Exception:  # noqa: BLE001
            self._size = (int(vp.get("width") or 1280), int(vp.get("height") or 800))
        sess.send("Page.startScreencast", {"format": "jpeg", "quality": 60, "maxWidth": 1280,
                                           "maxHeight": 1280, "everyNthFrame": 1})
        self._session, self._session_page = sess, page

    def _on_frame(self, params: dict) -> None:
        self._pending_ack = params.get("sessionId")
        meta = params.get("metadata") or {}
        try:
            self._size = (int(meta.get("deviceWidth") or self._size[0]), int(meta.get("deviceHeight") or self._size[1]))
        except (TypeError, ValueError):
            pass
        # Never self.state() here: this runs on the browser's own thread, and
        # current_url() would wait on that same thread.
        ctrl = self._controller()
        frame = {"type": "browser_frame", "data": params.get("data") or "", "width": self._size[0],
                 "height": self._size[1], "control": "user" if (ctrl is not None and ctrl.user_control) else "agent"}
        self._latest = frame
        now = self._clock()
        if now - self._last_sent < FRAME_MIN_GAP_S:
            return
        self._last_sent = now
        for push in list(self._watchers.values()):
            try:
                push(frame)
            except Exception:  # noqa: BLE001
                pass

    # ── take over / hand back ───────────────────────────────────────────────
    def takeover(self, on: bool, who: str = "you") -> dict:
        ctrl = self._controller()
        if ctrl is None:
            return {**self.state(), "error": "The agent's browser isn't open."}
        ctrl.user_control = bool(on)
        ctrl.user_control_reason = (self._request or {}).get("reason", "") if on else ""
        if not on:
            self._request = None
            self._handback.set()
        self._publish({"type": "browser_control", "control": "user" if on else "agent", "by": who,
                       "request": self._request})
        return self.state()

    def send_input(self, evt: dict) -> dict:
        ctrl = self._controller()
        if ctrl is None or not ctrl.user_control:
            return {"ok": False, "error": "Take over the browser first."}
        try:
            cmds = input_commands(evt, *self._size)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        if not cmds:
            return {"ok": False, "error": "Unknown input."}

        def run(page):
            sess = self._session if self._session_page is page else page.context.new_cdp_session(page)
            for method, params in cmds:
                sess.send(method, params)
            return True
        try:
            ctrl._call(run, timeout=15, agent=False)  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        return {"ok": True}

    def hand_over(self, reason: str, timeout: float = 300.0, stop: Callable[[], bool] = lambda: False) -> dict:
        """The agent asks the user to take the browser for one step and waits."""
        ctrl = self._controller()
        if ctrl is None or not ctrl.running():
            return {"ok": False, "error": "The agent's browser isn't open."}
        self._handback.clear()
        self._request = {"reason": str(reason or "")[:200], "at": time.time()}
        self._publish({"type": "browser_handoff", "reason": self._request["reason"], "url": ctrl.current_url()})
        deadline = self._clock() + max(5.0, min(float(timeout), HANDOVER_MAX_S))
        while self._clock() < deadline:
            if self._handback.wait(0.5):
                return {"ok": True, "handed_back": True, "url": ctrl.current_url()}
            if stop():
                break
        self._request = None
        self._publish({"type": "browser_control", "control": "user" if ctrl.user_control else "agent",
                       "request": None})
        return {"ok": False, "handed_back": False,
                "error": "The user didn't hand the browser back in time." if not stop() else "Stopped."}


def frame_bytes(frame: dict) -> bytes:
    """Decode a frame's JPEG (tests and the phone's preview)."""
    return base64.b64decode(frame.get("data") or "")


_live: Optional[LiveBrowser] = None
_live_lock = threading.Lock()


def get_live() -> LiveBrowser:
    global _live
    with _live_lock:
        if _live is None:
            def ctrl():
                from namma_agent.tools import browser
                with browser._controller_lock:              # noqa: SLF001 — never starts a browser
                    return browser._controller              # noqa: SLF001
            _live = LiveBrowser(ctrl)
        return _live


def set_live(lb: Optional[LiveBrowser]) -> None:
    global _live
    with _live_lock:
        _live = lb
