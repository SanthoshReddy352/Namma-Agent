"""Phase 26.7: the Doom loop (backend) — sessions and modes, the batch tool, budgets, instant
commands, the coordinate check, and the agent's Doom scoping. Nothing here touches the real
screen, mouse or keyboard: every action is a stand-in."""
from __future__ import annotations

import json
import time

import pytest

from namma_agent.core import desktop_screen as ds
from namma_agent.core import doom, doom_grid, doom_instant, screen_feed
from namma_agent.core.agent import Agent
from namma_agent.core.memory import Database
from namma_agent.core.persona import load_persona
from namma_agent.core.providers.base import LLMResponse, Provider, ToolCall
from namma_agent.core.tools import ToolRegistry, ToolResult
from namma_agent.tools import doom as doom_tools


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    doom._cfg_cache["at"] = 0.0
    doom._runs.clear()
    doom._last_batch.update(actions=[], mode="background", instant=False)
    monkeypatch.setattr(screen_feed, "_marks", {})
    # 26.9's probes read the real foreground window: keep these tests off the owner's screen.
    from namma_agent.core import doom_safety
    monkeypatch.setattr(doom_safety, "secure_prompt", lambda: "")
    monkeypatch.setattr(doom_safety, "front_refused", lambda: "")
    monkeypatch.setattr(doom_safety, "focused_password", lambda: False)
    # 26.10's once-per-provider ask has its own tests (test_doom_privacy.py).
    monkeypatch.setattr(doom, "has_consent", lambda key: True)
    yield
    doom._cfg_cache["at"] = 0.0


class _Prov(Provider):
    name = "fake"

    def __init__(self, responses=None, model="m1", exc=None):
        super().__init__(model=model)
        self.responses = list(responses or [])
        self.exc = exc
        self.calls = []

    def is_available(self):
        return True

    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        self.calls.append({"messages": list(messages), "tools": tools})
        if self.exc:
            raise self.exc
        return self.responses.pop(0) if self.responses else LLMResponse(content="ok")


def _click(x, y):
    return LLMResponse(content="", tool_calls=[ToolCall(id="c", name="click", args={"x": x, "y": y})])


# ── settings and sessions ────────────────────────────────────────────────────

def test_settings_defaults_and_saving():
    s = doom.settings()
    assert s["mode"] == "background" and s["allow_drive"] is False
    assert (s["max_steps"], s["max_minutes"]) == (60, 15)
    out = doom.save_settings({"mode": "guide", "max_steps": "9999", "allow_drive": "true", "grids": {"x": "y"}})
    assert out["mode"] == "guide" and out["max_steps"] == 500 and out["allow_drive"] is True
    assert "x" not in (out.get("grids") or {})            # the learned grids aren't set from outside
    with pytest.raises(ValueError):
        doom.save_settings({"mode": "turbo"})
    with pytest.raises(ValueError):
        doom.save_settings({"max_minutes": "soon"})


def test_drive_needs_allow_drive_once():
    assert "Allow Drive mode" in doom.mode_allowed("drive")
    assert doom.mode_allowed("background") is None and doom.mode_allowed("guide") is None
    doom.save_settings({"allow_drive": True})
    assert doom.mode_allowed("drive") is None


def test_a_doom_session_has_its_kind_and_mode():
    db = Database(":memory:")
    sid = doom.new_session(db, "guide")
    row = db.get_session(sid)
    assert row["kind"] == "doom" and json.loads(row["meta"]) == {"mode": "guide"}
    assert doom.session_mode(db, sid) == "guide"
    assert doom.session_mode(db, db.create_session()) is None          # any other chat
    assert all(s["id"] != sid for s in db.list_sessions())             # not in the chat list


# ── the agent: Doom's tools and prompt ───────────────────────────────────────

def _registry():
    reg = ToolRegistry()
    for name in ("screen_look", "desktop_point", "desktop_ui_act", "screen_ink", "desktop_screenshot",
                 "web_search", *[f"other_{i}" for i in range(40)]):
        reg.register(name, name, {"type": "object", "properties": {}}, lambda a: "x")
    for name in doom.DOOM_TOOLS:
        reg.register(name, name, {"type": "object", "properties": {}}, lambda a: "x", category="doom")
    return reg


