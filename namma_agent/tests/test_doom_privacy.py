"""Phase 26.10: Doom's privacy — pictures go to one provider, asked once per provider ("this PC"
needs no ask), stay in RAM and leave with the run, screen text isn't saved for later turns, and
Windows dictation never writes the recording to disk. No network, no real screen."""
from __future__ import annotations

import base64
import types

import pytest

from namma_agent.core import doom, os_voice, screen_feed
from namma_agent.core.memory import Database
from namma_agent.core.providers.base import LLMResponse, Provider, ToolCall
from namma_agent.core.tools import ToolRegistry, ToolResult


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    doom._cfg_cache["at"] = 0.0
    doom._runs.clear()
    from namma_agent.core import doom_safety
    monkeypatch.setattr(doom_safety, "secure_prompt", lambda: "")
    for key in list((doom.settings(fresh=True).get("consent") or {})):
        doom.forget_consent(key)
    yield
    for key in list((doom.settings(fresh=True).get("consent") or {})):
        doom.forget_consent(key)
    screen_feed.clear()
    doom._cfg_cache["at"] = 0.0


class _P(Provider):
    def __init__(self, name="anthropic", base_url=None, responses=None):
        super().__init__(model="vision-1", base_url=base_url)
        self.name = name
        self._responses = list(responses or [])

    def is_available(self):
        return True

    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        return self._responses.pop(0) if self._responses else LLMResponse(content="Done.")


# ── where the pictures go ────────────────────────────────────────────────────

def test_the_destination_names_the_provider_or_this_pc():
    a = doom.screen_dest(_P("anthropic"))
    assert a["key"] == "anthropic" and a["label"].startswith("Anthropic") and a["local"] is False
    nv = doom.screen_dest(_P("openai_compat", "https://integrate.api.nvidia.com/v1"))
    assert nv["key"] == "openai_compat@integrate.api.nvidia.com" and "nvidia" in nv["label"].lower()
    for url in ("http://localhost:11434/v1", "http://127.0.0.1:1234/v1"):     # Ollama, LM Studio
        assert doom.screen_dest(_P("openai_compat", url)) == {"key": "local", "label": "this PC", "local": True}
    other = doom.screen_dest(_P("openai_compat", "https://llm.example.org/v1"))
    assert other["key"] == "openai_compat@llm.example.org" and other["label"] == "llm.example.org"


def test_a_doom_turn_never_falls_back_to_another_provider():
    from namma_agent.core.providers.registry import ProviderChain
    a, b = _P("anthropic"), _P("openai")
    chain = ProviderChain([a, b])
    assert doom.only_one(chain) is a and doom.only_one(a) is a
    assert doom.screen_dest(chain)["key"] == "anthropic"


# ── asked once per provider ──────────────────────────────────────────────────

def _doom_session(db):
    return doom.new_session(db, "background")


def test_the_first_run_per_provider_asks_once(monkeypatch):
    from namma_agent.core import doom_grid
    probed = []
    monkeypatch.setattr(doom_grid, "known", lambda p: None)
    monkeypatch.setattr(doom_grid, "learn", lambda p: probed.append(p.name) or {"grid": "0-1"})
    db = Database(":memory:")
    events = []
    sid = _doom_session(db)
    res = doom.before_turn(db, "turn on dark mode", sid, _P("anthropic"), lambda k, d: events.append((k, d)))
    assert res is not None and "will send pictures of your screen to Anthropic" in res.content
    assert events[0][0] == "doom_consent" and events[0][1]["provider"] == "anthropic"
    assert not probed and doom.run_for(sid) is None          # nothing sent, not even the grid check
    doom.give_consent("anthropic")
    assert doom.before_turn(db, "turn on dark mode", sid, _P("anthropic"), lambda k, d: None) is None
    assert probed == ["anthropic"] and doom.run_for(sid) is not None
    # Another provider asks on its own; a model on this PC never asks.
    assert "OpenAI" in doom.before_turn(db, "x", sid, _P("openai"), None).content
    assert doom.before_turn(db, "x", sid, _P("openai_compat", "http://localhost:11434/v1"), None) is None
    # Forget → asked again.
    doom.forget_consent("anthropic")
    assert doom.before_turn(db, "x", sid, _P("anthropic"), None) is not None
    assert doom.settings(fresh=True).get("consent") in ({}, None)


def test_instant_commands_send_nothing_and_need_no_ok(monkeypatch):
    from namma_agent.core import doom_instant
    monkeypatch.setattr(doom_instant, "_one", lambda a: None)
    db = Database(":memory:")
    res = doom.before_turn(db, "scroll down", _doom_session(db), _P("anthropic"), None)
    assert res.content == "Scrolled down."


def test_the_consent_routes(monkeypatch):
    from namma_agent.tests.test_voice_phase22 import _client
    c, svc = _client(monkeypatch)
    dest = c.get("/api/doom/destination").json()
    assert dest["consent"] is False and dest["key"]
    r = c.post("/api/doom/consent", json={"provider": dest["key"]}).json()
    assert r["ok"] and dest["key"] in r["consent"]
    assert c.get("/api/doom/destination").json()["consent"] is True
    r = c.post("/api/doom/consent", json={"provider": dest["key"], "allow": False}).json()
    assert r["ok"] and dest["key"] not in r["consent"]
    assert c.post("/api/doom/consent", json={}).status_code == 400
    assert c.post("/api/doom/settings", json={"consent": {"evil": "x"}}).json().get("consent") in ({}, None)


