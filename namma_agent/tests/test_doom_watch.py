"""Phase 26.6: the user stays in charge — the input watch, pause / Resume, stop, system events.

The real hooks never run here (conftest ``_no_user_watch``): events are fed to the watch's
handler directly, or by a stand-in watcher process speaking the same JSON lines.
"""
from __future__ import annotations

import sys
import textwrap
import threading
import time

import pytest

from namma_agent.core import desktop_screen as ds
from namma_agent.core import doom_hold, user_watch
from namma_agent.core import win_input as wi


@pytest.fixture()
def clean(monkeypatch):
    """A running agent that acted just now; no pause, no stop; pause/stop notices recorded."""
    for k, v in {"stopped_at": 0.0, "paused": False, "pause_reason": "", "stop_reason": "",
                 "paused_until": 0.0, "last_action": time.time(), "wait_released": ""}.items():
        monkeypatch.setitem(ds._state, k, v)
    monkeypatch.setattr(ds, "_busy", lambda: True)
    monkeypatch.setattr(ds, "_pause_hooks", [])
    monkeypatch.setattr(ds, "_stop_hooks", [])
    monkeypatch.setattr(ds._Border, "hide", classmethod(lambda cls: None))
    monkeypatch.setattr(user_watch._watch, "_send", lambda op: sent.append(op) or True)
    sent: list = []
    told: list = []
    ds.on_pause(lambda p, r: told.append((p, r)))
    stops: list = []
    ds.on_stop(lambda: stops.append(ds._state["stop_reason"]))
    wi.user_in.clear()
    wi.display_changed.clear()
    yield {"sent": sent, "told": told, "stops": stops}
    wi.user_in.clear()
    wi.display_changed.clear()
    user_watch._watch.esc_times = []
    user_watch._watch.key_cbs = {}


# ── the user's input pauses a running agent ──────────────────────────────────

def test_the_users_input_pauses_a_running_agent_at_once(clean):
    assert user_watch._watch.handle({"ev": "user", "kind": "click"}) is None
    assert ds.paused() and ds._state["pause_reason"] == "you clicked"
    assert clean["told"] == [(True, "you clicked")]
    assert wi.user_in.is_set()                     # the action under way stops at its next step
    user_watch._watch.handle({"ev": "user", "kind": "key"})
    assert len(clean["told"]) == 1                 # already paused: said once


def test_no_pause_when_nothing_is_running(clean, monkeypatch):
    monkeypatch.setitem(ds._state, "last_action", time.time() - ds.ACTIVE_S - 1)
    user_watch._watch.handle({"ev": "user", "kind": "move"})
    assert not ds.paused()
    monkeypatch.setitem(ds._state, "last_action", time.time())
    monkeypatch.setattr(ds, "_busy", lambda: False)  # the turn ended
    user_watch._watch.handle({"ev": "user", "kind": "move"})
    assert not ds.paused() and clean["told"] == []


def test_the_next_action_waits_for_resume(clean):
    ds.pause("you clicked")
    out = {}

    def act():
        t = time.monotonic()
        ds.check_in_charge_quiet(acting=True)
        out["waited"] = time.monotonic() - t

    th = threading.Thread(target=act)
    th.start()
    time.sleep(0.3)
    assert th.is_alive()                           # waiting, not refused
    assert ds.resume("resume")
    th.join(2)
    assert out["waited"] >= 0.25
    assert not wi.user_in.is_set()
    assert clean["sent"][-1] == {"op": "arm", "grace_ms": user_watch.RESUME_GRACE_MS}
    assert clean["told"][-1] == (False, "resume")


def test_reads_dont_wait_but_actions_do(clean):
    ds.pause("you pressed a key")
    ds.check_in_charge_quiet()                     # a look: fine
    with pytest.raises(ds.MouseMoved, match="didn't say to go on"):
        ds.wait_if_paused(timeout=0.2)             # nobody resumed: the agent stops and says so


def test_stop_and_a_new_message_end_the_wait(clean):
    ds.pause("you clicked")
    err = {}

    def act():
        try:
            ds.check_in_charge()
        except ds.ScreenError as exc:
            err["e"] = exc

    th = threading.Thread(target=act)
    th.start()
    time.sleep(0.2)
    ds.stop("stop", hooks=False)
    th.join(2)
    assert isinstance(err["e"], ds.Stopped) and "pressed Stop" in str(err["e"])
    assert clean["stops"] == []                    # hooks=False: the server stops the turn itself

    ds.clear_stop()
    ds.pause("you clicked")
    th = threading.Thread(target=act)
    th.start()
    time.sleep(0.2)
    ds.release_wait("the user sent a new message")
    th.join(2)
    assert isinstance(err["e"], ds.MouseMoved) and "new message" in str(err["e"])