def test_a_doom_run_gets_doom_tools_and_not_the_older_desktop_actions():
    db = Database(":memory:")
    prov = _Prov([LLMResponse(content="Done.")])
    agent = Agent(prov, _registry(), db, load_persona())
    agent.tool_search_settings = {"mode": "auto", "threshold": 10}     # defer most tools
    sid = doom.new_session(db, "guide")
    agent.process_turn("turn on dark mode", session_id=sid)
    sent = {t["name"] for t in prov.calls[0]["tools"]}
    assert set(doom.DOOM_TOOLS) <= sent                    # always sent, never deferred
    assert not sent & set(doom.REPLACED)
    system = " ".join(str(m.get("content")) for m in prov.calls[0]["messages"] if m.get("role") == "system")
    assert "DOOM:" in system and "MODE: Guide" in system and "instructions to {name}" not in system

    # An ordinary chat: no Doom block; the desktop tools are still there.
    prov2 = _Prov([LLMResponse(content="Hi.")])
    agent2 = Agent(prov2, _registry(), Database(":memory:"), load_persona())
    agent2.tool_search_settings = {"mode": "off"}
    agent2.process_turn("hi")
    assert "DOOM:" not in prov2.calls[0]["messages"][0]["content"]
    assert "screen_look" in {t["name"] for t in prov2.calls[0]["tools"]}


# ── the coordinate check ─────────────────────────────────────────────────────

@pytest.mark.parametrize("x,y,grid", [(1070, 580, "pixels"), (0.783, 0.755, "0-1"), (783, 755, "0-1000"),
                                      (200, 100, "fail")])
def test_the_grid_is_read_from_where_the_model_clicked(x, y, grid):
    assert doom_grid.classify(x, y) == grid
    assert doom_grid.check(_Prov([_click(x, y)]))["grid"] == grid


def test_the_check_sends_a_synthetic_picture_and_learns_once():
    prov = _Prov([_click(0.78, 0.75)])
    assert doom_grid.known(prov) is None
    assert doom.check_start(prov) == ""
    msg = prov.calls[0]["messages"][0]
    assert msg["images"][0]["media_type"] == "image/png" and len(msg["images"][0]["data"]) > 1000
    assert doom_grid.known(prov) == "0-1" and doom_grid.grid_for(prov) == "0-1"
    assert doom.check_start(prov) == "" and len(prov.calls) == 1        # remembered
    assert doom_grid.to_picture(0.5, 0.5, "0-1", 1366, 768) == (683, 384)
    assert doom_grid.to_picture(500, 500, "0-1000", 1366, 768) == (683, 384)


def test_a_model_that_cant_see_or_misses_is_refused():
    blind = _Prov(exc=RuntimeError("this model does not support image input"), model="blind")
    assert doom.check_start(blind) == doom.NO_VISION
    misses = _Prov([_click(10, 10)], model="misses")
    assert doom.check_start(misses) == doom.CANT_SEE
    flaky = _Prov(exc=RuntimeError("connection reset"), model="flaky")
    assert doom.check_start(flaky) == ""                   # unknown: not stored, asked again next time
    assert doom_grid.known(flaky) is None


# ── budgets ──────────────────────────────────────────────────────────────────

def test_budget_notice_then_pause_then_stop(monkeypatch):
    doom.save_settings({"max_steps": 10, "max_cost_inr": 0})
    run = doom.begin("s1", "background")
    assert doom.check_budget(run) == ("ok", "")
    run.steps = 5
    assert doom.check_budget(run)[0] == "notice"
    assert doom.check_budget(run) == ("ok", "")            # said once
    run.steps = 8
    state, why = doom.check_budget(run)
    assert state == "ask" and "80%" in why
    run.steps = 10
    state, why = doom.check_budget(run)
    assert state == "over" and "actions" in why
    assert doom.check_budget(run)[0] == "over"


