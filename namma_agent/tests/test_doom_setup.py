"""Phase 26.12: Settings → Doom (the settings round trip, Doom's own model) and "Check my setup"
(each part failing, mocked; the model part priced first; `doctor doom`; the routes)."""
from __future__ import annotations

import types

import pytest

from namma_agent.core import doom, doom_check
from namma_agent.core.memory import Database
from namma_agent.core.providers.base import LLMResponse, Provider, ToolCall
from namma_agent.core.tools import ToolRegistry


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    doom._cfg_cache["at"] = 0.0
    doom._runs.clear()
    from namma_agent.core import doom_safety
    monkeypatch.setattr(doom_safety, "secure_prompt", lambda: "")
    yield
    doom._cfg_cache["at"] = 0.0


class _P(Provider):
    def __init__(self, name="anthropic", model="vision-1", responses=None):
        super().__init__(model=model)
        self.name = name
        self.calls = 0
        self._responses = list(responses or [])

    def is_available(self):
        return True

    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        self.calls += 1
        return self._responses.pop(0) if self._responses else LLMResponse(content="Done.")


# ── settings ─────────────────────────────────────────────────────────────────

def test_the_config_block_documents_every_setting_and_matches_the_defaults():
    from pathlib import Path

    import yaml

    import namma_agent
    block = yaml.safe_load((Path(namma_agent.__file__).parent / "config.yaml").read_text(encoding="utf-8"))["doom"]
    for key in ("mode", "allow_drive", "action_speed", "model", "max_steps", "max_minutes", "max_cost_inr",
                "private", "blocked_apps", "only_apps", "listen", "speak"):
        assert key in block, key
        assert block[key] == doom.DEFAULTS[key], key


def test_settings_round_trip_with_the_new_ones():
    out = doom.save_settings({"action_speed": "FAST", "model": " vision-pro ", "max_steps": 900,
                              "max_cost_inr": "12.5", "private": "true", "grids": {"x": "0-1"}})
    assert out["action_speed"] == "fast" and out["model"] == "vision-pro"
    assert out["max_steps"] == 500 and out["max_cost_inr"] == 12.5 and out["private"] is True
    assert "x" not in (out.get("grids") or {})                     # the learned grids aren't the UI's
    again = doom.settings(fresh=True)
    assert again["action_speed"] == "fast" and again["model"] == "vision-pro"
    with pytest.raises(ValueError):
        doom.save_settings({"action_speed": "warp"})
    from namma_agent.core import win_input
    win_input._speed_cache["at"] = 0.0
    assert win_input.speed() == "fast"                             # the cursor's glide follows it
    win_input._speed_cache["at"] = 0.0
    assert doom.save_settings({"model": ""})["model"] == ""


def _client(profiles=None, provider=None):
    from fastapi.testclient import TestClient

    from namma_agent.server.api import create_app
    from namma_agent.service import NammaAgentService
    svc = NammaAgentService(config={"persona": "core", "conversation": {}}, provider=provider or _P(),
                            registry=ToolRegistry(), db=Database(":memory:"))
    if profiles:
        svc._model_profiles = dict(profiles)
        built = {mid: _P(model=p["model"]) for mid, p in profiles.items()}
        svc.provider_for = lambda mid: built.get(mid) or svc.provider
    return TestClient(create_app(svc)), svc


def test_the_settings_route_lists_models_and_saves_speed_and_model(monkeypatch):
    from namma_agent.core import doom_grid
    c, _svc = _client({"a": {"label": "Seer", "model": "seer"}, "b": {"label": "Blind", "model": "blind"},
                       "c": {"label": "New", "model": "new"}})
    monkeypatch.setattr(doom_grid, "known", lambda p: {"seer": "0-1", "blind": "no_vision"}.get(p.model))
    got = c.get("/api/doom/settings").json()
    vis = {m["id"]: (m["vision"], m["why"]) for m in got["models"]}
    assert vis == {"a": ("yes", ""), "b": ("no", "can't see pictures"), "c": ("unknown", "")}
    assert "grids" not in got
    r = c.post("/api/doom/settings", json={"action_speed": "deliberate", "model": "a", "bogus": 1}).json()
    assert r["ok"] and r["action_speed"] == "deliberate" and r["model"] == "a" and "bogus" not in r
    assert c.post("/api/doom/settings", json={"action_speed": "warp"}).status_code == 400