def test_a_new_ask_lifts_the_stop_but_not_another_chats_pause(clean):
    ds.stop("esc twice")
    with pytest.raises(ds.Stopped, match="Esc twice"):
        ds.check_in_charge_quiet()
    ds.clear_stop(pause=False)
    ds.check_in_charge_quiet()                     # asked again: allowed
    ds.pause("you clicked")
    ds.clear_stop(pause=False)                     # a message in another chat
    assert ds.paused()
    ds.clear_stop(pause=True)                      # nothing else running: a stale pause goes
    assert not ds.paused()


def test_stop_lets_go_of_keys_clears_ink_and_disarms(clean, monkeypatch):
    from namma_agent.core import doom_layer
    cleared, released = [], []
    monkeypatch.setattr(doom_layer, "clear", lambda what="ink": cleared.append(what) or True)
    monkeypatch.setattr(wi, "release_all", lambda: released.append(1))
    ds.pause("you clicked")
    ds.stop("esc twice")
    assert cleared == ["all"] and clean["stops"] == ["esc twice"]
    assert {"op": "disarm"} in clean["sent"]
    assert not ds.paused() and clean["told"][-1] == (False, "stopped")
    if ds.IS_WIN:
        assert released


# ── Esc twice, from the hook's own event times ──────────────────────────────

def test_esc_twice_within_the_window_stops(clean):
    w = user_watch._watch
    w.handle({"ev": "esc", "t": 10_000})
    w.handle({"ev": "esc", "t": 10_000 + user_watch.ESC_WINDOW_MS + 100})   # too slow
    assert clean["stops"] == []
    w.handle({"ev": "esc", "t": 10_000 + user_watch.ESC_WINDOW_MS + 500})   # 400 ms after the last
    assert clean["stops"] == ["esc twice"]
    assert user_watch.ESC_WINDOW_MS == int(ds.ESC_WINDOW * 1000)


# ── system events ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ev,reason,words", [
    ({"ev": "session", "what": "lock"}, "lock", "locked"),
    ({"ev": "power", "what": "suspend"}, "suspend", "sleep"),
    ({"ev": "session", "what": "remote_disconnect"}, "remote_disconnect", "remote session"),
])
def test_lock_sleep_and_disconnect_stop_the_run(clean, ev, reason, words):
    user_watch._watch.handle(ev)
    assert clean["stops"] == [reason]
    with pytest.raises(ds.Stopped, match=words):
        ds.check_in_charge_quiet()
    assert words.split()[0] in ds.stop_notice(reason)


def test_a_lock_long_after_the_last_action_stops_nothing(clean, monkeypatch):
    monkeypatch.setitem(ds._state, "last_action", time.time() - ds.ACTIVE_S - 1)
    user_watch._watch.handle({"ev": "session", "what": "lock"})
    assert clean["stops"] == []


def test_a_display_change_drops_old_frames_and_marks(clean, monkeypatch):
    from namma_agent.core import screen_feed
    screen_feed._marks[1] = {"n": 1}
    ds._frames[123] = {"left": 0}
    user_watch._watch.handle({"ev": "display"})
    assert not screen_feed._marks and 123 not in ds._frames
    assert clean["stops"] == []                    # not a stop: the next action looks again
    if ds.IS_WIN:
        assert wi.display_changed.is_set()
        with pytest.raises(wi.Interrupted, match="screen layout changed"):
            wi._check_hooks()


# ── the watchdog ─────────────────────────────────────────────────────────────

def test_the_watchdog_puts_dropped_hooks_back(clean):
    w = user_watch._watch
    before = w.reinstalls
    w.handle({"ev": "tick", "idle_ms": 5000, "hook_ms": 9000, "hooked": True})    # nobody typing
    w.handle({"ev": "tick", "idle_ms": 100, "hook_ms": 600, "hooked": True})      # hooks saw it
    assert w.reinstalls == before and clean["sent"] == []
    w.handle({"ev": "tick", "idle_ms": 50, "hook_ms": 2500, "hooked": True})      # input they missed
    w.handle({"ev": "tick", "idle_ms": 9000, "hook_ms": 9000, "hooked": False})   # unhooked
    assert w.reinstalls == before + 2
    assert clean["sent"] == [{"op": "reinstall"}, {"op": "reinstall"}]


# ── the action under way stops at its next step ─────────────────────────────

