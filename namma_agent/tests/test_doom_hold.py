"""Phase 26.1: Doom's hold-to-talk release watcher (mocked GetAsyncKeyState, fake clock)."""
from __future__ import annotations

import pytest

from namma_agent.core import doom_hold

CTRL, ALT, SPACE = 0x11, 0x12, 0x20


class FakeKeys:
    """Key state over a fake clock: ``ups`` maps a virtual key to when it goes up."""

    def __init__(self, ups: dict[int, float] | None = None):
        self.t = 0.0
        self.ups = ups or {}
        self.reads = 0

    def clock(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s

    def key_down(self, vk: int) -> bool:
        self.reads += 1
        up = self.ups.get(vk)
        return up is None or self.t < up


def run(keys: FakeKeys, **kw):
    seen = []
    w = doom_hold.HoldWatcher([CTRL, ALT, SPACE], lambda reason, ms: seen.append((reason, ms)),
                              key_down=keys.key_down, clock=keys.clock, sleep=keys.sleep, **kw)
    return w.run(), seen


@pytest.fixture(autouse=True)
def _no_active_watch():
    doom_hold.cancel()
    yield
    doom_hold.cancel()


def test_release_of_the_key_is_reported_within_one_poll():
    reason, seen = run(FakeKeys({SPACE: 1.2}))
    assert reason == "released"
    assert seen[0][0] == "released"
    assert 1200 <= seen[0][1] <= 1200 + 16


def test_releasing_a_modifier_first_counts_as_release():
    reason, seen = run(FakeKeys({ALT: 0.8, SPACE: 2.0}))
    assert reason == "released"
    assert seen[0][1] < 820


def test_a_tap_is_reported_short_so_the_shell_opens_typing():
    _, seen = run(FakeKeys({SPACE: 0.1}))
    assert seen[0][1] < 300


def test_held_for_a_minute_hits_the_cap():
    reason, seen = run(FakeKeys())
    assert reason == "cap"
    assert seen == [("cap", 60000)] or (seen[0][0] == "cap" and 60000 <= seen[0][1] <= 60016)


def test_the_watcher_stops_at_65_s_whatever_happens():
    # A stalled thread: each poll takes 70 s, so the first check after start is past the limit.
    keys = FakeKeys()
    seen = []
    w = doom_hold.HoldWatcher([CTRL], lambda r, ms: seen.append(r), key_down=keys.key_down,
                              clock=keys.clock, sleep=lambda s: setattr(keys, "t", keys.t + 70), cap=1e9)
    assert w.run() == "watch-stop"
    assert seen == ["watch-stop"]


def test_a_failing_key_read_ends_the_hold_instead_of_hanging():
    def broken(vk):
        raise OSError("no desktop")
    seen = []
    w = doom_hold.HoldWatcher([CTRL], lambda r, ms: seen.append(r), key_down=broken,
                              clock=lambda: 0.0, sleep=lambda s: None)
    assert w.run() == "released"
    assert seen == ["released"]


def test_cancel_reports_nothing():
    keys = FakeKeys()
    seen = []
    w = doom_hold.HoldWatcher([CTRL], lambda r, ms: seen.append(r), key_down=keys.key_down,
                              clock=keys.clock, sleep=keys.sleep)
    w.cancel()
    assert w.run() == "cancelled"
    assert seen == []


def test_start_publishes_key_up_and_ignores_repeats_while_held():
    published = []
    keys = FakeKeys({SPACE: 0.5})
    # A repeat arriving while a watch runs is a no-op.
    doom_hold._active = object()  # type: ignore[assignment]
    assert doom_hold.start([CTRL, ALT, SPACE], lambda t, p: published.append((t, p)),
                           key_down=keys.key_down) == {"ok": True, "already": True}
    doom_hold._active = None
    r = doom_hold.start([CTRL, ALT, SPACE], lambda t, p: published.append((t, p)), key_down=keys.key_down,
                        clock=keys.clock, sleep=keys.sleep, background=False)
    assert r == {"ok": True, "already": False, "via": "poll"}
    assert published[0][0] == "desktop_doom"
    assert published[0][1]["event"] == "key_up"
    assert published[0][1]["reason"] == "released"
    assert not doom_hold.active()


@pytest.mark.parametrize("vks", [[], [0], [256], ["a"], [True], list(range(1, 8)), "17"])
def test_bad_chords_are_refused(vks):
    r = doom_hold.start(vks, lambda t, p: None, key_down=lambda vk: True, background=False)
    assert r["ok"] is False


def test_polls_every_15_ms():
    keys = FakeKeys({SPACE: 0.15})
    run(keys)
    assert 9 * 3 <= keys.reads <= 12 * 3


def test_keyboard_layout_is_windows_only(monkeypatch):
    monkeypatch.setattr(doom_hold, "IS_WIN", False)
    assert doom_hold.keyboard_layout()["ok"] is False
    assert doom_hold.start([CTRL], lambda t, p: None)["ok"] is False


def test_api_routes(monkeypatch):
    from namma_agent.core import desktop
    from namma_agent.tests.test_voice_phase22 import _client
    c, _ = _client(monkeypatch)
    started = {}

    def fake_start(vks, publish):
        started["vks"] = vks
        started["publish"] = publish
        return {"ok": True, "already": False}
    monkeypatch.setattr(doom_hold, "start", fake_start)
    monkeypatch.setattr(doom_hold, "keyboard_layout", lambda: {"ok": True, "has_altgr": False})
    assert c.post("/api/doom/hold", json={"vks": [CTRL, ALT, SPACE]}).json() == {"ok": True, "already": False}
    assert started["vks"] == [CTRL, ALT, SPACE] and started["publish"] is desktop.publish
    assert c.post("/api/doom/hold", json={"cancel": True}).json() == {"ok": True, "cancelled": False}
    assert c.get("/api/doom/keyboard").json() == {"ok": True, "has_altgr": False}