def test_a_doom_turn_uses_doom_s_own_model(monkeypatch):
    """Settings → Doom → Model: a Doom turn goes to that model, a chat turn stays on the chat's."""
    from namma_agent.service import NammaAgentService
    chat = _P("anthropic", "chat-model")
    seer = _P("anthropic", "seer")
    db = Database(":memory:")
    svc = NammaAgentService(config={"persona": "core", "conversation": {}}, provider=chat,
                            registry=ToolRegistry(), db=db)
    svc.auto_title = lambda _sid: None
    svc._model_profiles = {"seer": {"model": "seer"}}
    svc.provider_for = lambda mid: seer if mid == "seer" else chat
    doom.save_settings({"model": "seer"})
    doom.give_consent("anthropic")
    monkeypatch.setattr(doom, "check_start", lambda provider, tell=None: "")
    try:
        sid = doom.new_session(db, "background")
        svc.run_turn("what's on screen?", session_id=sid, approval=lambda *a: True)
        assert seer.calls == 1 and chat.calls == 0
        svc.run_turn("hi", session_id=db.create_session(), approval=lambda *a: True)
        assert chat.calls >= 1 and seer.calls == 1                 # a chat turn keeps the chat's model
    finally:
        doom.forget_consent("anthropic")


# ── the check, each part failing ─────────────────────────────────────────────

def test_displays_ok_black_and_failing(monkeypatch):
    from PIL import Image

    from namma_agent.core import screen_feed
    monkeypatch.setattr(screen_feed, "monitors", lambda: [(0, 0, 100, 100), (100, 0, 200, 100)])
    monkeypatch.setattr(doom_check, "_grab", lambda box: Image.new("RGB", (10, 10), (90, 120, 200)))
    assert doom_check.check_displays()["status"] == "ok"
    assert "All 2 displays" in doom_check.check_displays()["detail"]
    monkeypatch.setattr(doom_check, "_grab", lambda box: Image.new("RGB", (10, 10), (0, 0, 0) if box[0] else (90, 90, 90)))
    r = doom_check.check_displays()
    assert r["status"] == "fail" and "Display 2 came back black" in r["detail"] and r["fix"]

    def boom(box):
        raise OSError("screen grab failed")
    monkeypatch.setattr(doom_check, "_grab", boom)
    assert doom_check.check_displays()["status"] == "fail"
    monkeypatch.setattr(screen_feed, "monitors", lambda: [])
    assert doom_check.check_displays()["detail"] == "No display found."


def test_doom_s_windows_hidden_shown_or_not_open(monkeypatch):
    monkeypatch.setattr(doom_check, "_own_windows", lambda: [(1, "A — Doom", 0x11), (2, "A — on-screen layer", 0x11)])
    assert doom_check.check_hidden()["status"] == "ok"
    monkeypatch.setattr(doom_check, "_own_windows", lambda: [(1, "A — Doom", 0x11), (2, "A — screen frames", 0)])
    r = doom_check.check_hidden()
    assert r["status"] == "fail" and "screen frames" in r["detail"]
    monkeypatch.setattr(doom_check, "_own_windows", lambda: [])
    assert doom_check.check_hidden()["status"] == "skip"


class _Scratch:
    opened = True
    value = "doom"
    field_ok = True
    closed = 0

    def __init__(self):
        self.handle = 77 if self.opened else 0

    def open(self):
        return self.handle

    def field(self):
        if self.field_ok is None:
            raise RuntimeError("UIA worker died")
        return {"name": doom_check.FIELD, "value": type(self).value} if self.field_ok else None

    def close(self):
        type(self).closed += 1


@pytest.fixture
def scratch(monkeypatch):
    from namma_agent.core import user_watch

    class S(_Scratch):
        pass
    S.closed = 0
    monkeypatch.setattr(doom_check, "_Scratch", S)
    monkeypatch.setattr(doom_check, "_type_probe", lambda s: "")
    monkeypatch.setattr(doom_check.time, "sleep", lambda s: None)
    monkeypatch.setattr(user_watch, "prewarm", lambda: None)
    monkeypatch.setattr(user_watch, "running", lambda: True)
    monkeypatch.setattr(user_watch, "stats", lambda: {"tick": {"hooked": True, "hook_ms": 40}, "last_error": ""})
    return S