@pytest.mark.skipif(not ds.IS_WIN, reason="SendInput is Windows only")
def test_moves_stop_when_the_user_takes_the_mouse_but_a_held_drag_finishes(monkeypatch):
    sent = []
    monkeypatch.setattr(wi, "_send", lambda *ev: sent.append(ev))
    monkeypatch.setattr(wi, "cursor", lambda: (0, 0))
    monkeypatch.setattr(wi, "speed", lambda: "fast")
    wi.user_in.set()
    try:
        with pytest.raises(wi.Interrupted, match="started using the computer"):
            wi.click(100, 100)
        assert sent == []                          # nothing sent: not the move, not the click
        with pytest.raises(wi.Interrupted):
            wi.Guard().check()                     # typing stops before the next character
        wi.user_in.clear()

        def take_over_after_press(*ev):
            sent.append(ev)
            if len(sent) == 2:                     # the button just went down
                wi.user_in.set()
        monkeypatch.setattr(wi, "_send", take_over_after_press)
        sent.clear()
        wi.drag(0, 0, 50, 50)                      # held: finishes its moves and lets go
        assert len(sent) >= 2 + wi.DRAG_MIN_STEPS
    finally:
        wi.user_in.clear()


def test_an_interrupted_action_pauses_with_the_hooks(clean, monkeypatch):
    monkeypatch.setattr(user_watch, "running", lambda: True)
    ds.interrupted("You moved the mouse, so I stopped. Tell me when to go on.")
    assert ds.paused() and ds._state["pause_reason"] == "you moved the mouse"
    assert ds._state["paused_until"] == 0.0        # no timer: only Resume carries on


def test_without_the_hooks_the_old_cursor_check_stays(clean, monkeypatch):
    monkeypatch.setattr(user_watch, "running", lambda: False)
    pos = {"p": (10, 10)}
    monkeypatch.setattr(ds, "cursor", lambda: pos["p"])
    ds._note_cursor()
    pos["p"] = (300, 300)
    with pytest.raises(ds.MouseMoved, match="moved the mouse"):
        ds.check_in_charge()
    monkeypatch.setattr(user_watch, "running", lambda: True)
    monkeypatch.setitem(ds._state, "paused_until", 0.0)
    ds._note_cursor()
    pos["p"] = (900, 900)
    ds.check_in_charge()                           # the hooks would have paused it if it were the user


def test_driving_arms_the_hooks_or_falls_back_to_the_esc_poll(clean, monkeypatch):
    calls = []
    monkeypatch.setattr(ds._Border, "show", classmethod(lambda cls: None))
    monkeypatch.setattr(ds._EscWatch, "ensure", classmethod(lambda cls: calls.append("poll")))
    monkeypatch.setattr(user_watch, "touch", lambda: calls.append("hooks") or True)
    ds.driving()
    monkeypatch.setattr(user_watch, "touch", lambda: calls.append("hooks") or False)
    ds.driving()
    assert calls == ["hooks", "hooks", "poll"]


# ── hold to talk during a run: the hook, not the poll ───────────────────────

def test_hold_to_talk_release_comes_from_the_hook():
    reg, published = {}, []

    def watch_keys(vks, cb):
        reg["vks"], reg["cb"] = vks, cb
        return True

    try:
        r = doom_hold.start([0x11, 0x12, 0x20], lambda t, p: published.append(p), key_down=lambda vk: True,
                            watch_keys=watch_keys)
        assert r == {"ok": True, "already": False, "via": "hook"}
        assert reg["vks"] == [0x11, 0x12, 0x20] and doom_hold.active()
        reg["cb"](0x12)                            # Alt let go
        assert published and published[0]["event"] == "key_up" and published[0]["reason"] == "released"
        assert reg["cb"] is None and not doom_hold.active()   # stopped watching
        reg["cb"] = None
    finally:
        doom_hold.cancel()


def test_hold_already_let_go_and_the_cap():
    published = []
    try:
        doom_hold.start([0x20], lambda t, p: published.append(p), key_down=lambda vk: False,
                        watch_keys=lambda vks, cb: True)
        assert published[0]["reason"] == "released"
    finally:
        doom_hold.cancel()
    hold = doom_hold.HookHold([0x20], lambda r, ms: published.append({"reason": r}),
                              watch_keys=lambda vks, cb: True, key_down=lambda vk: True, cap=0.1)
    assert hold.begin()
    time.sleep(0.3)
    assert published[-1] == {"reason": "cap"}


# ── a stand-in watcher process: start, arm, events, stop ────────────────────

FAKE = textwrap.dedent('''
    import json, sys
    print(json.dumps({"ready": True, "pid": 1}), flush=True)
    for line in sys.stdin:
        op = json.loads(line)
        if op.get("op") == "arm":
            print(json.dumps({"ev": "user", "kind": "click"}), flush=True)
        if op.get("op") == "ping":
            print(json.dumps({"ev": "tick", "idle_ms": 1, "hook_ms": 1, "hooked": True}), flush=True)
''')