def test_the_live_path_asks_before_any_frame(monkeypatch):
    from namma_agent.core import realtime
    from namma_agent.tests.test_voice_phase22 import _client
    c, _ = _client(monkeypatch)
    monkeypatch.setattr(realtime, "resolve", lambda *a, **k: (realtime.RealtimeSpec("google", "m", "k"), ""))
    monkeypatch.setattr(realtime, "make_adapter", lambda *a, **k: pytest.fail("connected without consent"))
    with c.websocket_connect("/ws/realtime?doom=1") as ws:
        msg = ws.receive_json()
    assert msg["type"] == "error" and msg["consent"] == "google" and "pictures of your screen" in msg["message"]


# ── RAM only, dropped when the run ends ──────────────────────────────────────

def _frame():
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 10, 10)).save(buf, "JPEG")
    return buf.getvalue()


def test_a_run_drops_its_pictures_and_leaves_nothing_on_disk(monkeypatch, tmp_path):
    """A whole Doom turn through the service: a look (a picture kept in RAM by reference), the
    answer; afterwards no frame, look or mark is left, no picture is in the database, the screen
    text isn't saved for later turns, and no file was written."""
    from namma_agent.service import NammaAgentService
    from namma_agent.tools import doom as doom_tools
    monkeypatch.chdir(tmp_path)
    jpeg = _frame()
    screen_feed.put({"display_id": "1", "seq": 1, "origin_x": 0, "origin_y": 0, "scale": 1.0,
                     "width": 64, "height": 48}, jpeg)
    seen_images = []

    def look(args):
        ref = screen_feed.keep_picture(jpeg, "look")
        screen_feed._marks[1] = {"n": 1, "handle": 7, "role": "Button", "name": "Save secret plan"}
        return ToolResult(ok=True, content='The screen now. #1 button "Save secret plan"', data={"look": ref, "handle": 7})
    reg = ToolRegistry()
    doom_tools.register(reg)
    reg.get("doom_look").handler = look
    reg.get("doom_look").requires = None

    class Prov(_P):
        def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
            seen_images.extend(i for m in messages for i in (m.get("images") or []))
            return super().generate(messages, tools, stream, on_token, on_thinking)
    prov = Prov("anthropic", responses=[
        LLMResponse(content="", tool_calls=[ToolCall(id="1", name="doom_look", args={})]),
        LLMResponse(content="There's a Save button.")])
    monkeypatch.setattr(doom, "check_start", lambda provider, tell=None: "")
    db = Database(":memory:")
    svc = NammaAgentService(config={"persona": "core", "conversation": {}}, provider=prov, registry=reg, db=db)
    svc.auto_title = lambda _sid: None
    sid = _doom_session(db)
    doom.give_consent("anthropic")
    before = sorted(p.name for p in tmp_path.rglob("*"))
    res = svc.run_turn("what's on my screen?", session_id=sid, approval=lambda *a: True)
    assert res.content == "There's a Save button."
    assert seen_images and seen_images[0]["media_type"] == "image/jpeg"     # the model did see it
    assert screen_feed.count() == 0 and not screen_feed._looks and not screen_feed._marks
    assert doom.run_for(sid) is None
    dump = str(db.conn.execute("SELECT * FROM turns").fetchall())
    assert base64.b64encode(jpeg[:30]).decode()[:20] not in dump and "/9j/" not in dump
    assert sorted(p.name for p in tmp_path.rglob("*")) == before


def test_screen_text_is_never_replayed_in_later_turns():
    from namma_agent.core.agent import _carry_capture
    carry: list = []
    ok = types.SimpleNamespace(ok=True, data={})
    for tool in ("doom_look", "doom_do", "screen_look"):
        _carry_capture(carry, tool, {}, ok, '#1 edit "Bank balance" = "₹1,20,000"')
    assert carry == []
    _carry_capture(carry, "read_file", {"path": "x.txt"}, ok, "hello")
    assert len(carry) == 1


def test_windows_dictation_never_writes_the_recording_to_disk(monkeypatch):
    import tempfile
    seen = {}

    def run_ps(script, env, timeout=60, stdin_text=None):
        seen.update(script=script, env=env, stdin=stdin_text)
        return types.SimpleNamespace(returncode=0, stdout="scroll down\n", stderr="")
    monkeypatch.setattr(os_voice, "_run_ps", run_ps)
    monkeypatch.setattr(tempfile, "TemporaryDirectory", lambda *a, **k: pytest.fail("wrote a temp file"))
    wav = b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x01" * 60
    assert os_voice._transcribe_sapi(wav) == "scroll down"
    assert base64.b64decode(seen["stdin"]) == wav and "NAMMA_STT_IN" not in seen["env"]
    assert "SetInputToWaveStream" in seen["script"] and "SetInputToWaveFile" not in seen["script"]


def test_ending_a_run_keeps_the_next_asks_early_start_gate():
    """A held voice ask can arrive while the previous turn is finishing: the run's end must not
    drop its gate, or the ask would run without being confirmed."""
    db = Database(":memory:")
    sid = _doom_session(db)
    doom.begin(sid, "background")
    gate = doom.hold_until_confirmed(sid)
    assert doom.end(sid) is True and doom._gates.get(sid) is gate and doom.run_for(sid) is None
    assert doom.end(sid) is False
    doom.cancel(sid)
