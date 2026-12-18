"""Phase 26.11: ``python -m namma_agent hands`` — the desktop app's hands for a hosted brain.

No agent, no memory, no provider: a loopback-only server the desktop app's shell talks to exactly
as it does to its local backend for Doom (screen frames in, the on-screen layer's events out over
``/ws``, the ``/doom-layer`` page), plus the link to the hosted brain (core/hands_link.py).

Started by the shell with ``NAMMA_AUTH_TOKEN`` (its per-launch key for this server),
``NAMMA_HANDS_BRAIN_URL`` and ``NAMMA_HANDS_BRAIN_TOKEN`` (the hosted agent and this desktop's
device key, by the route the app already uses). Windows only: the hands are Windows code (D-32).
"""
from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

logger = logging.getLogger("namma_agent")

_WEBUI_DIST = Path(__file__).resolve().parent.parent / "webui" / "dist"
_OPEN = {"/api/health", "/api/config"}


def _loopback(host: str) -> bool:
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def create_hands_app(token: str, link=None):
    """The loopback app. ``link`` is the :class:`~namma_agent.core.hands_link.HandsLink` (or None)."""
    from namma_agent.config import assistant_name
    from namma_agent.core import desktop, screen_feed
    from namma_agent.core.events import Broadcaster

    app = FastAPI(title="Namma Agent hands", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.link = link
    bus = Broadcaster()
    seq = [0]
    boot = f"hands-{int(time.time())}"

    def sink(event: str, payload: dict) -> None:
        seq[0] += 1
        bus.publish("event", {"type": event, **payload, "seq": seq[0]})

    listeners = [0]          # the shell's bus: frames are asked of it only while it listens

    def ok_token(supplied: str) -> bool:
        return bool(token) and bool(supplied) and hmac.compare_digest(supplied, token)

    @app.middleware("http")
    async def auth(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and path not in _OPEN:
            supplied = request.headers.get("x-namma-token") or request.query_params.get("token") or ""
            if not ok_token(supplied):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            request.state.principal = {"kind": "local"}
        return await call_next(request)

    @app.get("/api/health")
    def health():
        return {"ok": True, "hands": True}

    @app.get("/api/config")
    def config():
        # What the layer page needs (its "{name} is using your computer" border).
        return {"assistant_name": assistant_name(), "hands": True}

    @app.get("/api/hands/status")
    def status():
        lk = app.state.link
        return {"linked": bool(lk and lk.state == "linked"), **(lk.status() if lk else {"state": "off"})}

    @app.post("/api/desktop/frame")
    async def frame(request: Request):
        """One screen frame from the shell: RAM only, like the local backend (26.4)."""
        if int(request.headers.get("content-length") or 0) > screen_feed.MAX_JPEG:
            return JSONResponse({"error": "frame too large"}, status_code=413)
        try:
            meta = json.loads(request.headers.get("x-frame-meta") or "")
        except ValueError:
            return JSONResponse({"error": "X-Frame-Meta must be JSON"}, status_code=400)
        try:
            f = screen_feed.put(meta, await request.body())
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        from namma_agent.core import uia_native, user_watch
        uia_native.prewarm()
        user_watch.prewarm()
        return {"ok": True, "ref": f.ref}

    @app.delete("/api/desktop/frames")
    def frames_clear():
        screen_feed.clear()
        return {"ok": True}

    @app.get("/api/doom/front")
    def doom_front():
        """26.13: before the shortcut opens Doom: is an exclusive full-screen game in front?"""
        from namma_agent.core import doom_safety
        return {"exclusive_fullscreen": doom_safety.exclusive_fullscreen()}

    @app.post("/api/doom/check")
    async def doom_check_run(request: Request):
        """26.12: "Check my setup"'s PC parts, run here on the PC (the model part is the server's)."""
        import asyncio

        from namma_agent.core import doom_check
        try:
            body = await request.json()
        except ValueError:
            body = {}
        parts = [p for p in ((body or {}).get("parts") or doom_check.LOCAL_PARTS) if p in doom_check.LOCAL_PARTS]
        results = await asyncio.to_thread(doom_check.run, parts)
        return {"ok": all(r["status"] != "fail" for r in results), "results": results}

    @app.post("/api/shutdown")
    def shutdown():
        lk = app.state.link
        if lk is not None:
            lk.close()
        asyncio.get_event_loop().call_later(0.2, lambda: os._exit(0))
        return {"ok": True}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        if not ok_token(websocket.query_params.get("token") or websocket.headers.get("x-namma-token") or ""):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        loop = asyncio.get_running_loop()
        out: asyncio.Queue = asyncio.Queue()
        unsubscribe = bus.subscribe(lambda _k, item: loop.call_soon_threadsafe(out.put_nowait, item))
        listeners[0] += 1
        desktop.set_sink(sink)
        await websocket.send_json({"type": "hello", "seq": seq[0], "boot": boot})

        async def pump():
            while True:
                await websocket.send_json(await out.get())

        sender = asyncio.create_task(pump())
        try:
            while True:
                msg = await websocket.receive_json()
                if isinstance(msg, dict) and msg.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
        except (WebSocketDisconnect, RuntimeError, ValueError):
            pass
        finally:
            unsubscribe()
            sender.cancel()
            listeners[0] -= 1
            if listeners[0] <= 0:
                listeners[0] = 0
                desktop.set_sink(None)    # no shell: a look grabs the screen itself, no waiting

    if _WEBUI_DIST.exists():
        assets = _WEBUI_DIST / "assets"
        if assets.exists():
            app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

        @app.get("/doom-layer")
        def layer_page():
            return FileResponse(_WEBUI_DIST / "index.html", headers={"Cache-Control": "no-cache, no-store"})

    return app


def wire_link(link) -> None:
    """Esc twice, the screen locking and the user's mouse reach the brain; a call running here
    counts as "busy" (the user's input pauses only a running agent)."""
    from namma_agent.core import desktop_screen as ds

    def stopped() -> None:
        link.report({"kind": "stopped", "reason": ds._state.get("stop_reason", "esc twice")})

    def paused(is_paused: bool, reason: str) -> None:
        link.report({"kind": "pause", "paused": is_paused, "reason": reason})

    ds.on_stop(stopped)
    ds.on_pause(paused)
    ds.set_busy(link.busy)


def main(argv: Optional[list] = None) -> int:
    """Run the hands: ``hands [--host 127.0.0.1] [--port N]``. Loopback only; Windows only."""
    argv = list(sys.argv[1:] if argv is None else argv)
    host = os.environ.get("NAMMA_HOST", "127.0.0.1")
    port = int(os.environ.get("NAMMA_PORT", "0") or 0)
    if "--host" in argv:
        host = argv[argv.index("--host") + 1]
    if "--port" in argv:
        port = int(argv[argv.index("--port") + 1])
    if not _loopback(host):
        print("The hands only listen on this computer (127.0.0.1).", file=sys.stderr)
        return 2
    if os.name != "nt":
        print("Doom's hands run on Windows only.", file=sys.stderr)
        return 2
    token = os.environ.get("NAMMA_AUTH_TOKEN", "")
    brain = os.environ.get("NAMMA_HANDS_BRAIN_URL", "")
    brain_token = os.environ.get("NAMMA_HANDS_BRAIN_TOKEN", "")
    if not token or not brain or not brain_token or not port:
        print("hands: NAMMA_AUTH_TOKEN, NAMMA_HANDS_BRAIN_URL, NAMMA_HANDS_BRAIN_TOKEN and a port are required.",
              file=sys.stderr)
        return 2
    os.environ.setdefault("NAMMA_DESKTOP", "1")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    from namma_agent.core import desktop
    from namma_agent.core.hands_link import HandsLink

    def tell(kind: str, text: str) -> None:
        desktop.publish("desktop_hands", {"state": kind, "text": text})

    link = HandsLink(brain, brain_token, os.environ.get("NAMMA_HANDS_LABEL", ""), tell=tell)
    app = create_hands_app(token, link)
    wire_link(link)
    link.start()
    desktop.start_parent_watchdog(lambda: os._exit(0))
    import uvicorn
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0