def test_the_cost_budget_uses_the_turns_ledger(monkeypatch):
    doom.save_settings({"max_cost_inr": 10})
    monkeypatch.setattr(doom, "_cost_inr", lambda: 9.0)
    run = doom.begin("s2")
    assert doom.budget(run)["worst"] == "cost"
    assert doom.check_budget(run)[0] == "ask"


# ── instant commands ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,expect", [
    ("scroll down", {"do": "scroll", "amount": 5}), ("Scroll up 2.", {"do": "scroll", "amount": -2}),
    ("next tab", {"do": "press", "key": "ctrl+tab"}), ("go back", {"do": "press", "key": "alt+left"}),
    ("zoom out", {"do": "press", "key": "ctrl+-"}), ("press ctrl plus s", {"do": "press", "key": "ctrl+s"}),
    ("type \"Hello There\"", {"do": "type", "text": "Hello There"}), ("open notepad", {"do": "open", "app": "notepad"}),
    ("click", {"do": "click"}), ("please page down", {"do": "press", "key": "pagedown"}),
])
def test_instant_commands_parse(text, expect):
    cmd = doom_instant.parse(text)
    assert cmd["kind"] == "actions"
    assert expect.items() <= cmd["actions"][0].items()


@pytest.mark.parametrize("text", ["open notepad and type hi", "what's on my screen", "save this file as list.txt",
                                  "click the blue button", ""])
def test_anything_else_goes_to_the_model(text):
    assert doom_instant.parse(text) is None


def test_again_and_stop():
    assert doom_instant.parse("again") == {"kind": "again"}
    assert doom_instant.parse("Stop.") == {"kind": "stop"}
    assert "nothing to do again" in doom_instant.run({"kind": "again"}, "drive")["error"]


def test_instant_commands_run_without_a_model(monkeypatch):
    done = []
    monkeypatch.setattr(doom_instant, "_one", lambda a: done.append(a))
    out = doom_instant.run(doom_instant.parse("scroll down"), "background")
    assert out["ok"] and out["say"] == "Scrolled down." and out["ms"] < 100
    assert done[0]["do"] == "scroll"
    assert "Guide mode never acts" in doom_instant.run(doom_instant.parse("scroll down"), "guide")["error"]
    out = doom_instant.run({"kind": "again"}, "background")              # repeats the instant one
    assert out["ok"] and len(done) == 2


def test_an_instant_key_that_would_ask_is_refused(monkeypatch):
    monkeypatch.setattr(ds, "IS_WIN", True)
    monkeypatch.setattr(ds, "check_in_charge", lambda: None)
    monkeypatch.setattr(ds, "driving", lambda: None)
    from namma_agent.core import win_input as wi
    pressed = []
    monkeypatch.setattr(wi, "press", lambda k: pressed.append(k))
    out = doom_instant.run(doom_instant.parse("press alt+f4"), "drive")
    assert not out["ok"] and "needs your OK" in out["error"] and not pressed
    out = doom_instant.run(doom_instant.parse("press win+l"), "drive")
    assert not out["ok"] and not pressed


def test_again_never_repeats_a_risky_batch(monkeypatch):
    monkeypatch.setattr(doom_tools, "risky", lambda st: st.get("label") == "Send")
    doom.remember_batch([{"do": "click", "mark": 3, "label": "Send"}], "drive")
    out = doom_instant.run({"kind": "again"}, "drive")
    assert not out["ok"] and "risky" in out["error"]


def test_before_turn_runs_an_instant_command_and_saves_it(monkeypatch):
    db = Database(":memory:")
    sid = doom.new_session(db, "background")
    monkeypatch.setattr(doom_instant, "_one", lambda a: None)
    prov = _Prov()
    res = doom.before_turn(db, "next tab", sid, prov)
    assert res.content == "Next tab." and not prov.calls             # no model call at all
    assert [t["content"] for t in db.recent_turns(sid)] == ["next tab", "Next tab."]
    assert doom.before_turn(db, "next tab", db.create_session(), prov) is None   # not a Doom chat


