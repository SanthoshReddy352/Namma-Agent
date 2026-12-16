"""BUG-38 / BUG-39 (owner report 2026-12-16, "add a KFC item to my Swiggy cart").

BUG-38: the agent's browser quietly fell back to a blank, hidden Chromium when its
usual profile was held by a second agent on the same computer, so it "wasn't signed
in". BUG-39: the agent opened the site in the user's own browser (`open_app`), asked
them to do the task there, and pasted whole page reads into its replies.
"""
from __future__ import annotations

import os

import pytest

from namma_agent.core.agent import Agent
from namma_agent.core.browser_controller import BrowserController
from namma_agent.core.memory import Database
from namma_agent.core.persona import load_persona
from namma_agent.core.providers.base import LLMResponse, Provider, ToolCall
from namma_agent.core.tools import ToolRegistry, ToolResult

PAGE = "Order Food Online | Swiggy\nURL: https://www.swiggy.com/\n\nSearch for restaurant, item or more"


class OneToolThenAnswer(Provider):
    name = "scripted"

    def __init__(self, tool: str):
        super().__init__(model="m")
        self.tool, self.n = tool, 0

    def is_available(self):
        return True

    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        self.n += 1
        if self.n == 1:
            return LLMResponse(content="", tool_calls=[ToolCall(id="a", name=self.tool, args={})])
        if on_token:
            on_token("Added a Zinger burger to your cart.")
        return LLMResponse(content="Added a Zinger burger to your cart.")


def _turn(tool: str, result: ToolResult) -> str:
    reg = ToolRegistry()
    reg.register(tool, "t", {"type": "object", "properties": {}}, lambda a: result)
    agent = Agent(OneToolThenAnswer(tool), reg, Database(":memory:"), load_persona())
    return agent.process_turn("add a KFC item to my cart", on_token=lambda t: None).content


# ── BUG-39: tool output is never pasted into the answer ─────────────────────

def test_a_page_read_is_not_pasted_into_the_reply():
    out = _turn("browser_read", ToolResult(ok=True, content=PAGE, data={"url": "https://www.swiggy.com/"}))
    assert out == "Added a Zinger burger to your cart."


def test_the_apps_own_pictures_still_show_in_the_reply():
    md = "![Order flow](/api/media/diagrams/flow.png)"
    out = _turn("render_diagram", ToolResult(ok=True, content=md, data={"url": "/api/media/diagrams/flow.png",
                                                                       "kind": "diagram"}))
    assert "/api/media/diagrams/flow.png" in out and "Zinger" in out


def test_the_agent_is_told_to_work_in_its_own_browser_and_hand_over_for_sign_ins():
    from namma_agent.core.persona import _AGENT_PREAMBLE
    from namma_agent.tools import apps
    assert "browser_goto" in _AGENT_PREAMBLE and "browser_hand_over" in _AGENT_PREAMBLE
    assert "never open a site that way for a task" in _AGENT_PREAMBLE
    assert "Don't change the account's address" in _AGENT_PREAMBLE
    reg = ToolRegistry()
    apps.register(reg)
    desc = next(d["description"] for d in reg.definitions() if d["name"] == "open_app")
    assert "browser_goto" in desc and "can't read or drive" in desc


def test_page_reads_leave_out_controls_that_cannot_be_used():
    from namma_agent.tools.browser import _field_lines
    fields = [{"tag": "input", "type": "text", "label": "location", "selector": "#location"},
              *({"tag": "button", "type": "submit", "label": "", "selector": ""} for _ in range(40)),
              {"tag": "button", "type": "submit", "label": "Search", "selector": ""}]
    lines = _field_lines(fields)
    assert lines == ["- input[text] 'location' selector=#location",
                     "- button[submit] 'Search' click by its text"]
    many = _field_lines([{"tag": "a", "label": f"x{i}", "selector": f"#x{i}"} for i in range(50)], limit=40)
    assert len(many) == 41 and many[-1] == "- …and 10 more"


# ── BUG-38: a busy profile is said out loud, and left once it is free ────────

class _Ctx:
    pages = []

    def new_page(self):
        return object()


class _Chromium:
    def __init__(self):
        self.launched = []

    def launch_persistent_context(self, user_data_dir, **kw):
        self.launched.append(user_data_dir)
        return _Ctx()


class _PW:
    def __init__(self):
        self.chromium = _Chromium()