def test_the_watch_process_starts_arms_and_reports(clean, tmp_path, monkeypatch):
    script = tmp_path / "fake_watch.py"
    script.write_text(FAKE, encoding="utf-8")
    w = user_watch._Watch()
    monkeypatch.setattr(user_watch, "_command", lambda: [sys.executable, str(script)])
    monkeypatch.setattr(user_watch, "_IS_WIN", True)
    monkeypatch.setattr(user_watch, "_watch", w)
    try:
        assert user_watch.touch()
        assert w.ready.wait(10) and user_watch.running()
        deadline = time.time() + 5
        while not ds.paused() and time.time() < deadline:
            time.sleep(0.05)
        assert ds.paused()                         # arm → the fake reports a click → paused
        w._send({"op": "ping"})
        deadline = time.time() + 5
        while not w.last_tick and time.time() < deadline:
            time.sleep(0.05)
        assert w.last_tick["hooked"] is True and user_watch.stats()["events"] >= 2
    finally:
        user_watch.stop()
    assert not user_watch.running()


def test_a_watch_that_cant_start_falls_back(clean, monkeypatch):
    w = user_watch._Watch()
    monkeypatch.setattr(user_watch, "_command", lambda: [sys.executable, "-c", "print('{\"ready\": false, \"error\": \"no hooks\"}')"])
    monkeypatch.setattr(user_watch, "_IS_WIN", True)
    monkeypatch.setattr(user_watch, "_watch", w)
    assert user_watch.touch()                      # starting (in the background)
    deadline = time.time() + 10
    while w.starting and time.time() < deadline:
        time.sleep(0.05)
    assert not user_watch.running() and "no hooks" in w.last_error
    assert not user_watch.touch()                  # within RETRY_AFTER: the Esc poll instead
    assert not user_watch.available()


# ── the server ───────────────────────────────────────────────────────────────

def test_resume_route_and_watch_status(clean, monkeypatch):
    from namma_agent.tests.test_voice_phase22 import _client
    c, _ = _client(monkeypatch)
    ds.pause("you clicked")
    assert c.get("/api/doom/watch").json()["paused"] is True
    assert c.post("/api/doom/resume").json() == {"ok": True, "resumed": True}
    assert c.post("/api/doom/resume").json() == {"ok": True, "resumed": False}


def test_the_server_publishes_pauses(clean, monkeypatch):
    from namma_agent.tests.test_voice_phase22 import _client
    c, _ = _client(monkeypatch)
    app = c.app
    seen = []
    log = app.state.event_log if hasattr(app.state, "event_log") else None
    if log is not None:
        orig = log.publish
        monkeypatch.setattr(log, "publish", lambda item: seen.append(item) or orig(item))
    ds.pause("you pressed a key")
    if log is not None:
        assert {"type": "doom_pause", "session_id": None, "paused": True, "reason": "you pressed a key"} in \
            [{k: v for k, v in e.items() if k != "seq"} for e in seen]
        assert any(e.get("type") == "notice" and "Resume" in e.get("text", "") for e in seen)


def test_the_socket_resumes_and_stop_ends_the_desktop_side(clean):
    """doom_resume over /ws resumes; Stop during a turn that was driving stops the desktop side
    too (and a new ask afterwards lifts the hold)."""
    from fastapi.testclient import TestClient

    from namma_agent.core.memory import Database
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.server.api import create_app
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_stop_turn import _SlowProvider

    svc = NammaAgentService(config={"persona": "core", "conversation": {}},
                            provider=_SlowProvider(seconds=0.8), registry=ToolRegistry(),
                            db=Database(":memory:"))
    svc.auto_title = lambda _sid: None
    sid = svc.db.create_session()
    client = TestClient(create_app(svc))
    with client.websocket_connect("/ws") as ws:
        ds.pause("you clicked")
        ws.send_json({"type": "doom_resume"})
        deadline = time.monotonic() + 5
        while ds.paused() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not ds.paused()

        ws.send_json({"type": "user_input", "text": "first", "session_id": sid})
        while ws.receive_json().get("type") != "session_started":
            pass
        ds._state["last_action"] = time.time()          # the turn was using the computer
        ws.send_json({"type": "stop", "session_id": sid})
        while ws.receive_json().get("type") != "turn_result":
            pass
        assert ds._state["stop_reason"] == "stop"
        with pytest.raises(ds.Stopped, match="pressed Stop"):
            ds.check_in_charge_quiet()
        ws.send_json({"type": "user_input", "text": "again", "session_id": sid})
        while ws.receive_json().get("type") != "turn_result":
            pass
        ds.check_in_charge_quiet()                     # a new ask lifted the hold