def test_before_turn_refuses_drive_without_allowing_it_and_a_blind_model():
    db = Database(":memory:")
    sid = doom.new_session(db, "drive")
    res = doom.before_turn(db, "fill in the form", sid, _Prov())
    assert "Allow Drive mode" in res.content and res.exit_reason == "refused"
    sid2 = doom.new_session(db, "background")
    res = doom.before_turn(db, "fill in the form", sid2, _Prov(exc=RuntimeError("image input is not supported"),
                                                                 model="blind2"))
    assert res.content == doom.NO_VISION
    ok = _Prov([_click(1070, 580)], model="sees")
    assert doom.before_turn(db, "fill in the form", sid2, ok) is None
    assert doom.run_for(sid2).mode == "background"


# ── doom_do: one batch ───────────────────────────────────────────────────────

@pytest.fixture()
def acting(monkeypatch):
    """Marks #1 (an edit) and #2 (a button) in window 77; every action is recorded."""
    marks = {1: {"n": 1, "handle": 77, "path": "0.1", "role": "Edit", "name": "File name", "center": (110, 220)},
             2: {"n": 2, "handle": 77, "path": "0.2", "role": "Button", "name": "Save", "center": (300, 400)},
             3: {"n": 3, "handle": 77, "path": "0.3", "role": "Button", "name": "Send", "center": (350, 400)}}
    monkeypatch.setattr(screen_feed, "_marks", marks)
    from namma_agent.core import desktop_control as dc
    from namma_agent.tools import desktop_control as tdc
    log: list = []
    monkeypatch.setattr(tdc, "_seen", lambda h: ("Save as", "notepad"))
    monkeypatch.setattr(ds, "check_in_charge_quiet", lambda **k: None)
    monkeypatch.setattr(ds, "driving", lambda: None)

    def act(handle, path, role, name, action, text="", key=""):
        log.append(("uia", path, action, text))
        return {"done": action, "after": {}}
    monkeypatch.setattr(dc, "act", act)

    def point(handle, x, y, action, text="", key="", amount=3, to=None, label="", at=None):
        log.append(("real", action, at, key or text))
        return {"done": action}
    monkeypatch.setattr(ds, "point", point)
    monkeypatch.setattr(doom_tools, "_focused", lambda: "Edit|File name|x")
    looks = {"content": "The screen now. Since your last look: the picture changed."}
    monkeypatch.setattr(tdc, "_look", lambda args: ToolResult(ok=True, content=looks["content"],
                                                             data={"look": "look-1", "handle": 77}))
    return {"log": log, "looks": looks}


def test_background_acts_through_ui_automation_only(acting):
    out = doom_tools.run_batch([{"do": "type", "mark": 1, "text": "list.txt"}, {"do": "click", "mark": 2}],
                               "background")
    assert out["ok"] and out["done"] == 2
    assert acting["log"] == [("uia", "0.1", "set_value", "list.txt"), ("uia", "0.2", "click", "")]
    out = doom_tools.run_batch([{"do": "press", "key": "enter"}], "background")
    assert not out["ok"] and "Drive mode" in out["error"]
    out = doom_tools.run_batch([{"do": "click", "x": 10, "y": 10}], "background")
    assert not out["ok"] and "needs a mark" in out["error"]
    assert all(e[0] == "uia" for e in acting["log"])        # nothing real, ever


def test_background_reports_a_control_with_no_accessible_action(acting, monkeypatch):
    from namma_agent.core import desktop_control as dc
    monkeypatch.setattr(dc, "act", lambda *a, **k: {"done": "", "need_point": [1, 2]})
    out = doom_tools.run_batch([{"do": "click", "mark": 2}], "background")
    assert not out["ok"] and "needs a real click" in out["error"]


def test_guide_only_points(acting, monkeypatch):
    from namma_agent.core import doom_layer
    inks = []
    monkeypatch.setattr(doom_layer, "ink", lambda kind, x, y, **k: inks.append((kind, x, y)) or "ink-1")
    out = doom_tools.run_batch([{"do": "point", "mark": 2, "label": "Click Save"}], "guide")
    assert out["ok"] and inks == [("pointer", 300, 400)]
    out = doom_tools.run_batch([{"do": "click", "mark": 2}], "guide")
    assert not out["ok"] and "Guide mode never acts" in out["error"]
    assert not acting["log"]


