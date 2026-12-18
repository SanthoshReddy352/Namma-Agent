"""Phase 22: wake word (features, streaming detector, desktop spotter), realtime voice,
Indian-language voice and their API routes. Offline: audio is synthetic, the network
SDKs are fakes, and no microphone is opened."""
from __future__ import annotations

import asyncio
import builtins
import io
import json
import os
import pathlib
import tempfile
import threading
import time
import types
import wave

import numpy as np
import pytest

from namma_agent.core import indic_voice, realtime, wake_spotter, wakeword
from namma_agent.core.wakeword import CHUNK, SAMPLE_RATE, StreamingDetector, WakeHead


def _tiny_head(threshold=0.5, seed=0, bias=0.0) -> WakeHead:
    rng = np.random.default_rng(seed)
    w1 = rng.normal(0, 0.01, (wakeword.EMB_WINDOW * wakeword.EMB_DIM, 4)).astype(np.float32)
    w2 = rng.normal(0, 0.01, (4, 1)).astype(np.float32)
    return WakeHead([(w1, np.zeros(4, np.float32)), (w2, np.full(1, bias, np.float32))], threshold, "Hey Test", {})


def _speechish(seconds=2.0, seed=1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    tone = 3000 * np.sin(2 * np.pi * 220 * t) * (np.sin(2 * np.pi * 2 * t) > 0)
    return np.clip(tone + rng.normal(0, 30, len(t)), -32768, 32767).astype(np.int16)


# ── 22.1: features and the head ───────────────────────────────────────────────

def test_phrase_follows_the_assistant_name():
    assert wakeword.phrase_for("Namma Agent") == "Hey Namma Agent"
    assert wakeword.phrase_for("  jarvis!! ") == "Hey jarvis"
    assert wakeword.slug("Hey Namma Agent") == "hey_namma_agent"


def test_streaming_features_match_the_clip_features_exactly():
    """The detector computes features 80 ms at a time; training computes them on whole
    clips. They must be the same numbers, or a model trained on clips misfires live."""
    models = wakeword.FeatureModels()
    audio = _speechish(2.4)
    clip = models.clip_embeddings(audio)
    det = StreamingDetector(_tiny_head(), models)
    worst = 0.0
    for k in range(len(audio) // CHUNK):
        det.feed(audio[k * CHUNK:(k + 1) * CHUNK])
        i = k + 1 - 10
        if 0 <= i < len(clip):
            worst = max(worst, float(np.abs(det._emb[-1] - clip[i]).max()))
    assert worst < 1e-3


def test_head_round_trips_through_json_and_scores_windows(tmp_path):
    head = _tiny_head(threshold=0.7)
    p = tmp_path / "h.json"
    p.write_text(json.dumps(head.to_json()), encoding="utf-8")
    back = WakeHead.load(p)
    x = np.random.default_rng(3).normal(0, 10, (5, 16, 96)).astype(np.float32)
    assert back.threshold == 0.7 and back.phrase == "Hey Test"
    assert np.allclose(back.scores(x), head.scores(x), atol=1e-6)
    assert ((head.scores(x) > 0) & (head.scores(x) < 1)).all()


def test_false_accepts_count_once_per_refractory_period():
    s = np.zeros(200)
    s[[10, 11, 12, 100, 150, 160]] = 0.9
    assert wakeword.false_accepts(s, 0.5, refractory=25) == 3


def test_the_shipped_model_meets_the_target_when_present():
    head = wakeword.load_head(wakeword.phrase_for("Namma Agent"))
    if head is None:
        pytest.skip("no trained model in assets yet")
    assert head.meta.get("false_accepts_per_10h", 99) < 1.0
    assert 0 < head.threshold < 1


# ── 22.3: the desktop spotter ─────────────────────────────────────────────────

def test_ring_buffer_wraps_and_drops_old_audio():
    ring = wake_spotter.AudioRing(seconds=0.25)            # 4000 samples
    ring.write(np.arange(3000, dtype=np.int16))
    assert np.array_equal(ring.read(1280), np.arange(1280, dtype=np.int16))
    ring.write(np.arange(3000, 6000, dtype=np.int16))      # overruns the reader
    assert ring.dropped > 0
    got = ring.read(1280)
    assert got is not None and got[0] == 6000 - 4000
    ring.clear()
    assert ring.read(1) is None and not ring.buf.any()


class _FakeSource:
    """Stands in for the microphone: pushes chunks into the ring from a thread."""

    def __init__(self, audio: np.ndarray):
        self.audio = audio
        self.opened = 0
        self.closed = 0
        self._stop = threading.Event()

    def __call__(self, ring):
        self.opened += 1
        self._stop.clear()

        def run():
            for i in range(0, len(self.audio) - CHUNK + 1, CHUNK):
                if self._stop.is_set():
                    return
                ring.write(self.audio[i:i + CHUNK])
                time.sleep(0.002)
        threading.Thread(target=run, daemon=True).start()
        return self

    def close(self):
        self.closed += 1
        self._stop.set()


def _wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_spotter_never_writes_audio_anywhere(monkeypatch):
    """Mocked audio through the real detector: every file-writing path is booby-trapped."""
    writes = []
    real_open = builtins.open

    def guarded_open(file, mode="r", *a, **k):
        if any(c in mode for c in "wax+"):
            writes.append(str(file))
        return real_open(file, mode, *a, **k)

    def trap(name):
        def f(*a, **k):
            writes.append(name)
            raise AssertionError(f"{name} called")
        return f
    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(io, "open", guarded_open)
    monkeypatch.setattr(os, "open", trap("os.open"))
    monkeypatch.setattr(pathlib.Path, "write_bytes", trap("write_bytes"))
    monkeypatch.setattr(pathlib.Path, "write_text", trap("write_text"))
    monkeypatch.setattr(wave, "open", trap("wave.open"))
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", trap("NamedTemporaryFile"))
    monkeypatch.setattr(tempfile, "mkstemp", trap("mkstemp"))
    monkeypatch.setattr(np, "save", trap("np.save"))

    src = _FakeSource(_speechish(3.0))
    fired = []
    sp = wake_spotter.WakeSpotter(on_wake=lambda: fired.append(1), phrase="Hey Test",
                                  head=_tiny_head(threshold=0.0), source=src, locked=lambda: False)
    sp.start()
    assert _wait(lambda: sp.detections >= 1)
    sp.stop()
    assert fired and writes == []
    assert sp.state == "off" and not sp.ring.buf.any()          # the RAM buffer is wiped on stop


def test_spotter_pauses_while_the_screen_is_locked():
    locked = {"v": True}
    src = _FakeSource(np.zeros(SAMPLE_RATE * 30, dtype=np.int16))
    states = []
    sp = wake_spotter.WakeSpotter(on_wake=lambda: None, phrase="Hey Test", head=_tiny_head(threshold=1.1),
                                  source=src, locked=lambda: locked["v"], on_state=states.append)
    sp.start()
    assert _wait(lambda: sp.state == "paused")
    assert src.opened == 0                                       # the mic is never opened while locked
    locked["v"] = False
    assert _wait(lambda: sp.state == "listening")
    assert src.opened == 1
    locked["v"] = True
    assert _wait(lambda: sp.state == "paused", timeout=5)
    assert src.closed == 1                                       # and it is closed again on lock
    sp.external_lock = False
    sp.stop()
    assert states[:3] == ["paused", "listening", "paused"]


def test_spotter_reports_a_missing_model_and_a_missing_microphone():
    sp = wake_spotter.WakeSpotter(on_wake=lambda: None, phrase="Hey Nobody", head=None)
    sp.head = None
    assert sp.start()["state"] == "no_model"

    def no_mic(ring):
        raise ImportError("sounddevice")
    sp = wake_spotter.WakeSpotter(on_wake=lambda: None, phrase="Hey Test", head=_tiny_head(), source=no_mic,
                                  locked=lambda: False)
    sp.start()
    assert _wait(lambda: sp.state == "unavailable")
    assert "sounddevice" in sp.error
    sp.stop()


def test_wake_word_only_listens_in_the_desktop_app(monkeypatch):
    monkeypatch.delenv("NAMMA_DESKTOP", raising=False)
    monkeypatch.delenv("NAMMA_WAKE_FORCE", raising=False)
    saved = []
    out = wake_spotter.set_enabled(True, saved.append)
    assert saved == [True] and out["state"] == "unavailable"
    assert wake_spotter.start_if_configured({"voice": {"wake_word": {"enabled": True}}}) is None


# ── 22.4: realtime ────────────────────────────────────────────────────────────

def test_realtime_resolves_from_the_chat_provider(monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    spec, why = realtime.resolve({}, "google")
    assert spec is None and "GOOGLE_API_KEY" in why
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    spec, _ = realtime.resolve({}, "google")
    assert spec.provider == "google" and spec.model == realtime.DEFAULT_MODELS["google"]
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    assert realtime.resolve({}, "openai")[0].provider == "openai"
    assert realtime.resolve({}, "openai", base_url="https://api.groq.com/openai/v1")[0] is None
    assert realtime.resolve({}, "openai_compat")[0] is None
    assert realtime.resolve({"voice": {"realtime": {"mode": "off"}}}, "google")[0] is None


def test_realtime_resamples_16k_to_24k():
    pcm = (np.sin(np.arange(1600) / 5) * 8000).astype(np.int16).tobytes()
    out = realtime.resample(pcm, 16000, 24000)
    assert len(out) == 2400 * 2


def test_gemini_and_openai_messages_become_the_same_events():
    ns = types.SimpleNamespace
    msg = ns(server_content=ns(interrupted=False, turn_complete=True,
                               model_turn=ns(parts=[ns(inline_data=ns(data=b"\x01\x00"))]),
                               input_transcription=ns(text="what time"), output_transcription=ns(text="It's nine")),
             tool_call=ns(function_calls=[ns(id="c1", name="ask_agent", args={"request": "remind me"})]))
    evs = realtime.gemini_events(msg)
    assert [e["type"] for e in evs] == ["audio", "user_text", "assistant_text", "turn_done", "handoff"]
    assert evs[-1] == {"type": "handoff", "call_id": "c1", "name": "ask_agent", "request": "remind me", "doom": False}

    import base64
    o = realtime.openai_events
    assert o(ns(type="response.output_audio.delta", delta=base64.b64encode(b"ab").decode())) == [{"type": "audio", "pcm": b"ab"}]
    assert o(ns(type="input_audio_buffer.speech_started")) == [{"type": "interrupted"}]
    assert o(ns(type="response.function_call_arguments.done", call_id="x", name="ask_agent",
                arguments='{"request": "hi"}'))[0]["request"] == "hi"
    assert o(ns(type="response.done")) == [{"type": "turn_done"}]
    assert o(ns(type="session.updated")) == []


class _FakeAdapter(realtime.Adapter):
    def __init__(self, events):
        self._events = events
        self.audio = []
        self.results = []
        self.closed = False

    async def connect(self):
        pass

    async def send_audio(self, pcm):
        self.audio.append(pcm)

    async def send_tool_result(self, call_id, name, text):
        self.results.append((call_id, name, text))

    async def events(self):
        for e in self._events:
            await asyncio.sleep(0.01)
            yield e
        await asyncio.sleep(0.2)

    async def close(self):
        self.closed = True


def test_bridge_relays_audio_events_and_hand_off_answers():
    adapter = _FakeAdapter([{"type": "user_text", "text": "hi"}, {"type": "audio", "pcm": b"\x00\x01"},
                            {"type": "handoff", "call_id": "c", "name": "ask_agent", "request": "x"}])
    inbox = [{"bytes": b"\x05\x00" * 10}, {"text": json.dumps({"type": "tool_result", "call_id": "c",
                                                                "name": "ask_agent", "text": "done"})}]
    sent_json, sent_bytes = [], []

    async def recv():
        if inbox:
            return inbox.pop(0)
        await asyncio.sleep(0.5)
        return {"type": "websocket.disconnect"}

    async def sj(d):
        sent_json.append(d)

    async def sb(b):
        sent_bytes.append(b)

    asyncio.run(realtime.bridge(adapter, recv, sj, sb))
    assert sent_json[0] == {"type": "ready"}
    assert {"type": "user_text", "text": "hi"} in sent_json and sent_bytes == [b"\x00\x01"]
    assert any(e["type"] == "handoff" for e in sent_json)
    assert adapter.audio == [b"\x05\x00" * 10] and adapter.results == [("c", "ask_agent", "done")]
    assert adapter.closed


def test_bridge_reports_a_failed_connection():
    class Bad(_FakeAdapter):
        async def connect(self):
            raise OSError("no network")
    out = []

    async def sj(d):
        out.append(d)
    asyncio.run(realtime.bridge(Bad([]), None, sj, None))
    assert out and out[0]["type"] == "error"


# ── 22.5: Indian-language voice ───────────────────────────────────────────────

def test_indic_voice_picks_language_and_voice_from_the_script():
    assert indic_voice.detect_language("ನಾಳೆ ಮೀಟಿಂಗ್ ಇದೆ") == "kn"
    assert indic_voice.detect_language("कल मीटिंग है") == "hi"
    assert indic_voice.detect_language("hello there") == "en-IN"
    assert indic_voice.voice_for("auto", "female", "நாளைக்கு மீட்டிங்") == "ta-IN-PallaviNeural"
    assert indic_voice.voice_for("kn", "male") == "kn-IN-GaganNeural"
    assert set(indic_voice.VOICES) <= set(indic_voice.LANGUAGES)


def test_indic_transcription_sends_the_language_and_a_code_mixed_prompt(monkeypatch):
    seen = {}

    class FakeOpenAI:
        def __init__(self, api_key, base_url):
            seen.update(key=api_key, base_url=base_url)
            self.audio = types.SimpleNamespace(transcriptions=types.SimpleNamespace(create=self.create))

        def create(self, file, **kw):
            seen.update(kw, name=file.name)
            return types.SimpleNamespace(text=" ನಾಳೆ meeting ಇದೆ ", language="Kannada")
    import openai
    monkeypatch.setattr(openai, "OpenAI", FakeOpenAI)
    monkeypatch.setenv("GROQ_API_KEY", "g")
    out = indic_voice.transcribe(b"RIFF....", "kn", {"voice": {}})
    assert out == {"text": "ನಾಳೆ meeting ಇದೆ", "engine": "indic", "language": "Kannada"}
    assert seen["language"] == "kn" and "office" in seen["prompt"] and seen["model"] == "whisper-large-v3"
    assert seen["base_url"].startswith("https://api.groq.com")
    seen.clear()
    indic_voice.transcribe(b"x", "auto", {"voice": {}})
    assert "language" not in seen                     # auto: Whisper detects it


def test_indic_transcription_needs_a_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(indic_voice.IndicVoiceError, match="GROQ_API_KEY"):
        indic_voice.transcribe(b"x", "kn", {"voice": {}})


def test_indic_speech_uses_the_chosen_voice(monkeypatch):
    seen = {}

    class FakeCommunicate:
        def __init__(self, text, voice, rate="+0%"):
            seen.update(text=text, voice=voice, rate=rate)

        async def stream(self):
            yield {"type": "audio", "data": b"ID3mp3"}
            yield {"type": "WordBoundary"}
    fake = types.SimpleNamespace(Communicate=FakeCommunicate)
    monkeypatch.setitem(__import__("sys").modules, "edge_tts", fake)
    assert indic_voice.synthesize("ನಮಸ್ಕಾರ ಹೇಗಿದ್ದೀರಾ", "auto", "male", rate=2) == b"ID3mp3"
    assert seen["voice"] == "kn-IN-GaganNeural" and seen["rate"] == "+10%"


# ── API ───────────────────────────────────────────────────────────────────────

def _client(monkeypatch, config_extra=None):
    from fastapi.testclient import TestClient

    from namma_agent.core.memory import Database
    from namma_agent.core.providers.base import LLMResponse, Provider
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.server.api import create_app
    from namma_agent.service import NammaAgentService

    class P(Provider):
        name = "scripted"

        def __init__(self):
            super().__init__(model="scripted")

        def is_available(self):
            return True

        def generate(self, *a, **k):
            return LLMResponse(content="hi")
    cfg = {"persona": "core", "conversation": {}, "voice": {"tts_engine": "indic", "language": "kn"},
           "provider": {"type": "openai_compat", "model": "m"}}
    cfg.update(config_extra or {})
    svc = NammaAgentService(config=cfg, provider=P(), registry=ToolRegistry(), db=Database(":memory:"))
    return TestClient(create_app(svc)), svc


def test_api_voice_routes_indic_and_realtime_status(monkeypatch):
    monkeypatch.setattr(indic_voice, "synthesize", lambda text, lang, gender, rate=0: b"ID3" + lang.encode())
    monkeypatch.setattr(indic_voice, "transcribe", lambda audio, lang, cfg: {"text": "ok", "engine": "indic", "language": lang})
    c, _ = _client(monkeypatch)
    r = c.post("/api/voice/tts", json={"text": "ನಮಸ್ಕಾರ"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and r.content == b"ID3kn"
    r = c.post("/api/voice/stt?engine=indic&language=ta", content=b"RIFFxxxxWAVE")
    assert r.json() == {"text": "ok", "engine": "indic", "language": "ta"}
    st = c.get("/api/voice").json()
    assert "kn" in st["indic"]["languages"] and st["prefs"]["language"] == "kn"
    rt = c.get("/api/voice/realtime").json()
    assert rt["available"] is False and "realtime" in rt["reason"]


def test_api_wake_status_and_toggle(monkeypatch):
    import namma_agent.config as cfgmod
    saved = []
    monkeypatch.setattr(cfgmod, "update_config", lambda updates, path=None: saved.append(updates) or {})
    monkeypatch.delenv("NAMMA_DESKTOP", raising=False)
    wake_spotter.reset_for_tests()
    c, svc = _client(monkeypatch)
    st = c.get("/api/wake").json()
    assert st["phrase"].startswith("Hey ") and st["state"] in ("off", "no_model")
    r = c.post("/api/wake", json={"enabled": False}).json()
    assert r["state"] == "off" and saved == [{"voice": {"wake_word": {"enabled": False}}}]
    assert svc.config["voice"]["wake_word"]["enabled"] is False
    assert c.post("/api/wake", json={"locked": True}).json()["phrase"].startswith("Hey ")


def test_api_realtime_socket_says_unavailable(monkeypatch):
    c, _ = _client(monkeypatch)
    with c.websocket_connect("/ws/realtime") as ws:
        assert ws.receive_json()["type"] == "unavailable"


def test_spoken_text_drops_what_whisper_invents_for_silence():
    from namma_agent.core.indic_voice import LANG_PROMPTS, MIXED_PROMPT, spoken_text

    def seg(text, nsp=0.05, lp=-0.3):
        return {"text": text, "no_speech_prob": nsp, "avg_logprob": lp}
    # Whisper's own no-speech rule
    assert spoken_text({"segments": [seg("Hello, I'm a deaf person.", 0.8, -1.3),
                                     seg(" What is twelve times eleven?")]}, MIXED_PROMPT) == "What is twelve times eleven?"
    # a click comes back as a lone full stop
    assert spoken_text({"text": " .", "segments": [seg(" .", 0.13, -0.49)]}, MIXED_PROMPT) == ""
    assert spoken_text({"text": " ."}, MIXED_PROMPT) == ""
    # the prompt read back
    assert spoken_text({"segments": [seg("Keep English words in English and the rest in its own script.")]},
                       MIXED_PROMPT) == ""
    # real code-mixed speech that shares words with the prompt stays
    kn = "ನಾಳೆ meeting ಇದೆ, please remind me at 9."
    assert spoken_text({"segments": [seg(kn)]}, LANG_PROMPTS["kn"]) == kn
    # objects (the OpenAI client's types) as well as dicts
    from types import SimpleNamespace as NS
    assert spoken_text(NS(text="Hi", segments=[NS(text="Hi there, set a timer.", no_speech_prob=0.1,
                                                  avg_logprob=-0.2)]), MIXED_PROMPT) == "Hi there, set a timer."