def _by(results):
    return {r["id"]: r for r in results}


def test_the_window_parts_pass_and_the_window_is_closed(scratch):
    out = _by(doom_check.check_window(("uia", "input", "hooks")))
    assert [out[p]["status"] for p in ("uia", "input", "hooks")] == ["ok", "ok", "ok"]
    assert scratch.closed == 1


def test_the_window_parts_each_failing(scratch, monkeypatch):
    from namma_agent.core import user_watch
    scratch.field_ok = False                                    # UIA reads it but not the box
    scratch.value = "do"                                        # typing came out wrong
    out = _by(doom_check.check_window(("uia", "input")))
    assert out["uia"]["status"] == "fail" and out["input"]["status"] == "fail"
    scratch.field_ok = None                                     # UIA itself fails
    assert _by(doom_check.check_window(("uia",)))["uia"]["detail"].startswith("UI Automation failed")
    scratch.field_ok, scratch.value = True, "doom"
    monkeypatch.setattr(doom_check, "_type_probe", lambda s: "Another window stayed in front, so nothing was typed.")
    r = _by(doom_check.check_window(("input",)))["input"]
    assert r["status"] == "fail" and "stayed in front" in r["detail"] and r["fix"]
    monkeypatch.setattr(user_watch, "running", lambda: False)  # the hooks never started
    monkeypatch.setattr(user_watch, "stats", lambda: {"tick": {}, "last_error": "compile failed"})
    import itertools
    clock = itertools.count(0, 30)
    monkeypatch.setattr(doom_check.time, "monotonic", lambda: next(clock))
    r = _by(doom_check.check_window(("hooks",)))["hooks"]
    assert r["status"] == "fail" and "compile failed" in r["detail"]
    monkeypatch.setattr(user_watch, "running", lambda: True)
    monkeypatch.setattr(user_watch, "stats", lambda: {"tick": {"hooked": False}, "last_error": ""})
    assert "removed the hooks" in _by(doom_check.check_window(("hooks",)))["hooks"]["detail"]
    monkeypatch.setattr(user_watch, "stats", lambda: {"tick": {"hooked": True, "hook_ms": 60000}, "last_error": ""})
    assert _by(doom_check.check_window(("hooks",)))["hooks"]["status"] == "fail"
    scratch.opened = False                                      # the window never opened
    out = _by(doom_check.check_window(("uia", "input")))
    assert out["uia"]["status"] == out["input"]["status"] == "fail" and "didn't open" in out["uia"]["detail"]
    assert scratch.closed >= 6                                  # closed every time


def test_typing_goes_only_to_the_check_s_window(monkeypatch):
    """The probe types only when the check's window is in front, and gives the focus back."""
    from namma_agent.core import win_input
    typed, fronts = [], []
    monkeypatch.setattr(win_input, "foreground", lambda: 5)
    monkeypatch.setattr(win_input, "bring_to_front", lambda h, **k: fronts.append(h))
    monkeypatch.setattr(win_input, "root_of", lambda h: 5)         # someone else stayed in front
    monkeypatch.setattr(win_input, "type_text", lambda text, target_root=0: typed.append((text, target_root)))
    s = types.SimpleNamespace(handle=77)
    assert "stayed in front" in doom_check._type_probe(s) and not typed
    monkeypatch.setattr(win_input, "root_of", lambda h: 77)
    assert doom_check._type_probe(s) == "" and typed == [("doom", 77)]


def test_the_model_part_and_its_cost(monkeypatch):
    from namma_agent.core import doom_grid, pricing
    monkeypatch.setattr(pricing, "cost_usd", lambda model, usage: 0.01 if model == "seer" else None)
    c = doom_check.model_cost(_P("anthropic", "seer"))
    assert c["model"] == "seer" and c["inr"] == round(0.01 * (doom.settings().get("_inr_per_usd") or doom.FALLBACK_INR_PER_USD), 2)
    assert doom_check.model_cost(_P("anthropic", "mystery"))["inr"] is None
    for grid, status, words in (("0-1", "ok", "clicked the right place"), ("no_vision", "fail", "can't see pictures"),
                                ("fail", "fail", "wrong place"), ("", "fail", "The call failed")):
        monkeypatch.setattr(doom_grid, "learn", lambda p, g=grid: {"grid": g, "error": "401"})
        r = doom_check.check_model(_P())
        assert r["status"] == status and words in r["detail"], grid
    assert doom_check.check_model(_P(model=""))["detail"] == "No model is set up."


