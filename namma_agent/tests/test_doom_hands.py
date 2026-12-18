"""Phase 26.11: a hosted brain with the desktop app's hands. The handshake and protocol versions,
a tool call round trip (the brain's gate judging the hands' marks), events back to the panel, the
stop that needs no brain, a link drop mid-run, a blocked key refused on the hands, and pictures
only on request. No network beyond loopback test servers, no real input."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import threading
import time

import pytest

from namma_agent.core import desktop_screen as ds
from namma_agent.core import doom, hands_bridge, hands_link, screen_feed
from namma_agent.core.tools import ToolRegistry, ToolResult


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    # These tests set the turn's trust, session and event sink, and hook Doom's stop and audit:
    # all of it is put back so no later test inherits it.
    from namma_agent.core import interactive, trust
    trust_token = trust.set_message_trust(trust.get_message_trust())
    session, sink = interactive.get_current_session(), interactive.get_event_sink()
    monkeypatch.setattr(doom, "_audit_sink", [doom._audit_sink[0]])
    monkeypatch.setattr(ds, "_stop_hooks", list(ds._stop_hooks))
    monkeypatch.setattr(ds, "_pause_hooks", list(ds._pause_hooks))
    monkeypatch.setattr(ds, "_busy", ds._busy)
    monkeypatch.setattr(hands_bridge, "_active", None)
    doom._cfg_cache["at"] = 0.0
    doom._runs.clear()
    monkeypatch.setattr(screen_feed, "_marks", {})
    monkeypatch.setattr(doom, "has_consent", lambda key: True)
    from namma_agent.core import doom_safety
    monkeypatch.setattr(doom_safety, "secure_prompt", lambda: "")
    monkeypatch.setattr(doom_safety, "front_refused", lambda: "")
    monkeypatch.setattr(doom_safety, "focused_password", lambda: False)
    yield
    trust.reset_message_trust(trust_token)
    interactive.set_current_session(session)
    interactive.set_event_sink(sink)
    doom.use_brain_settings(None)
    screen_feed.clear()
    ds.clear_stop()
    doom._cfg_cache["at"] = 0.0


def _jpeg(color=(10, 120, 200)) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (80, 60), color).save(buf, "JPEG")
    return buf.getvalue()


def _owner():
    from namma_agent.core.trust import set_message_trust
    set_message_trust("owner")


# ── the handshake ────────────────────────────────────────────────────────────

def test_the_handshake_and_protocol_versions():
    b = hands_bridge.HandsBridge()
    conn = object()
    ready = b.attach(conn, lambda m: None, {"protocol": hands_bridge.PROTOCOL, "label": "Santhosh's PC"})
    assert ready["type"] == "desktop_ready" and ready["tools"] == ["look", "do"]
    assert b.connected and b.label == "Santhosh's PC" and hands_bridge.linked()
    newer = b.attach(object(), lambda m: None, {"protocol": hands_bridge.PROTOCOL + 1})
    assert newer == {"type": "desktop_refused", "protocol": hands_bridge.PROTOCOL, "error": hands_bridge.UPDATE_SERVER}
    older = b.attach(object(), lambda m: None, {"protocol": 0})
    assert older["type"] == "desktop_refused" and "Update the desktop app" in older["error"]
    assert b.connected                                     # a refused hello never replaced the linked one
    assert not b.detach(object()) and b.detach(conn) and not b.connected


class _FakeBrain:
    """A loopback websockets server: answers desktop_hello (or not, like an older server) and
    records what the hands send."""

    def __init__(self, answer=True):
        self.answer = answer
        self.got: list = []
        self.ws = None
        self.loop = None
        self.port = 0
        self.ready = threading.Event()

    def start(self):
        threading.Thread(target=lambda: asyncio.run(self._main()), daemon=True).start()
        assert self.ready.wait(5)
        return self

    async def _main(self):
        import websockets
        self.loop = asyncio.get_running_loop()
        self.stop = asyncio.Event()

        async def handler(ws):
            self.ws = ws
            async for raw in ws:
                msg = json.loads(raw)
                self.got.append(msg)
                if msg["type"] == "desktop_hello" and self.answer:
                    await ws.send(json.dumps({"type": "desktop_ready", "protocol": hands_bridge.PROTOCOL}))
                elif msg["type"] == "ping":
                    await ws.send(json.dumps({"type": "pong"}))
        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            self.port = server.sockets[0].getsockname()[1]
            self.ready.set()
            await self.stop.wait()

    def send(self, msg):
        asyncio.run_coroutine_threadsafe(self.ws.send(json.dumps(msg)), self.loop).result(5)

    def drop(self):
        asyncio.run_coroutine_threadsafe(self.ws.close(), self.loop).result(5)

    def close(self):
        self.loop.call_soon_threadsafe(self.stop.set)


def _wait(pred, s=5.0):
    end = time.time() + s
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_an_older_server_says_update_your_server(monkeypatch):
    monkeypatch.setattr(hands_link, "READY_WAIT_S", 0.3)
    brain = _FakeBrain(answer=False).start()
    told = []
    link = hands_link.HandsLink(f"http://127.0.0.1:{brain.port}", "device-key", "PC",
                                tell=lambda k, t: told.append((k, t)))
    link.start()
    try:
        assert _wait(lambda: link.state == "update_server")
        assert told[0] == ("update_server", hands_bridge.UPDATE_SERVER)
        assert brain.got[0]["type"] == "desktop_hello" and brain.got[0]["protocol"] == hands_bridge.PROTOCOL
    finally:
        link.close()
        brain.close()


def test_pictures_go_up_only_when_the_brain_asks(monkeypatch):
    """Frames sit in RAM on the PC; the link sends a hello and a ping, then nothing until a call."""
    brain = _FakeBrain().start()
    screen_feed.put({"display_id": "1", "seq": 1, "scale": 1.0, "width": 80, "height": 60}, _jpeg())
    calls = []

    def runner(msg, event):
        calls.append(msg)
        return {"ok": True, "content": "The screen now.", "image": base64.b64encode(_jpeg()).decode(), "marks": []}
    link = hands_link.HandsLink(f"http://127.0.0.1:{brain.port}", "k", "PC", runner=runner)
    link.start()
    try:
        assert _wait(lambda: link.state == "linked" and link.rtt_ms is not None)
        time.sleep(0.3)
        assert [m["type"] for m in brain.got] == ["desktop_hello", "ping"]       # nothing streamed
        brain.send({"type": "desktop_tool_call", "id": "hc1", "name": "look", "args": {}, "mode": "background"})
        assert _wait(lambda: any(m["type"] == "desktop_tool_result" for m in brain.got))
        res = next(m for m in brain.got if m["type"] == "desktop_tool_result")
        assert res["id"] == "hc1" and res["image"] and calls[0]["name"] == "look"
        assert [m["type"] for m in brain.got].count("desktop_tool_result") == 1
    finally:
        link.close()
        brain.close()


def test_a_link_drop_mid_run_stops_input_and_keeps_nothing(monkeypatch):
    brain = _FakeBrain().start()
    told, stops = [], []
    monkeypatch.setattr(ds, "stop", lambda reason="esc", hooks=True: stops.append((reason, hooks)))
    started, release = threading.Event(), threading.Event()

    def runner(msg, event):          # a batch that is still running when the link goes
        started.set()
        release.wait(5)
        return {"ok": True, "content": "late"}
    link = hands_link.HandsLink(f"http://127.0.0.1:{brain.port}", "k", "PC", runner=runner,
                                tell=lambda k, t: told.append(k))
    link.start()
    try:
        assert _wait(lambda: link.state == "linked")
        doom.begin("chat-1", "drive")
        screen_feed.put({"display_id": "1", "seq": 1, "scale": 1.0, "width": 80, "height": 60}, _jpeg())
        brain.send({"type": "desktop_tool_call", "id": "hc9", "name": "do", "args": {"steps": [{"do": "wait"}]},
                    "mode": "drive"})
        assert started.wait(5)
        brain.drop()
        assert _wait(lambda: stops)
        assert stops[0] == ("link_lost", False) and "link_lost" in told
        assert screen_feed.count() == 0 and doom.run_for("chat-1") is None
    finally:
        release.set()
        link.close()
        brain.close()


def test_the_brain_fails_a_waiting_call_at_once_when_the_link_drops():
    _owner()
    b = hands_bridge.HandsBridge()
    conn = object()
    b.attach(conn, lambda m: None, {"protocol": 1})
    out = {}

    def call():
        try:
            b.call("do", {"steps": [{"do": "wait"}]}, mode="drive")
        except hands_bridge.HandsError as exc:
            out["error"] = str(exc)
    t = threading.Thread(target=call)
    t.start()
    time.sleep(0.2)
    t0 = time.monotonic()
    b.detach(conn)
    t.join(3)
    assert out["error"] == hands_bridge.LINK_LOST and time.monotonic() - t0 < 1.0


# ── a round trip through the brain's tools ───────────────────────────────────

def _linked_brain(handler):
    """A bridge whose 'hands' answer through ``handler(msg) -> reply`` on another thread."""
    b = hands_bridge.HandsBridge()
    sent = []

    def push(msg):
        sent.append(msg)
        if msg["type"] == "desktop_tool_call":
            def answer():
                for ev in handler.events(msg):
                    b.event({"type": "desktop_event", "id": msg["id"], **ev})
                b.resolve({"type": "desktop_tool_result", "id": msg["id"], **handler(msg)})
            threading.Thread(target=answer, daemon=True).start()
    b.attach(object(), push, {"protocol": 1, "label": "PC"})
    return b, sent


class _Hands:
    def __init__(self, reply, events=()):
        self.reply, self._events, self.calls = reply, list(events), []

    def __call__(self, msg):
        self.calls.append(msg)
        return self.reply

    def events(self, msg):
        return self._events


def test_a_look_and_a_batch_round_trip_with_the_gate_on_the_brain(monkeypatch):
    from namma_agent.core.interactive import set_current_session, set_event_sink
    from namma_agent.tools import doom as dt
    _owner()
    pic = base64.b64encode(_jpeg()).decode()
    hands = _Hands({"ok": True, "content": 'The screen now. #1 edit "Message", #2 button "Send"', "image": pic,
                    "handle": 77, "front_app": "whatsapp",
                    "marks": [{"n": 1, "role": "Edit", "name": "Message", "app": "whatsapp", "handle": 77},
                              {"n": 2, "role": "Button", "name": "Send", "app": "whatsapp", "handle": 77}]},
                   events=[{"kind": "emit", "event": "doom_notice", "payload": {"text": "Looking…"}}])
    b, sent = _linked_brain(hands)
    reg = ToolRegistry()
    dt.register(reg)
    assert reg.get("doom_look").requires() == ""          # a Linux brain: the hands make it available
    events = []
    set_event_sink(lambda kind, payload: events.append((kind, payload)))
    set_current_session("chat-7")
    doom.begin("chat-7", "drive")
    res = reg.get("doom_look").handler({})
    assert res.ok and "Send" in res.content and res.data["handle"] == 77
    assert screen_feed.image_for(res.data["look"])["data"] == pic            # in RAM on the brain
    assert hands.calls[0]["mode"] == "drive" and hands.calls[0]["session_id"] == "chat-7"
    assert events == [("doom_notice", {"text": "Looking…", "session_id": "chat-7"})]
    # The brain's gate judges the hands' marks: Send in WhatsApp asks; typing there is "Allow for this chat".
    do = reg.get("doom_do")
    assert do.destructive_if({"steps": [{"do": "click", "mark": 2}]}) is True
    assert do.destructive_if({"steps": [{"do": "type", "mark": 1, "text": "hi"}]}) is False
    assert do.session_scope({"steps": [{"do": "type", "mark": 1, "text": "hi"}]}) == "whatsapp"
    assert dt.risky({"do": "press", "key": "enter"})                          # Enter in a messaging app
    hands.reply = {"ok": True, "content": "Did:\n1. type #1: typed 2 characters", "done": 1, "marks": [],
                   "handle": 77}
    out = do.handler({"steps": [{"do": "type", "mark": 1, "text": "hi"}]})
    assert out.ok and "typed 2" in out.content and doom.run_for("chat-7").steps == 1
    assert sent[-1]["name"] == "do" and sent[-1]["args"]["steps"][0]["text"] == "hi"
    assert b.last_rtt_ms is not None


def test_the_brain_checks_the_budget_before_the_hands_act(monkeypatch):
    from namma_agent.core.interactive import set_current_session
    from namma_agent.tools import doom as dt
    _owner()
    hands = _Hands({"ok": True, "content": "Did it", "done": 1})
    _linked_brain(hands)
    set_current_session("chat-8")
    run = doom.begin("chat-8", "drive")
    run.stopped = "This run used its whole actions (Settings → Doom)."
    out = dt._do_tool({"steps": [{"do": "wait"}]})
    assert not out.ok and "whole actions" in out.error and hands.calls == []


def test_only_the_owner_reaches_the_hands():
    from namma_agent.core.trust import set_message_trust
    b = hands_bridge.HandsBridge()
    b.attach(object(), lambda m: pytest.fail("sent to the hands"), {"protocol": 1})
    set_message_trust("trusted")
    with pytest.raises(hands_bridge.HandsError, match="owner"):
        b.call("look", {}, mode="background")


# ── on the hands ─────────────────────────────────────────────────────────────

def test_the_hands_stop_on_esc_twice_without_the_brain(monkeypatch):
    from namma_agent.server import hands_app
    reports = []

    class Link:
        def report(self, ev):
            reports.append(ev)

        def busy(self):
            return True
    hands_app.wire_link(Link())
    released = []
    if ds.IS_WIN:
        from namma_agent.core import win_input
        monkeypatch.setattr(win_input, "release_all", lambda: released.append(True))
    ds.stop("esc twice")
    assert ds._state["stopped_at"] > 0 and reports == [{"kind": "stopped", "reason": "esc twice"}]
    assert released or not ds.IS_WIN                       # keys let go here, before the brain hears


def test_the_brains_controls_on_the_hands(monkeypatch):
    seen = []
    monkeypatch.setattr(ds, "stop", lambda reason="esc", hooks=True: seen.append(("stop", reason, hooks)))
    monkeypatch.setattr(ds, "resume", lambda source="resume": seen.append(("resume", source)))
    monkeypatch.setattr(doom, "answer_countdown", lambda cid, ans: seen.append(("cd", cid, ans)))
    hands_link.control({"op": "stop", "reason": "stop"})
    hands_link.control({"op": "resume"})
    hands_link.control({"op": "countdown", "id": "cd3", "answer": "cancel"})
    doom.begin("c1", "drive")
    hands_link.control({"op": "end", "session_id": "c1"})
    assert seen == [("stop", "stop", False), ("resume", "resume"), ("cd", "cd3", "cancel")]
    assert doom.run_for("c1") is None


@pytest.mark.skipif(not ds.IS_WIN, reason="the hands are Windows code")
def test_a_blocked_key_is_refused_on_the_hands_with_nothing_sent(monkeypatch):
    from namma_agent.core import doom_layer
    from namma_agent.core import win_input as wi
    pressed = []
    monkeypatch.setattr(wi, "_dpi_aware", lambda: None)
    monkeypatch.setattr(wi, "check_uipi", lambda h: None)
    monkeypatch.setattr(wi, "desktop_in_front", lambda: False)
    for name in ("move", "click", "scroll", "drag", "press", "hold", "release"):
        monkeypatch.setattr(wi, name, lambda *a, _n=name, **k: pressed.append(_n))
    monkeypatch.setattr(ds, "_check_spot", lambda h, x, y: None)
    monkeypatch.setattr(ds, "focus", lambda h, allow_click=False: "already")
    monkeypatch.setattr(ds, "user_window", lambda: 5)
    monkeypatch.setattr(ds, "cursor", lambda: (10, 10))
    monkeypatch.setattr(ds, "check_in_charge", lambda: None)
    monkeypatch.setattr(ds, "check_in_charge_quiet", lambda acting=False: None)
    monkeypatch.setattr(doom_layer, "before_action", lambda *a, **k: False)
    from namma_agent.tools import desktop_control as tdc
    monkeypatch.setattr(tdc, "_seen", lambda h: ("Untitled - Notepad", "notepad"))
    monkeypatch.setattr(tdc, "_look", lambda args: ToolResult(ok=True, content="look", data={}))
    out = hands_link.run_call({"name": "do", "args": {"steps": [{"do": "press", "key": "win+l"}]}, "mode": "drive",
                               "session_id": "c2"}, lambda ev: None)
    assert not out["ok"] and "locks" in out["error"] and "press" not in pressed


def test_the_hands_server_is_loopback_only_and_needs_its_key(monkeypatch):
    from fastapi.testclient import TestClient

    from namma_agent.server import hands_app
    assert hands_app.main(["--host", "0.0.0.0", "--port", "9"]) == 2
    c = TestClient(hands_app.create_hands_app("shell-key"))
    assert c.get("/api/health").json()["hands"] is True
    assert "assistant_name" in c.get("/api/config").json()
    assert c.get("/api/hands/status").status_code == 401
    assert c.get("/api/hands/status", headers={"X-Namma-Token": "shell-key"}).json()["state"] == "off"
    meta = json.dumps({"display_id": "1", "seq": 1, "scale": 1.0, "width": 80, "height": 60})
    assert c.post("/api/desktop/frame", content=_jpeg(), headers={"X-Frame-Meta": meta}).status_code == 401
    r = c.post("/api/desktop/frame", content=_jpeg(), headers={"X-Frame-Meta": meta, "X-Namma-Token": "shell-key"})
    assert r.json()["ok"] and screen_feed.count() == 1
    with c.websocket_connect("/ws?token=shell-key") as ws:
        assert ws.receive_json()["type"] == "hello"
        from namma_agent.core import desktop
        monkeypatch.setenv("NAMMA_DESKTOP", "1")
        desktop.publish("desktop_layer", {"op": "border", "on": True})
        msg = ws.receive_json()
        assert msg["type"] == "desktop_layer" and msg["op"] == "border" and msg["seq"] == 1
    from namma_agent.core import desktop
    assert not desktop.has_sink()                     # the shell left: looks don't wait for its frames
    assert c.delete("/api/desktop/frames", headers={"X-Namma-Token": "shell-key"}).json()["ok"]
    assert screen_feed.count() == 0


def test_only_a_linked_desktop_offers_hands_over_the_real_socket(tmp_path, monkeypatch):
    from namma_agent.core.devices import DeviceStore
    from namma_agent.tests.test_gateway import REMOTE, _client
    store = DeviceStore(tmp_path / "devices.sqlite3")
    client, svc = _client(store, monkeypatch)
    with client.websocket_connect("/ws") as ws:                       # this server's own page: refused
        assert ws.receive_json()["type"] == "hello"
        ws.send_json({"type": "desktop_hello", "protocol": 1})
        assert ws.receive_json()["type"] == "desktop_refused"
    res, _ = store.redeem(store.create_code()["code"], "PC", "desktop")
    with client.websocket_connect(f"/ws?token={res['token']}", headers=REMOTE) as ws:
        assert ws.receive_json()["type"] == "hello"
        ws.send_json({"type": "desktop_hello", "protocol": 1, "label": "PC"})
        assert ws.receive_json()["type"] == "desktop_ready"
        assert hands_bridge.linked()
        assert client.get("/api/doom/destination").json()["via_server"] is True
    assert not hands_bridge.linked()


def test_the_hands_follow_the_brains_settings_not_the_pcs(monkeypatch):
    """Blocked apps, Private mode and the limits are set on the hosted server: the hands obey them."""
    from namma_agent.tools import doom as dt
    opened = []
    monkeypatch.setattr(dt, "_look_tool", lambda args: ToolResult(ok=True, content="look", data={}))
    from namma_agent.core import desktop_control as dc
    monkeypatch.setattr(dc, "open_app", lambda name: opened.append(name) or {"ok": True}, raising=False)
    msg = {"name": "do", "args": {"steps": [{"do": "open", "app": "notepad"}]}, "mode": "background",
           "session_id": "c3", "settings": {"blocked_apps": "Notepad.exe, excel", "private": True,
                                             "max_steps": 5, "consent": {"x": 1}}}
    out = hands_link.run_call(msg, lambda ev: None)
    assert not out["ok"] and "blocked notepad" in out["error"] and not opened
    s = doom.settings()
    assert s["blocked_apps"] == ["notepad", "excel"] and s["private"] is True and s["max_steps"] == 5
    assert s["max_cost_inr"] == 0.0 and "x" not in (s.get("consent") or {})     # ₹ is the brain's; no consent
    doom.use_brain_settings(None)
    assert doom.settings()["blocked_apps"] == []


def test_a_wait_step_ends_at_once_on_a_stop():
    t = threading.Timer(0.2, lambda: ds.stop("link_lost", hooks=False))
    t.start()
    t0 = time.monotonic()
    with pytest.raises(ds.Stopped):
        ds.sleep_unless_stopped(4.0)
    assert time.monotonic() - t0 < 1.5
    ds.clear_stop()
    ds.sleep_unless_stopped(0.01)                     # cleared: a short wait just waits
