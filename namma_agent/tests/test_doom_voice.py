"""Phase 26.8: Doom's voice — an ask started early from partial speech acts only once confirmed,
the voice settings, and the live path (screen frames, Doom's tools for the live model, barge-in,
the `doom` hand-off flag). The realtime services are stand-ins: no network, no screen."""
from __future__ import annotations

import asyncio
import threading
import time
import types

import pytest

from namma_agent.core import doom, doom_instant, realtime
from namma_agent.core.memory import Database
from namma_agent.core.tools import ToolResult
from namma_agent.tools import doom as doom_tools


@pytest.fixture(autouse=True)
def _fresh():
    doom._cfg_cache["at"] = 0.0
    doom._runs.clear()
    doom._gates.clear()
    yield
    doom._cfg_cache["at"] = 0.0


# ── settings ─────────────────────────────────────────────────────────────────

def test_voice_settings_default_and_save():
    s = doom.settings()
    assert s["listen"] is True and s["speak"] is False           # spoken replies off by default
    out = doom.save_settings({"listen": "false", "speak": True})
    assert out["listen"] is False and out["speak"] is True


# ── an ask started early ─────────────────────────────────────────────────────

def test_an_early_ask_acts_only_once_confirmed(monkeypatch):
    doom.hold_until_confirmed("s1")
    run = doom.begin("s1", "background")
    assert run.gate is not None
    from namma_agent.core import interactive
    monkeypatch.setattr(interactive, "get_current_session", lambda: "s1")
    acted = []
    monkeypatch.setattr(doom_tools, "run_batch", lambda steps, mode, look_after=True: acted.append(steps) or
                        {"ok": True, "lines": ["1. click"], "error": "", "held": None, "done": 1, "look": None})
    out = {}
    t = threading.Thread(target=lambda: out.update(res=doom_tools._do_tool({"steps": [{"do": "click", "mark": 1}]})))
    t.start()
    time.sleep(0.2)
    assert not acted and t.is_alive()                            # waiting for the final words
    assert doom.confirm("s1") is True
    t.join(2)
    assert out["res"].ok and acted
    assert doom.confirm("s1") is False                           # settled once


def test_an_early_ask_whose_words_changed_never_acts(monkeypatch):
    doom.hold_until_confirmed("s2")
    run = doom.begin("s2")
    from namma_agent.core import interactive
    monkeypatch.setattr(interactive, "get_current_session", lambda: "s2")
    monkeypatch.setattr(doom_tools, "run_batch", lambda *a, **k: pytest.fail("acted"))
    threading.Timer(0.1, lambda: doom.cancel("s2")).start()
    res = doom_tools._do_tool({"steps": [{"do": "click", "mark": 1}]})
    assert not res.ok and "dropped" in res.error
    assert run.gate.state == "cancelled"


def test_an_early_ask_times_out_and_stops_with_the_turn(monkeypatch):
    gate = doom.Provisional()
    assert gate.wait(timeout=0.1) is False and gate.state == "cancelled"
    gate2 = doom.Provisional()
    assert gate2.wait(timeout=5, should_cancel=lambda: True) is False


def test_an_ordinary_run_never_waits():
    run = doom.begin("s3")
    assert run.gate is None and doom.wait_to_act(run) == ""


def test_an_early_instant_command_waits_for_the_final_words(monkeypatch):
    db = Database(":memory:")
    sid = doom.new_session(db, "background")
    ran = []
    monkeypatch.setattr(doom_instant, "_one", lambda a: ran.append(a))
    doom.hold_until_confirmed(sid)
    threading.Timer(0.1, lambda: doom.cancel(sid)).start()
    res = doom.before_turn(db, "scroll down", sid, object())
    assert "Dropped" in res.content and not ran
    sid2 = doom.new_session(db, "background")
    doom.hold_until_confirmed(sid2)
    threading.Timer(0.1, lambda: doom.confirm(sid2)).start()
    assert doom.before_turn(db, "scroll down", sid2, object()).content == "Scrolled down." and ran