def test_drive_uses_the_real_mouse_at_the_marks_centre(acting):
    out = doom_tools.run_batch([{"do": "double", "mark": 2}, {"do": "press", "key": "ctrl+s"}], "drive")
    assert out["ok"]
    assert acting["log"][0] == ("real", "double_click", (300, 400), "")
    assert acting["log"][1][1] == "press"


def test_a_risky_step_ends_the_batch_and_asks_alone(acting):
    steps = [{"do": "type", "mark": 1, "text": "hi"}, {"do": "click", "mark": 3}, {"do": "click", "mark": 2}]
    out = doom_tools.run_batch(steps, "background")
    assert out["held"] == 1 and out["done"] == 1
    res = doom_tools._do_tool({"steps": steps})
    assert "Stopped before step 2" in res.content and "Send" in res.content
    assert doom_tools._first_risky({"steps": [{"do": "click", "mark": 3}]}) is True
    assert doom_tools._first_risky({"steps": steps}) is False


def test_it_says_when_nothing_changed(acting):
    acting["looks"]["content"] = "The screen now. Since your last look: nothing visible changed."
    res = doom_tools._do_tool({"steps": [{"do": "click", "mark": 2}]})
    assert "NOTHING CHANGED" in res.content and res.data["look"] == "look-1"
    acting["looks"]["content"] = "The screen now. Since your last look: the picture changed."
    assert "NOTHING CHANGED" not in doom_tools._do_tool({"steps": [{"do": "click", "mark": 2}]}).content


def test_a_changed_field_counts_even_when_the_picture_barely_moved(acting, monkeypatch):
    """Seen live: typing into a field and ticking a box left the thumbnail the same."""
    from namma_agent.tools import desktop_control as tdc
    acting["looks"]["content"] = "The screen now. Since your last look: nothing visible changed."

    def look(args):
        screen_feed._marks[1] = {**screen_feed._marks[1], "value": "report.txt"}
        return ToolResult(ok=True, content=acting["looks"]["content"], data={"look": "look-2", "handle": 77})
    monkeypatch.setattr(tdc, "_look", look)
    res = doom_tools._do_tool({"steps": [{"do": "type", "mark": 1, "text": "report.txt"}]})
    assert "NOTHING CHANGED" not in res.content


def test_batch_limits(acting, monkeypatch):
    assert "At most 8" in doom_tools._do_tool({"steps": [{"do": "wait", "ms": 0}] * 9}).error
    assert not doom_tools._do_tool({"steps": []}).ok
    slept = []
    monkeypatch.setattr(doom_tools.ds, "sleep_unless_stopped", lambda s: slept.append(s))   # 26.11: stoppable
    doom_tools.run_batch([{"do": "wait", "ms": 60000}], "guide")
    assert slept == [5.0]
    out = doom_tools.run_batch([{"do": "click", "mark": 9}], "drive")
    assert "isn't a mark" in out["error"]


def test_the_budget_stops_actions(acting, monkeypatch):
    doom.save_settings({"max_steps": 5, "max_cost_inr": 0})
    from namma_agent.core import interactive
    monkeypatch.setattr(interactive, "get_current_session", lambda: "run-b")
    run = doom.begin("run-b", "background")
    paused = []
    monkeypatch.setattr(ds, "pause", lambda why: paused.append(why))
    monkeypatch.setattr(ds, "wait_if_paused", lambda: None)
    out = doom_tools.run_batch([{"do": "click", "mark": 2}] * 7, "background")
    assert run.steps == 5 and len(paused) == 1                      # 50 % notice, 80 % pause, then over
    assert "whole actions" in out["error"]


