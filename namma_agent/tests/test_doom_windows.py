"""Phase 26.13: Windows specifics — the build (2004+ to leave windows out of captures), Windows on
ARM, refusing over an exclusive full-screen game, and the admin-window limit being stated."""
from __future__ import annotations

import os

import pytest

from namma_agent.core import doom, doom_check, doom_safety
from namma_agent.core.memory import Database


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    doom._cfg_cache["at"] = 0.0
    doom._runs.clear()
    monkeypatch.setattr(doom_safety, "secure_prompt", lambda: "")
    yield
    doom._runs.clear()


@pytest.mark.parametrize("build, arm, status, words", [
    (26300, False, "ok", "Windows build 26300 (Windows 11)."),
    (19045, False, "ok", "Windows build 19045."),
    (18363, False, "warn", "hidden for a moment at each picture"),
    (26100, True, "warn", "Windows on ARM"),
    (17134, False, "fail", "older than Doom supports"),
    (0, False, "fail", "Couldn't read"),
])
def test_the_platform_part(monkeypatch, build, arm, status, words):
    monkeypatch.setattr(doom_safety, "windows_build", lambda: build)
    monkeypatch.setattr(doom_safety, "native_arm", lambda: arm)
    r = doom_check.check_platform()
    assert r["status"] == status and words in r["detail"]
    if build and build < doom_safety.MIN_EXCLUDE_BUILD:
        assert r["fix"]


def test_a_warning_isn_t_a_failure(monkeypatch):
    monkeypatch.setattr(doom_check, "_IS_WIN", True)
    monkeypatch.setattr(doom_check, "check_platform", lambda: doom_check._res("platform", "warn", "old"))
    out = doom_check.run(["platform"])
    assert out[0]["status"] == "warn"


@pytest.mark.skipif(os.name != "nt", reason="reads this PC's Windows")
def test_this_pc_s_windows_is_read():
    assert doom_safety.windows_build() >= 17763
    assert isinstance(doom_safety.native_arm(), bool)
    assert doom_safety.notification_state() in range(0, 8)


def test_only_an_exclusive_full_screen_app_is_refused(monkeypatch):
    for state, refused in ((3, True), (2, False), (4, False), (5, False), (0, False)):
        monkeypatch.setattr(doom_safety, "notification_state", lambda s=state: s)
        assert bool(doom_safety.fullscreen_refused()) is refused, state
    monkeypatch.setattr(doom_safety, "_IS_WIN", False)
    monkeypatch.undo()


def test_a_look_and_a_batch_refuse_over_a_full_screen_game(monkeypatch):
    from namma_agent.tools import doom as dt
    monkeypatch.setattr(doom_safety, "notification_state", lambda: 3)
    monkeypatch.setattr(dt, "_hands", lambda: None)
    called = []
    monkeypatch.setattr(dt, "run_batch", lambda steps, mode: called.append(steps) or {})
    monkeypatch.setattr(dt, "_tdc", lambda: called.append("look") or None)
    look = dt._look_tool({})
    assert not look.ok and "full-screen" in look.error
    out = dt.do_here([{"do": "click", "mark": 1}], "background")
    assert not out.ok and "windowed" in out.error and not called


def test_a_run_doesn_t_start_over_a_full_screen_game(monkeypatch):
    monkeypatch.setattr(doom_safety, "notification_state", lambda: 3)
    db = Database(":memory:")
    sid = doom.new_session(db, "background")
    started = []
    monkeypatch.setattr(doom, "begin", lambda *a: started.append(a))
    res = doom.before_turn(db, "open settings and turn on dark mode", sid, provider=None)
    assert res is not None and "full-screen" in res.content and not started


def test_the_front_route_on_the_engine_and_the_hands(monkeypatch):
    from fastapi.testclient import TestClient

    from namma_agent.core.providers.base import Provider
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.server.api import create_app
    from namma_agent.server.hands_app import create_hands_app
    from namma_agent.service import NammaAgentService

    class P(Provider):
        name = "anthropic"

        def is_available(self):
            return True

        def generate(self, *a, **k):
            raise AssertionError("no model call")
    monkeypatch.setattr(doom_safety, "notification_state", lambda: 3)
    svc = NammaAgentService(config={"persona": "core", "conversation": {}}, provider=P(model="m"),
                            registry=ToolRegistry(), db=Database(":memory:"))
    assert TestClient(create_app(svc)).get("/api/doom/front").json() == {"exclusive_fullscreen": True}
    hands = TestClient(create_hands_app("k", None))
    assert hands.get("/api/doom/front").status_code == 401
    monkeypatch.setattr(doom_safety, "notification_state", lambda: 2)
    assert hands.get("/api/doom/front", headers={"X-Namma-Token": "k"}).json() == {"exclusive_fullscreen": False}


def test_admin_windows_are_refused_with_a_reason():
    """The elevated-window limit (UIPI) is checked before input and said plainly."""
    from namma_agent.core import win_input
    assert win_input.uipi_blocked(0x3000, 0x2000) and not win_input.uipi_blocked(0x2000, 0x2000)
    assert "administrator" in win_input.ADMIN_MESSAGE


# ── 26.14: a point outside the learned grid (found live) ─────────────────────

def test_a_point_outside_the_learned_grid_is_read_in_the_one_it_must_be():
    from namma_agent.core import doom_grid
    assert doom_grid.place(0.5, 0.25, "0-1", 1366, 768) == (683.0, 192.0)
    assert doom_grid.place(603, 442, "0-1", 1366, 768) == (603, 442)              # pixels, not ×1366
    assert doom_grid.place(900, 900, "0-1", 800, 600) == (720.0, 540.0)           # too big for pixels: 0-1000
    assert doom_grid.place(0.5, 0.5, "0-1000", 1000, 500) == (500.0, 250.0)       # fractions sent as 0-1000
    assert doom_grid.place(500, 500, "0-1000", 1000, 500) == (500.0, 250.0)
    assert doom_grid.place(120, 80, "pixels", 1366, 768) == (120, 80)