def test_the_socket_confirms_and_stops_early_asks(monkeypatch):
    from fastapi.testclient import TestClient

    from namma_agent.core.tools import ToolRegistry
    from namma_agent.server.api import create_app
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_doom import _Prov
    monkeypatch.setattr(doom_instant, "_one", lambda a: None)
    svc = NammaAgentService(config={"persona": "core", "conversation": {}}, provider=_Prov(),
                            registry=ToolRegistry(), db=Database(":memory:"))
    svc.auto_title = lambda _sid: None
    client = TestClient(create_app(svc))
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "user_input", "text": "scroll down", "session_id": None, "client_ref": "e1",
                      "origin": "doom", "doom_mode": "background", "doom_provisional": True})
        sid = None
        while sid is None:
            m = ws.receive_json()
            if m.get("type") == "session_started":
                sid = m["session_id"]
        assert doom._gates[sid].state == ""                        # held
        ws.send_json({"type": "doom_confirm", "session_id": sid})
        while (m := ws.receive_json()).get("type") != "turn_result":
            pass
        assert m["content"] == "Scrolled down." and doom._gates[sid].state == "confirmed"

        ws.send_json({"type": "user_input", "text": "page down", "session_id": None, "client_ref": "e2",
                      "origin": "doom", "doom_provisional": True})
        while (m := ws.receive_json()).get("type") != "session_started":
            pass
        ws.send_json({"type": "stop", "session_id": m["session_id"]})
        while (m2 := ws.receive_json()).get("type") != "turn_result":
            pass
        assert doom._gates[m["session_id"]].state == "cancelled" and "Dropped" in m2["content"]


# ── the live path ────────────────────────────────────────────────────────────

def test_the_hand_off_tool_has_a_doom_flag_and_doom_tools_run_on_the_server():
    assert "doom" in realtime.HANDOFF_TOOL["parameters"]["properties"]
    ns = types.SimpleNamespace
    msg = ns(server_content=None, tool_call=ns(function_calls=[
        ns(id="a", name="ask_agent", args={"request": "turn on dark mode", "doom": True}),
        ns(id="b", name="doom_do", args={"steps": [{"do": "click", "mark": 2}]})]))
    evs = realtime.gemini_events(msg)
    assert evs[0] == {"type": "handoff", "call_id": "a", "name": "ask_agent", "request": "turn on dark mode", "doom": True}
    assert evs[1] == {"type": "tool", "call_id": "b", "name": "doom_do", "args": {"steps": [{"do": "click", "mark": 2}]}}
    o = realtime.openai_events(ns(type="response.function_call_arguments.done", call_id="c", name="doom_look",
                                  arguments='{"zoom": [0, 0, 10, 10]}'))
    assert o == [{"type": "tool", "call_id": "c", "name": "doom_look", "args": {"zoom": [0, 0, 10, 10]}}]


class _Live(realtime.Adapter):
    def __init__(self, events, hold=0.4):
        self._events, self.hold = events, hold
        self.frames, self.results, self.closed = [], [], False

    async def connect(self):
        pass

    async def send_audio(self, pcm):
        pass

    async def send_frame(self, jpeg):
        self.frames.append(jpeg)

    async def send_tool_result(self, call_id, name, text):
        self.results.append((call_id, name, text))

    async def events(self):
        for e in self._events:
            await asyncio.sleep(0.02)
            yield e
        await asyncio.sleep(self.hold)

    async def close(self):
        self.closed = True


def _run_bridge(adapter, **kw):
    sent = []

    async def recv():
        await asyncio.sleep(10)
        return {"type": "websocket.disconnect"}

    async def sj(d):
        sent.append(d)

    async def sb(b):
        pass

    asyncio.run(realtime.bridge(adapter, recv, sj, sb, **kw))
    return sent