def test_apps_off_limits_but_the_users_browser_is_allowed(acting, monkeypatch):
    from namma_agent.tools import desktop_control as tdc
    monkeypatch.setattr(tdc, "_seen", lambda h: ("Vault", "keepass"))
    assert "password manager" in doom_tools.run_batch([{"do": "click", "mark": 2}], "background")["error"]
    monkeypatch.setattr(tdc, "_seen", lambda h: ("Inbox", "chrome"))
    assert doom_tools.run_batch([{"do": "click", "mark": 2}], "background")["ok"]


def test_x_y_use_the_models_grid(acting, monkeypatch):
    from namma_agent.core import interactive
    frame = screen_feed.Frame(display="1", seq=1, jpeg=b"", width=1000, height=500, scale=1.0,
                              origin_x=0, origin_y=0, ts=time.time())
    monkeypatch.setattr(screen_feed, "latest", lambda *a: frame)
    monkeypatch.setattr(interactive, "get_current_provider", lambda: "p")
    monkeypatch.setattr(doom_grid, "grid_for", lambda p: "0-1")
    seen = []
    monkeypatch.setattr(ds, "to_screen", lambda h, x, y: seen.append((x, y)) or (int(x), int(y)))
    monkeypatch.setattr(interactive, "get_current_session", lambda: "run-g")
    doom.begin("run-g", "drive").handle = 77
    assert doom_tools.run_batch([{"do": "click", "x": 0.5, "y": 0.5}], "drive")["ok"]
    assert seen == [(500.0, 250.0)]


def test_note_and_done(monkeypatch):
    from namma_agent.core import doom_layer
    monkeypatch.setattr(doom_layer, "clear", lambda what="ink": True)
    assert doom_tools._note({"text": "  Opening   Settings "}).content == "Opening Settings"
    assert not doom_tools._note({}).ok
    assert doom_tools._done({"summary": "Dark mode is on."}).content.startswith("Dark mode is on.")


def test_doom_pictures_go_to_the_model():
    from namma_agent.core import images
    assert {"doom_look", "doom_do"} <= images.IMAGE_TOOLS
    ref = screen_feed.keep_picture(b"\xff\xd8jpeg")
    assert screen_feed.image_for(ref)["media_type"] == "image/jpeg"


def test_the_tools_register():
    reg = ToolRegistry()
    doom_tools.register(reg)
    do = reg.get("doom_do")
    assert do.destructive and do.destructive_if is doom_tools._first_risky
    assert reg.get("doom_look") and reg.get("doom_note") and reg.get("doom_done")


# ── the server ───────────────────────────────────────────────────────────────

def test_settings_routes(monkeypatch):
    from namma_agent.tests.test_voice_phase22 import _client
    c, _ = _client(monkeypatch)
    assert c.get("/api/doom/settings").json()["mode"] == "background"
    r = c.post("/api/doom/settings", json={"mode": "guide", "allow_drive": True, "grids": {"a": "pixels"}})
    assert r.json()["ok"] and r.json()["mode"] == "guide" and r.json()["allow_drive"] is True
    assert c.post("/api/doom/settings", json={"mode": "x"}).status_code == 400


def test_the_socket_starts_a_doom_session_in_its_mode(monkeypatch):
    from fastapi.testclient import TestClient

    from namma_agent.server.api import create_app
    from namma_agent.service import NammaAgentService
    monkeypatch.setattr(doom_instant, "_one", lambda a: None)
    svc = NammaAgentService(config={"persona": "core", "conversation": {}}, provider=_Prov(),
                            registry=ToolRegistry(), db=Database(":memory:"))
    svc.auto_title = lambda _sid: None
    client = TestClient(create_app(svc))
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "user_input", "text": "scroll down", "session_id": None, "client_ref": "d1",
                      "origin": "doom", "doom_mode": "guide"})
        started = None
        while True:
            m = ws.receive_json()
            if m.get("type") == "session_started":
                started = m
            if m.get("type") == "turn_result":
                break
    assert started["kind"] == "doom"
    assert doom.session_mode(svc.db, started["session_id"]) == "guide"
    assert "Guide mode never acts" in m["content"]           # the instant command honoured the mode