def _ctrl(tmp_path, monkeypatch, busy: bool) -> BrowserController:
    c = BrowserController(profile_dir=str(tmp_path / "browser-profile"), preferred="chromium")
    monkeypatch.setattr(c, "_resolve_browser", lambda: "chromium")
    monkeypatch.setattr(c, "_resolve_executable", lambda b: None)
    monkeypatch.setattr(BrowserController, "profile_in_use", staticmethod(lambda d: busy))
    return c


def test_a_profile_held_by_another_agent_gives_a_clear_note(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch, busy=True)
    pw = _PW()
    c._launch_context(pw)
    assert pw.chromium.launched == [str(tmp_path / "browser-profile-bundled")]
    assert c.active_browser == "chromium(bundled)"
    assert "already open in another program" in c.fallback_note and "without your sign-ins" in c.fallback_note


def test_a_free_profile_is_used_and_has_no_note(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch, busy=False)
    pw = _PW()
    c._launch_context(pw)
    assert pw.chromium.launched == [str(tmp_path / "browser-profile-chromium")]
    assert c.fallback_note == ""


def test_a_failed_launch_says_why_it_is_blank(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch, busy=False)
    pw = _PW()
    real = pw.chromium.launch_persistent_context

    def launch(user_data_dir, **kw):
        if user_data_dir.endswith("-chromium"):
            raise RuntimeError("Target page, context or browser has been closed\nlong call log")
        return real(user_data_dir, **kw)
    pw.chromium.launch_persistent_context = launch
    c._launch_context(pw)
    assert "didn't start (Target page, context or browser has been closed)" in c.fallback_note


@pytest.mark.skipif(os.name == "nt", reason="the POSIX lock is a symlink")
def test_posix_lock_follows_the_holders_pid(tmp_path):
    os.symlink(f"host-{os.getpid()}", tmp_path / "SingletonLock")
    assert BrowserController.profile_in_use(tmp_path) is True
    (tmp_path / "SingletonLock").unlink()
    os.symlink("host-999999999", tmp_path / "SingletonLock")
    assert BrowserController.profile_in_use(tmp_path) is False


def test_no_lock_means_free(tmp_path):
    assert BrowserController.profile_in_use(tmp_path) is False
    assert BrowserController.profile_in_use(tmp_path / "missing") is False


def test_the_tools_pass_the_note_on_and_go_back_once_the_profile_is_free(monkeypatch):
    from namma_agent.tools import browser

    class Fake:
        cdp_url = ""
        user_control = False

        def __init__(self, note, busy):
            self.fallback_note, self.busy, self.closed = note, busy, False

        def profile_busy(self):
            return self.busy

        def close(self):
            self.closed = True

    old = Fake("this is a blank built-in browser", busy=True)
    monkeypatch.setattr(browser, "_controller", old)
    monkeypatch.setattr(browser, "cloud_cdp_url", lambda config=None: "")
    assert "NOTE (tell the user): this is a blank built-in browser" in browser._fallback_note()
    assert browser._get_controller() is old            # still busy: keep the stand-in
    old.busy = False
    made = []

    class New(Fake):
        def __init__(self, **kw):
            super().__init__("", False)
            made.append(kw)
    monkeypatch.setattr("namma_agent.core.browser_controller.BrowserController", New)
    monkeypatch.setattr("namma_agent.core.cloud_browser.get_live", lambda: type("L", (), {"attach": lambda s, c: None})())
    fresh = browser._get_controller()
    assert old.closed and fresh is not old and made and browser._fallback_note() == ""


# ── Settings → Browser: open a site in the agent's browser to sign in ───────

def test_the_open_route_starts_the_agents_browser(tmp_path, monkeypatch):
    from namma_agent.core.devices import DeviceStore
    from namma_agent.tests.test_gateway import _client
    from namma_agent.tools import browser

    opened = []

    class Ctrl:
        fallback_note = ""

        def open_url(self, url):
            opened.append(url)
            return {"url": url, "title": "Swiggy"}
    monkeypatch.setattr(browser, "_engine", lambda: "playwright")
    monkeypatch.setattr(browser, "_get_controller", lambda: Ctrl())
    client, _svc = _client(DeviceStore(tmp_path / "d.sqlite3"), monkeypatch)
    r = client.post("/api/browser/open", json={"url": "swiggy.com"}).json()
    assert r["ok"] and r["url"] == "https://swiggy.com" and opened == ["https://swiggy.com"]
    assert client.post("/api/browser/open", json={"url": "javascript:alert(1)"}).status_code == 400
    monkeypatch.setattr(browser, "_engine", lambda: "webbrowser")
    assert client.post("/api/browser/open", json={"url": "swiggy.com"}).status_code == 409