def test_the_bridge_sends_changed_frames_runs_doom_tools_and_pauses_on_barge_in():
    pics = iter([b"jpeg-1", None, b"jpeg-2"])
    ran, paused = [], []

    async def run_tool(name, args):
        ran.append((name, args))
        return True, "Did: 1. click"

    adapter = _Live([{"type": "tool", "call_id": "t1", "name": "doom_do", "args": {"steps": []}},
                     {"type": "interrupted"}])
    sent = _run_bridge(adapter, run_tool=run_tool, next_frame=lambda: next(pics, None),
                       on_interrupt=lambda: paused.append(True), frame_every=0.05)
    assert adapter.frames == [b"jpeg-1", b"jpeg-2"]              # only new pictures
    assert ran == [("doom_do", {"steps": []})] and adapter.results == [("t1", "doom_do", "Did: 1. click")]
    assert {"type": "doom_step", "name": "doom_do", "ok": True} in sent
    assert paused == [True] and {"type": "interrupted"} in sent
    assert adapter.closed


def test_without_doom_tools_a_tool_call_is_told_to_use_ask_agent():
    adapter = _Live([{"type": "tool", "call_id": "t", "name": "doom_do", "args": {}}], hold=0.1)
    _run_bridge(adapter)
    assert "ask_agent" in adapter.results[0][2] and not adapter.frames


def test_adapters_send_frames_and_declare_doom_tools():
    """Gemini: realtime video input; OpenAI: an input_image item. Both list Doom's tools."""
    calls = []

    class Session:
        async def send_realtime_input(self, **kw):
            calls.append(kw)

    g = realtime.GeminiLive(realtime.RealtimeSpec("google", "m", "k"), "N",
                            extra_tools=[{"name": "doom_do", "description": "d", "parameters": {}}])
    g.session = Session()
    pytest.importorskip("google.genai")
    asyncio.run(g.send_frame(b"\xff\xd8x"))
    blob = calls[0]["video"]
    assert blob.mime_type == "image/jpeg" and blob.data == b"\xff\xd8x"

    items = []

    class Conn:
        class conversation:
            class item:
                @staticmethod
                async def create(item):
                    items.append(item)

    o = realtime.OpenAIRealtime(realtime.RealtimeSpec("openai", "m", "k"), "N", extra_tools=[{"name": "doom_look"}])
    o.conn = Conn()
    asyncio.run(o.send_frame(b"abc"))
    part = items[0]["content"][0]
    assert part["type"] == "input_image" and part["image_url"].startswith("data:image/jpeg;base64,")
    assert realtime.make_adapter(realtime.RealtimeSpec("openai", "m", "k"), "N",
                                 extra_tools=[{"name": "doom_look"}]).extra_tools == [{"name": "doom_look"}]


def test_the_servers_live_tools_refuse_a_risky_step(monkeypatch):
    """/ws/realtime?doom=1's tool runner: Doom's tools only, risky steps refused (nobody to ask)."""
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.tests.test_voice_phase22 import _client
    reg = ToolRegistry()
    doom_tools.register(reg)
    reg.get("doom_do").destructive_if = lambda args: bool(args.get("risky"))
    reg.get("doom_look").handler = lambda args: ToolResult(ok=True, content="The screen now.")
    for t in reg.all():
        t.requires = None
    c, _ = _client(monkeypatch)
    svc = types.SimpleNamespace(db=Database(":memory:"), registry=reg)
    kw = c.app.state.doom_live(svc)
    assert [t["name"] for t in kw["tools"]] == ["doom_look", "doom_do"]
    ok, text = asyncio.run(kw["run_tool"]("doom_do", {"steps": [{"do": "click", "mark": 1}], "risky": True}))
    assert not ok and "ask_agent" in text
    assert asyncio.run(kw["run_tool"]("doom_look", {})) == (True, "The screen now.")
    assert asyncio.run(kw["run_tool"]("run_shell", {}))[0] is False
    assert kw["next_frame"]() is None                            # no frames yet