def test_a_real_model_check_sends_the_test_picture_not_the_screen(monkeypatch):
    sent = []

    class Seer(_P):
        def generate(self, messages, tools=None, **k):
            sent.extend(i for m in messages for i in (m.get("images") or []))
            return LLMResponse(content="", tool_calls=[ToolCall(id="1", name="click", args={"x": 1070, "y": 580})])
    r = doom_check.check_model(Seer())
    assert r["status"] == "ok" and len(sent) == 1 and sent[0]["media_type"] == "image/png"


def test_run_only_runs_the_model_when_named_and_never_raises(monkeypatch):
    monkeypatch.setattr(doom_check, "_IS_WIN", True)
    monkeypatch.setattr(doom_check, "check_displays", lambda: doom_check._res("displays", "ok", "fine"))

    def boom():
        raise RuntimeError("EnumWindows broke")
    monkeypatch.setattr(doom_check, "check_hidden", boom)
    monkeypatch.setattr(doom_check, "check_window", lambda parts: [doom_check._res(p, "ok", "fine") for p in parts])
    called = []
    monkeypatch.setattr(doom_check, "check_model", lambda p: called.append(p) or doom_check._res("model", "ok", "fine"))
    seen = []
    out = doom_check.run(on_result=seen.append)
    assert [r["id"] for r in out] == list(doom_check.LOCAL_PARTS) and not called and seen == out
    assert _by(out)["hidden"]["status"] == "fail" and "EnumWindows broke" in _by(out)["hidden"]["detail"]
    out = doom_check.run(["model"], provider="P")
    assert [r["id"] for r in out] == ["model"] and called == ["P"]
    monkeypatch.setattr(doom_check, "_IS_WIN", False)
    assert {r["status"] for r in doom_check.run(["displays", "input"])} == {"skip"}


def test_the_check_routes(monkeypatch):
    c, _svc = _client()
    ran = []
    monkeypatch.setattr(doom_check, "run", lambda parts, provider=None, on_result=None:
                        ran.append((list(parts), provider is not None)) or
                        [doom_check._res(p, "fail" if p == "hooks" else "ok", "x") for p in parts])
    r = c.post("/api/doom/check", json={}).json()
    assert ran[-1] == (list(doom_check.LOCAL_PARTS), False) and r["ok"] is False
    r = c.post("/api/doom/check", json={"parts": ["model", "nonsense"]}).json()
    assert ran[-1] == (["model"], True) and r["ok"] is True
    monkeypatch.setattr(doom_check, "model_cost", lambda p: {"label": "Anthropic", "model": p.model, "inr": 0.4, "local": False})
    assert c.get("/api/doom/check/cost").json()["inr"] == 0.4


def test_the_hands_run_the_pc_parts_only(monkeypatch):
    from fastapi.testclient import TestClient

    from namma_agent.server.hands_app import create_hands_app
    ran = []
    monkeypatch.setattr(doom_check, "run", lambda parts, provider=None, on_result=None:
                        ran.append(list(parts)) or [])
    c = TestClient(create_hands_app("k", None))
    assert c.post("/api/doom/check", json={}).status_code == 401
    c.post("/api/doom/check", json={"parts": ["model", "uia"]}, headers={"X-Namma-Token": "k"})
    assert ran == [["uia"]]                       # the model is the server's to test, not the PC's


def test_doctor_doom_prints_each_part_and_fails_on_a_problem(monkeypatch, capsys):
    from namma_agent.tui import cli
    monkeypatch.setattr(doom_check, "run", lambda parts, provider=None, on_result=None: [
        on_result(r) or r for r in (doom_check._res("displays", "ok", "The display captured."),
                                    doom_check._res("input", "fail", "Typed nothing.", "Leave the mouse alone."))])
    rc = cli.cmd_doctor(types.SimpleNamespace(what="doom", model=False))
    out = capsys.readouterr().out
    assert rc == 1 and "Screen capture" in out and "Typed nothing." in out and "Leave the mouse alone." in out
    ns = cli.build_parser().parse_args(["doctor", "doom", "--model"])
    assert ns.what == "doom" and ns.model is True
