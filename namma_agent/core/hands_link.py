"""Phase 26.11: the hands' side of a hosted brain — runs on the user's Windows PC.

The desktop app starts ``python -m namma_agent hands`` when it is linked to a hosted agent. This
module links that process to the brain's ``/ws`` with the desktop's device key (the route the app
already uses: SSH tunnel, public HTTPS, LAN), says ``desktop_hello``, and runs the brain's
``desktop_tool_call``s here with Doom's own code (``tools/doom.py``): every local check still runs —
blocked keys, secure prompts, password fields, the app lists, Esc twice and the user's mouse.

Only what the brain asks for goes up: a look (the settled, marked JPEG ≤ 1366 px and its marks)
when it calls ``look`` or after a batch it ran. Nothing streams on its own.

When the link drops, input stops at once (held keys let go, the layer cleared, any wait for
Resume woken), pictures are dropped and nothing is retried: the brain must ask again.
"""
from __future__ import annotations

import asyncio
import json
import logging
import platform
import threading
import time
from typing import Callable, Optional

from namma_agent.core import hands_bridge

logger = logging.getLogger("namma_agent")

READY_WAIT_S = 8.0           # an older server never answers desktop_hello
RETRY_S = (1, 2, 4, 8, 15, 30)


class HandsLink:
    """One link to the brain, reconnecting until :meth:`close`. ``tell(kind, text)`` reaches the
    desktop app (its tray / a notification): ``linked``, ``update_server``, ``refused``,
    ``link_lost``."""

    def __init__(self, brain_url: str, token: str, label: str = "", tell: Optional[Callable[[str, str], None]] = None,
                 runner: Optional[Callable[[dict, Callable[[dict], None]], dict]] = None):
        self.url = brain_url.rstrip("/").replace("https://", "wss://").replace("http://", "ws://") + "/ws"
        self.token = token
        self.label = label or platform.node() or "this PC"
        self.tell = tell or (lambda kind, text: None)
        self.runner = runner or run_call
        self.state = "connecting"          # connecting | linked | update_server | refused | closed
        self.error = ""
        self.rtt_ms: Optional[float] = None
        self.server_protocol = 0
        self._closed = threading.Event()
        self._busy = threading.Event()     # a call is running here
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._ws = None
        self._thread: Optional[threading.Thread] = None

    # ── life ────────────────────────────────────────────────────────────────

    def start(self) -> None:
        self._thread = threading.Thread(target=lambda: asyncio.run(self._main()), name="hands-link", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._closed.set()
        self.state = "closed"
        loop, ws = self._loop, self._ws
        if loop is not None and ws is not None:
            try:
                asyncio.run_coroutine_threadsafe(ws.close(), loop)
            except RuntimeError:
                pass

    def status(self) -> dict:
        return {"state": self.state, "error": self.error, "rtt_ms": self.rtt_ms, "busy": self._busy.is_set(),
                "server_protocol": self.server_protocol, "protocol": hands_bridge.PROTOCOL}

    async def _main(self) -> None:
        import websockets
        self._loop = asyncio.get_running_loop()
        attempt = 0
        while not self._closed.is_set():
            try:
                async with websockets.connect(self.url, additional_headers={"X-Namma-Token": self.token},
                                              max_size=8 * 1024 * 1024, open_timeout=15,
                                              ping_interval=20, ping_timeout=20) as ws:
                    self._ws = ws
                    attempt = 0
                    await self._session(ws)
            except Exception as exc:  # noqa: BLE001 — any failure: drop to "lost", then retry
                self.error = str(exc)[:200]
            self._ws = None
            self._lost()
            if self._closed.is_set():
                return
            wait = 60 if self.state in ("update_server", "refused") else RETRY_S[min(attempt, len(RETRY_S) - 1)]
            attempt += 1
            await asyncio.sleep(wait)

    async def _session(self, ws) -> None:
        send_lock = asyncio.Lock()

        async def send(msg: dict) -> None:
            async with send_lock:
                await ws.send(json.dumps(msg))

        def send_threadsafe(msg: dict) -> None:
            fut = asyncio.run_coroutine_threadsafe(send(msg), self._loop)
            try:
                fut.result(timeout=30)
            except Exception as exc:  # noqa: BLE001
                logger.debug("[hands] send failed: %s", exc)

        self._send = send_threadsafe
        await send({"type": "desktop_hello", "protocol": hands_bridge.PROTOCOL, "label": self.label,
                    "platform": platform.system().lower(), "tools": list(hands_bridge.TOOLS)})
        hello_at = time.monotonic()
        ready = False
        ping_at = 0.0
        while not self._closed.is_set():
            timeout = max(0.1, READY_WAIT_S - (time.monotonic() - hello_at)) if not ready else 30.0
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
            except asyncio.TimeoutError:
                if not ready and self.state != "update_server":
                    self.state = "update_server"
                    self.error = hands_bridge.UPDATE_SERVER
                    self.tell("update_server", hands_bridge.UPDATE_SERVER)
                continue
            if isinstance(raw, bytes):
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            kind = msg.get("type")
            if kind == "desktop_ready":
                ready = True
                self.server_protocol = int(msg.get("protocol") or 0)
                self.state, self.error = "linked", ""
                self.tell("linked", "")
                ping_at = time.monotonic()
                await send({"type": "ping"})
            elif kind == "pong" and ping_at:
                self.rtt_ms = round((time.monotonic() - ping_at) * 1000, 1)
                ping_at = 0.0
                logger.info("[hands] linked; round trip %.0f ms", self.rtt_ms)
            elif kind == "desktop_refused":
                self.state = "refused"
                self.error = str(msg.get("error") or "The server refused this desktop's hands.")
                self.tell("refused", self.error)
                return
            elif kind == "desktop_tool_call" and ready:
                threading.Thread(target=self._run_call, args=(msg,), name="hands-call", daemon=True).start()
            elif kind == "desktop_control" and ready:
                control(msg)

    def _run_call(self, msg: dict) -> None:
        call_id = str(msg.get("id") or "")

        def event(ev: dict) -> None:
            self._send({"type": "desktop_event", "id": call_id, **ev})

        self._busy.set()
        try:
            out = self.runner(msg, event)
        except Exception as exc:  # noqa: BLE001 — a crash in a call is an answer, never a hang
            logger.exception("[hands] call failed")
            out = {"ok": False, "error": f"The desktop couldn't do that: {exc}"}
        finally:
            self._busy.clear()
        self._send({"type": "desktop_tool_result", "id": call_id, **out})

    def report(self, ev: dict) -> None:
        """An event with no call (Esc twice, a pause) for the brain, if linked."""
        send = getattr(self, "_send", None)
        if send is not None and self.state == "linked" and self._ws is not None:
            threading.Thread(target=send, args=({"type": "desktop_event", **ev},), daemon=True).start()

    def busy(self) -> bool:
        return self._busy.is_set()

    def _lost(self) -> None:
        """The link is gone: stop all input now, keep nothing, retry nothing."""
        was_linked = self.state == "linked"
        if self.state == "linked":
            self.state = "connecting"
        if was_linked and (self._busy.is_set() or _recently_acting()):
            lost_stop()
            self.tell("link_lost", "Lost the connection to your server, so Doom stopped.")
        else:
            _drop_pictures()


def _recently_acting() -> bool:
    try:
        from namma_agent.core import desktop_screen as ds
        return ds.recently_driving() or ds.paused()
    except Exception:  # noqa: BLE001
        return False


def _drop_pictures() -> None:
    try:
        from namma_agent.core import screen_feed
        screen_feed.clear()
    except Exception:  # noqa: BLE001
        pass


def lost_stop() -> None:
    """Stop every desktop action at once (no brain to ask) and drop what Doom saw."""
    from namma_agent.core import desktop_screen as ds
    from namma_agent.core import doom
    try:
        ds.stop("link_lost", hooks=False)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[hands] stop failed: %s", exc)
    for sid in list(doom._runs):
        doom.cancel(sid)
        doom.end(sid)
    _drop_pictures()


# ── the brain's controls ─────────────────────────────────────────────────────

def control(msg: dict) -> None:
    from namma_agent.core import desktop_screen as ds
    from namma_agent.core import doom
    op = msg.get("op")
    if op == "stop":
        ds.stop(str(msg.get("reason") or "stop"), hooks=False)
    elif op == "resume":
        ds.resume("resume")
    elif op == "countdown":
        doom.answer_countdown(str(msg.get("id") or ""), str(msg.get("answer") or ""))
    elif op == "end":
        doom.end(str(msg.get("session_id") or ""))
    elif op == "new_ask":
        # The same rule as the local server: a new ask lifts a stop's hold; a message while a turn
        # waits for Resume ends that wait.
        if msg.get("busy") and ds.paused():
            ds.release_wait("the user sent a new message")
        elif not msg.get("busy"):
            ds.clear_stop(pause=bool(msg.get("pause", True)))


# ── one call, run here ───────────────────────────────────────────────────────

_seen_cache: dict = {}


def _app_of(handle: int) -> str:
    from namma_agent.tools import desktop_control as tdc
    if handle in _seen_cache:
        return _seen_cache[handle]
    try:
        app = tdc._seen(handle)[1]
    except Exception:  # noqa: BLE001
        app = ""
    _seen_cache[handle] = app
    return app


def _look_payload(res) -> dict:
    """A look's picture (base64 JPEG), its marks with their apps, and the window in front."""
    from namma_agent.core import desktop_screen as ds
    from namma_agent.core import screen_feed
    out: dict = {}
    data = res.data if isinstance(getattr(res, "data", None), dict) else {}
    ref = data.get("look")
    if ref:
        pic = screen_feed.image_for(str(ref))
        if pic:
            out["image"] = pic["data"]
    _seen_cache.clear()
    marks = []
    for n, m in sorted(screen_feed._marks.items()):
        h = int(m.get("handle") or 0)
        marks.append({"n": n, "role": m.get("role", ""), "name": m.get("name", ""), "handle": h,
                      "app": _app_of(h), "password": bool(m.get("password"))})
    out["marks"] = marks
    out["handle"] = int(data.get("handle") or 0)
    try:
        front = ds.user_window()
        out["front_app"] = _app_of(front)
        from namma_agent.tools import desktop_control as tdc
        out["front_title"] = str(tdc._seen(front)[0] or "")[:200]   # 26.14: saving over a named file asks
    except Exception:  # noqa: BLE001
        out["front_app"] = ""
        out["front_title"] = ""
    return out


def run_call(msg: dict, event: Callable[[dict], None]) -> dict:
    """Run one ``desktop_tool_call`` here with Doom's own code; answer like the brain's tool."""
    from namma_agent.core import doom
    from namma_agent.core.interactive import set_current_session, set_event_sink
    from namma_agent.tools import doom as doom_tools
    name = msg.get("name")
    args = msg.get("args") if isinstance(msg.get("args"), dict) else {}
    mode = str(msg.get("mode") or "background")
    sid = str(msg.get("session_id") or "hands")
    if mode not in ("guide", "background", "drive"):
        return {"ok": False, "error": f"unknown mode {mode!r}"}
    # The brain's Settings → Doom (Private mode, the app lists, the limits) rule here, not this PC's.
    doom.use_brain_settings(msg.get("settings") if isinstance(msg.get("settings"), dict) else {})
    # This PC's own Doom run for the brain's chat (its mode, its stop, its window).
    run = doom.run_for(sid)
    if run is None or run.mode != mode:
        run = doom.begin(sid, mode)
    set_current_session(sid)
    set_event_sink(lambda kind, payload: event({"kind": "emit", "event": kind, "payload": payload}))
    doom.set_audit_sink(lambda _sid, record, summary, ok: event(
        {"kind": "audit", "record": record, "summary": summary, "ok": ok}))
    if name == "look":
        res = doom_tools._look_tool(args)
    elif name == "do":
        steps = args.get("steps")
        if not isinstance(steps, list) or not steps or len(steps) > doom_tools.MAX_STEPS:
            return {"ok": False, "error": f"steps: a list of 1–{doom_tools.MAX_STEPS} steps"}
        before = run.steps
        res = doom_tools.do_here(steps, mode)
        out = {"ok": res.ok, "content": res.content, "error": res.error or "", "done": run.steps - before}
        if res.ok or res.data:
            out.update(_look_payload(res))
        return out
    else:
        return {"ok": False, "error": f"The desktop doesn't offer '{name}'."}
    out = {"ok": res.ok, "content": res.content, "error": res.error or ""}
    if res.ok:
        out.update(_look_payload(res))
    return out
