"""Doom 26.5: hands — the native UI Automation worker and Windows input v2.

Everything here is offline: user32 is a fake (tests that need the real ctypes structures run on
Windows only) and the worker is a small Python stand-in for the PowerShell one."""
from __future__ import annotations

import json
import os
import sys
import time

import pytest

from namma_agent.core import desktop_control as dc
from namma_agent.core import desktop_screen as ds
from namma_agent.core import uia_native as un
from namma_agent.core import win_input as wi
from namma_agent.core.tools import ToolRegistry

WIN = os.name == "nt"
win_only = pytest.mark.skipif(not WIN, reason="SendInput structures exist on Windows only")


# ── pure maths and rules (every OS) ───────────────────────────────────────────

def test_absolute_coordinates_cover_a_monitor_left_of_the_primary():
    # Two 1920-wide monitors, the second to the left: the virtual desktop starts at x = -1920.
    vx, vy, vw, vh = -1920, 0, 3840, 1080
    assert wi.normalize(-1920, 0, vx, vy, vw, vh) == (0, 0)
    assert wi.normalize(1919, 1079, vx, vy, vw, vh) == (65535, 65535)
    nx, _ = wi.normalize(0, 540, vx, vy, vw, vh)        # the primary's left edge: the middle
    assert abs(nx - 32776) <= 1
    # Round trip: every pixel maps back to itself.
    for x in (-1920, -1000, -1, 0, 1, 960, 1919):
        nx, _ = wi.normalize(x, 0, vx, vy, vw, vh)
        assert round(vx + nx * (vw - 1) / 65535) == x
    with pytest.raises(wi.InputError):
        wi.normalize(0, 0, 0, 0, 0, 0)


def test_paths_have_the_speeds_event_counts_and_land_exactly():
    for name, (n, secs) in wi.SPEEDS.items():
        pts = wi.path((10, 10), (500, 300), name)
        assert len(pts) == n and pts[-1] == (500, 300)
        assert wi.glide_ms(name) == round(secs * 1000)
    assert [len(wi.path((0, 0), (9, 9), s)) for s in ("deliberate", "balanced", "fast")] == [24, 12, 1]
    assert len(wi.path((0, 0), (9, 9), "fast", min_steps=wi.DRAG_MIN_STEPS)) == 12     # a drag moves all the way
    xs = [p[0] for p in wi.path((0, 0), (1000, 0), "deliberate")]
    assert xs == sorted(xs)                                            # never goes back
    steps = [b - a for a, b in zip([0, *xs], xs)]
    assert steps[0] < steps[len(steps) // 2] and steps[-1] < steps[len(steps) // 2]     # eased: slow-fast-slow


def test_key_rules_block_some_chords_and_ask_for_others():
    assert wi.key_rule("win+l")[0] == "block"
    assert wi.key_rule("Win + X")[0] == "block"
    assert wi.key_rule("ctrl+alt+del")[0] == "block"
    assert wi.key_rule("ctrl+shift+esc")[0] == "block"
    assert wi.key_rule("shift+ctrl+escape")[0] == "block"        # order and aliases don't matter
    assert wi.key_rule("win+tab")[0] == "block"                  # Win only with a letter or digit
    for spec in ("alt+f4", "ctrl+w", "ctrl+q", "win+r", "ctrl+shift+w"):
        assert wi.key_rule(spec)[0] == "confirm", spec
    for spec in ("win", "win+e", "win+1", "ctrl+s", "enter", "ctrl+a", "f5"):
        assert wi.key_rule(spec)[0] == "ok", spec
    assert wi.key_rule("alt+f4", desktop_front=True)[0] == "block"     # the shut-down dialog
    assert wi.key_rule("enter", messaging_text=True)[0] == "confirm"
    with pytest.raises(wi.InputError):
        wi.parse_chord("hyper+k")
    with pytest.raises(wi.InputError):
        wi.parse_chord("ctrl+ctrl+k")


def test_typing_limits_and_utf16_units():
    wi.check_type_length("x" * wi.MAX_TYPE)
    with pytest.raises(wi.InputError, match="Split it"):
        wi.check_type_length("x" * (wi.MAX_TYPE + 1))
    assert wi.utf16_units("a₹") == [0x61, 0x20B9]
    assert wi.utf16_units("😀") == [0xD83D, 0xDE00]              # two units: one character


def test_an_admin_window_is_reported_not_silently_failed(monkeypatch):
    assert wi.uipi_blocked(0x3000, 0x2000) and not wi.uipi_blocked(0x2000, 0x2000)
    assert not wi.uipi_blocked(-1, 0x2000)                       # unknown: don't block
    monkeypatch.setattr(wi, "IS_WIN", True)
    monkeypatch.setattr(wi, "root_of", lambda h: h)
    monkeypatch.setattr(wi, "pid_of", lambda h: 42)
    monkeypatch.setattr(wi, "integrity", lambda pid=0: 0x3000 if pid else 0x2000)
    with pytest.raises(wi.InputError, match="runs as administrator"):
        wi.check_uipi(7)


def test_the_action_speed_comes_from_config(monkeypatch, _isolated_user_config):
    _isolated_user_config.write_text("doom:\n  action_speed: Deliberate\n", encoding="utf-8")
    monkeypatch.setitem(wi._speed_cache, "at", 0.0)
    assert wi.speed() == "deliberate" and wi.glide_ms() == 450
    _isolated_user_config.write_text("doom:\n  action_speed: warp\n", encoding="utf-8")
    monkeypatch.setitem(wi._speed_cache, "at", 0.0)
    assert wi.speed() == "balanced"


# ── SendInput with a fake user32 (Windows) ────────────────────────────────────

class FakeUser32:
    def __init__(self, vx=-1920, vy=0, vw=3840, vh=1080):
        self.calls: list[list] = []
        self.pos = (100, 100)
        self.fg = 500
        self.down: set = set()
        self.metrics = {76: vx, 77: vy, 78: vw, 79: vh}

    def SendInput(self, n, arr, size):
        batch = []
        for i in range(n):
            e = arr[i]
            if e.type == 0:
                mi = e.u.mi
                batch.append(("mouse", mi.dwFlags, mi.dx, mi.dy, mi.mouseData, mi.dwExtraInfo))
                if mi.dwFlags & 0x8000:
                    vx, vy, vw, vh = (self.metrics[k] for k in (76, 77, 78, 79))
                    self.pos = (round(vx + mi.dx * (vw - 1) / 65535), round(vy + mi.dy * (vh - 1) / 65535))
            else:
                ki = e.u.ki
                batch.append(("key", ki.wVk, ki.wScan, ki.dwFlags, ki.dwExtraInfo))
        self.calls.append(batch)
        return n

    def GetSystemMetrics(self, i):
        return self.metrics[i]

    def GetCursorPos(self, ref):
        ref._obj.x, ref._obj.y = self.pos
        return 1

    def GetAsyncKeyState(self, vk):
        return 0x8000 if vk in self.down else 0

    def GetForegroundWindow(self):
        return self.fg

    def GetAncestor(self, h, flag):
        return getattr(h, "value", h)

    def SetThreadDpiAwarenessContext(self, ctx):
        return 0


@pytest.fixture
def user32(monkeypatch):
    fake = FakeUser32()
    monkeypatch.setattr(wi, "_user32", fake, raising=False)
    monkeypatch.setattr(wi.time, "sleep", lambda s: None)
    monkeypatch.setattr(wi, "_held", set())
    return fake


@win_only
def test_every_injected_event_carries_the_tag(user32):
    wi.move(-1500, 300, "balanced")
    wi.click(200, 200, "right", name="fast")
    wi.drag(0, 0, 50, 50, name="fast")
    wi.scroll(10, 10, -2, horizontal=True, name="fast")
    wi.press("ctrl+shift+s")
    wi.type_text("hi", gap=0)
    events = [e for batch in user32.calls for e in batch]
    assert events and all(e[-1] == wi.TAG == 0x4E414D41 for e in events)


@win_only
def test_moves_are_absolute_over_the_virtual_desktop_at_the_speed(user32):
    wi.move(-1500, 300, "balanced")
    moves = [e for b in user32.calls for e in b if e[0] == "mouse"]
    assert len(moves) == 12
    assert all(e[1] == 0x0001 | 0x8000 | 0x4000 for e in moves)           # MOVE | ABSOLUTE | VIRTUALDESK
    assert user32.pos == (-1500, 300)                                      # left of the primary
    user32.calls.clear()
    wi.move(500, 500, "fast")
    assert len(user32.calls) == 1 and user32.pos == (500, 500)
    user32.calls.clear()
    wi.drag(0, 0, 300, 0, name="fast")
    flat = [e for b in user32.calls for e in b]
    downs = [i for i, e in enumerate(flat) if e[1] == 0x0002]
    ups = [i for i, e in enumerate(flat) if e[1] == 0x0004]
    between = [e for e in flat[downs[0]:ups[0]] if e[1] & 0x0001]
    assert len(between) >= wi.DRAG_MIN_STEPS and user32.pos == (300, 0)


@win_only
def test_typing_is_one_character_per_call_with_enter_and_tab(user32):
    assert wi.type_text("ab\n\t😀", gap=0) == 5
    sizes = [len(b) for b in user32.calls]
    assert sizes == [2, 2, 2, 2, 4]                       # the emoji is two UTF-16 units, one call
    enter, tab = user32.calls[2], user32.calls[3]
    assert enter[0][1] == 0x0D and tab[0][1] == 0x09
    assert user32.calls[0][0][2] == ord("a") and user32.calls[0][0][3] & 0x0004     # KEYEVENTF_UNICODE


@win_only
def test_typing_stops_when_the_user_steps_in(user32):
    user32.down = {0x11}                                   # Ctrl already held (the Doom chord): ignored
    seen = []

    def press_a_key(n):
        seen.append(n)
        if n == 3:
            user32.down.add(0x41)                          # the user presses A
    with pytest.raises(wi.Interrupted, match="pressed a key"):
        wi.type_text("abcdefgh", gap=0, on_progress=press_a_key)
    assert seen[-1] == 3

    user32.down = set()
    user32.calls.clear()
    with pytest.raises(wi.Interrupted, match="Another window"):
        wi.type_text("abcdef", target_root=500, gap=0,
                     on_progress=lambda n: setattr(user32, "fg", 999) if n == 2 else None)
    user32.fg = 500
    with pytest.raises(wi.Interrupted, match="moved the mouse"):
        wi.type_text("abcdef", gap=0, on_progress=lambda n: setattr(user32, "pos", (400, 400)) if n == 1 else None)


@win_only
def test_refused_keys_never_reach_windows(user32):
    for spec in ("win+l", "ctrl+alt+delete", "win+x"):
        with pytest.raises(wi.InputError):
            wi.press(spec)
    wi.hold("win")
    with pytest.raises(wi.InputError, match="locks"):
        wi.press("l")                                       # a held Win + l is still Win+L
    with pytest.raises(wi.InputError, match="locks"):
        wi.hold("l")
    with pytest.raises(wi.InputError, match="release it"):
        wi.type_text("hi", gap=0)
    assert wi.release() == ["win"] and not wi._held
    keys = [e for b in user32.calls for e in b if e[0] == "key"]
    assert [k[1] for k in keys] == [0x5B, 0x5B]             # only Win down, then up: nothing else sent


def test_focus_tries_each_way_and_reports_failure(monkeypatch):
    calls = []
    monkeypatch.setattr(wi, "root_of", lambda h: h)
    monkeypatch.setattr(wi, "foreground", lambda: 1)       # someone else stays in front
    monkeypatch.setattr(wi.time, "sleep", lambda s: None)

    class U:
        def SetForegroundWindow(self, h): calls.append("set_foreground")
        def IsIconic(self, h): return False
        def ShowWindow(self, h, cmd): calls.append(f"show{cmd}")
    monkeypatch.setattr(wi, "_user32", U(), raising=False)
    monkeypatch.setattr(wi, "wintypes", type("W", (), {"HWND": staticmethod(lambda h: h)}), raising=False)
    monkeypatch.setattr(un, "call", lambda op, **k: calls.append(f"uia_{op}") or {"ok": True})
    wi.focus_stats.clear()
    with pytest.raises(wi.InputError, match="click it once"):
        wi.bring_to_front(77)
    assert calls[0] == "uia_focus" and "set_foreground" in calls and "show6" in calls and "show9" in calls
    assert set(wi.focus_stats) == {"uia_setfocus", "set_foreground", "minimise_restore"}
    assert all(v == [1, 0] for v in wi.focus_stats.values())
    # The first way that works wins, and it's reported.
    state = {"n": 0}
    monkeypatch.setattr(un, "call", lambda op, **k: state.update(n=1) or {"ok": True})
    monkeypatch.setattr(wi, "foreground", lambda: 77 if state["n"] else 1)
    assert wi.bring_to_front(77) == "uia_setfocus"


# ── the worker process: protocol, restart, timeout ────────────────────────────

FAKE_WORKER = r"""
import json, sys, time
print("Windows PowerShell banner noise", flush=True)
mode = sys.argv[1] if len(sys.argv) > 1 else ""
if mode == "fatal":
    print(json.dumps({"ok": False, "fatal": True, "error": "csc failed"}), flush=True); sys.exit(1)
print(json.dumps({"ok": True, "ready": True, "pid": 1}), flush=True)
for line in sys.stdin:
    r = json.loads(line)
    if r["op"] == "crash":
        sys.exit(3)
    if r["op"] == "hang":
        time.sleep(30)
        continue
    print(json.dumps({"ok": True, "id": r["id"] - 1000}), flush=True)     # a stale answer: skipped
    print(json.dumps({"ok": True, "id": r["id"], "op": r["op"], "req": r}), flush=True)
"""


@pytest.fixture
def fake_worker(monkeypatch):
    def use(mode=""):
        monkeypatch.setattr(un, "_command", lambda: [sys.executable, "-c", FAKE_WORKER, mode])
    monkeypatch.setattr(un, "_IS_WIN", True)
    monkeypatch.setattr(un, "available", lambda: un.time.time() - un._worker.failed_at >= un.RETRY_AFTER)
    w = un._Worker()
    monkeypatch.setattr(un, "_worker", w)
    use()
    yield use
    w.kill()


def test_the_worker_answers_by_id_and_restarts_after_a_crash(fake_worker):
    out = un.call("tree", handle=5, path="0.1")
    assert out["op"] == "tree" and out["req"]["handle"] == 5 and out["req"]["path"] == "0.1"
    assert un._worker.starts == 1 and un.stats()["alive"]
    with pytest.raises(un.WorkerError, match="stopped"):
        un.call("crash")
    assert not un._worker.alive()
    assert un.call("ping")["ok"] and un._worker.starts == 2          # a fresh one on the next call


def test_a_hung_window_times_out_and_the_worker_is_replaced(fake_worker):
    un.call("ping")
    t = time.time()
    with pytest.raises(un.CallTimeout, match="too long"):
        un.call("hang", timeout=0.6)
    assert time.time() - t < 5 and not un._worker.alive()
    assert un.call("ping")["ok"] and un._worker.starts == 2


def test_a_worker_that_cant_start_falls_back_for_a_while(fake_worker):
    fake_worker("fatal")
    with pytest.raises(un.WorkerError, match="csc failed"):
        un.call("ping")
    assert not un.available()          # the one-shot scripts are used for RETRY_AFTER seconds


# ── desktop_control through the worker ────────────────────────────────────────

def _native(monkeypatch, answers):
    sent = []

    def call(op, timeout=un.CALL_TIMEOUT, **req):
        sent.append((op, req))
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(dc, "backend", lambda: "uia")
    monkeypatch.setattr(un, "call", call)
    return sent


def test_reads_go_through_the_worker_and_never_carry_a_password(monkeypatch):
    sent = _native(monkeypatch, [{"ok": True, "native": True, "window": {"handle": 9, "title": "Form", "app": "x"},
                                  "truncated": False, "nodes": [
                                      {"path": "", "role": "Window", "name": "Form", "actions": [], "hwnd": 0, "has_value": False},
                                      {"path": "0", "role": "Edit", "name": "Password", "password": True, "value": "leak",
                                       "actions": ["focus", "type"], "hwnd": 0, "has_value": True}]}])
    monkeypatch.setattr(dc, "_run_uia", lambda *a, **k: pytest.fail("the one-shot script ran"))
    out = dc.read_tree(9)
    assert sent[0][0] == "tree" and sent[0][1]["handle"] == 9
    pw = out["nodes"][1]
    assert pw["value"] is None and "has_value" not in pw and "hwnd" not in pw


def test_without_the_worker_the_one_shot_scripts_still_work(monkeypatch):
    _native(monkeypatch, [un.WorkerError("no PowerShell")])
    monkeypatch.setattr(dc, "_run_uia", lambda script, req, timeout=45.0: {"ok": True, "windows": [{"handle": 1, "title": "A", "app": "a"}]})
    assert dc.list_windows() == [{"handle": 1, "title": "A", "app": "a"}]


def test_background_actions_and_a_click_with_no_action(monkeypatch):
    _native(monkeypatch, [
        {"ok": True, "done": "invoked", "after": {"role": "Button", "name": "Save", "hwnd": 0}},
        {"ok": False, "need_point": True, "error": "It has no click action.",
         "node": {"x": 300, "y": 200, "offscreen": False}},
        {"ok": True, "done": "scrolled down", "after": {}},
    ])
    assert dc.act(9, "0", "Button", "Save", "click")["done"] == "invoked"
    out = dc.act(9, "1", "Pane", "Grid", "click")
    assert out["need_point"] == [300, 200]
    assert dc.act(9, "2", "List", "Items", "scroll", text="down")["done"] == "scrolled down"
    with pytest.raises(dc.DesktopControlError, match="scroll needs"):
        dc.act(9, "2", "List", "Items", "scroll", text="sideways")


def test_typing_through_an_element_is_real_input_read_back(monkeypatch):
    sent = _native(monkeypatch, [
        {"ok": True, "done": "focused", "node": {"role": "Edit", "name": "Notes", "password": False}},
        {"ok": True, "node": {"role": "Edit", "name": "Notes", "value": "hello"}},
    ])
    typed = []
    monkeypatch.setattr(wi, "check_uipi", lambda h: None)
    monkeypatch.setattr(wi, "root_of", lambda h: h)
    monkeypatch.setattr(wi, "type_text", lambda text, target_root=0, **k: typed.append((text, target_root)) or len(text))
    monkeypatch.setattr(ds, "focus", lambda h, allow_click=False: "uia_setfocus")
    monkeypatch.setattr(ds, "_readback", lambda text, handle=0, path=None: "ok")
    out = dc.act(9, "3", "Edit", "Notes", "type", text="hello")
    assert typed == [("hello", 9)] and out["readback"] == "ok" and out["focus"] == "uia_setfocus"
    assert sent[0] == ("act", {"handle": 9, "path": "3", "role": "Edit", "name": "Notes", "action": "type", "text": "hello"})
    with pytest.raises(dc.DesktopControlError, match="1,000"):
        _native(monkeypatch, [])
        dc.act(9, "3", "Edit", "Notes", "type", text="x" * 1001)


def test_blocked_keys_are_refused_before_the_window_is_touched(monkeypatch):
    sent = _native(monkeypatch, [])
    monkeypatch.setattr(wi, "desktop_in_front", lambda: False)
    with pytest.raises(dc.DesktopControlError, match="locks"):
        dc.act(9, "0", "Edit", "x", "press", key="win+l")
    assert sent == []


def test_secrets_are_never_typed(monkeypatch):
    from namma_agent.core import secrets
    monkeypatch.setattr(secrets, "redact", lambda t: t.replace("s3cret", "[REDACTED]"))
    _native(monkeypatch, [])
    with pytest.raises(dc.DesktopControlError, match="vault"):
        dc.act(9, "0", "Edit", "x", "set_value", text="pw is s3cret")


def test_readback_reports_a_mismatch(monkeypatch):
    monkeypatch.setattr(un, "call", lambda op, **k: {"ok": True, "node": {"value": "ABCDE"}})
    assert ds._readback("abcdefg").startswith('mismatch: the field shows "ABCDE"')
    monkeypatch.setattr(un, "call", lambda op, **k: {"ok": True, "node": {"value": "a\r\nb"}})
    assert ds._readback("a\nb") == "ok"
    monkeypatch.setattr(un, "call", lambda op, **k: {"ok": True, "node": {"value": None, "password": True}})
    assert ds._readback("x") == "unknown"

    def boom(op, **k):
        raise un.WorkerError("gone")
    monkeypatch.setattr(un, "call", boom)
    assert ds._readback("x") == "unknown"


# ── point actions on Windows (input mocked) ───────────────────────────────────

@pytest.fixture
def pointing(monkeypatch):
    calls = []
    monkeypatch.setattr(wi, "_dpi_aware", lambda: None)
    monkeypatch.setattr(wi, "speed", lambda: "balanced")
    monkeypatch.setattr(wi, "check_uipi", lambda h: None)
    monkeypatch.setattr(wi, "desktop_in_front", lambda: False)
    monkeypatch.setattr(ds, "_check_spot", lambda h, x, y: None)
    for name in ("move", "click", "scroll", "drag", "press", "hold", "release"):
        monkeypatch.setattr(wi, name, lambda *a, _n=name, **k: calls.append((_n, a, k)))
    monkeypatch.setattr(ds, "focus", lambda h, allow_click=False: calls.append(("focus", h, allow_click)) or "already")
    return calls


def test_point_actions_map_to_real_input(pointing):
    assert ds._win_point(5, 10, 20, "middle_click", "", "", 3, None) == {}
    assert pointing[-1][0] == "click" and pointing[-1][1][2:4] == ("middle", 1)
    ds._win_point(5, 10, 20, "hscroll", "", "", -2, None)
    assert pointing[-1][0] == "scroll" and pointing[-1][2]["horizontal"] is True and pointing[-1][1][2] == -2
    ds._win_point(5, 10, 20, "click", "", "", 3, None, glided=True)
    assert pointing[-1][1][4] == "fast"                    # the layer showed the glide: a short hop
    ds._win_point(5, 0, 0, "hold", "", "shift", 3, None)
    assert pointing[-1] == ("hold", ("shift",), {})
    out = ds._win_point(5, 0, 0, "press", "", "ctrl+s", 3, None)
    assert out == {"focus": "already"} and pointing[-2][0] == "focus" and pointing[-1] == ("press", ("ctrl+s",), {})


def test_point_refuses_blocked_keys_and_admin_windows(pointing, monkeypatch):
    with pytest.raises(ds.ScreenError, match="locks"):
        ds._win_point(5, 0, 0, "press", "", "win+l", 3, None)
    assert not [c for c in pointing if c[0] == "press"]

    def admin(h):
        raise wi.InputError(wi.ADMIN_MESSAGE)
    monkeypatch.setattr(wi, "check_uipi", admin)
    with pytest.raises(ds.ScreenError, match="administrator"):
        ds._win_point(5, 10, 10, "click", "", "", 3, None)


def test_typing_at_a_point_stops_and_pauses_when_the_user_steps_in(pointing, monkeypatch):
    monkeypatch.setattr(wi, "root_of", lambda h: h)

    def interrupted(text, target_root=0, **k):
        raise wi.Interrupted("You moved the mouse, so I stopped.")
    monkeypatch.setattr(wi, "type_text", interrupted)
    monkeypatch.setitem(ds._state, "paused_until", 0.0)
    with pytest.raises(ds.MouseMoved, match="moved the mouse"):
        ds._win_point(5, 10, 10, "type", "hello", "", 3, None)
    assert ds._state["paused_until"] > time.time()
    monkeypatch.setitem(ds._state, "paused_until", 0.0)
    monkeypatch.setattr(wi, "type_text", lambda text, target_root=0, **k: len(text))
    monkeypatch.setattr(ds, "_readback", lambda text, handle=0, path=None: "ok")
    assert ds._win_point(5, 10, 10, "type", "hello", "", 3, None) == {"typed": 5, "readback": "ok"}


# ── the tools ─────────────────────────────────────────────────────────────────

def _registry(monkeypatch):
    from namma_agent.tools import desktop_control as tdc
    monkeypatch.setattr(tdc, "_seen", lambda h: ("Untitled - Notepad", "notepad"))
    monkeypatch.setattr(dc, "available", lambda: "")
    monkeypatch.setattr(ds, "available", lambda: "")
    reg = ToolRegistry()
    tdc.register(reg)
    return reg, tdc


def test_closing_or_run_chords_always_ask(monkeypatch):
    reg, _ = _registry(monkeypatch)
    act, point = reg.get("desktop_ui_act"), reg.get("desktop_point")
    base = {"handle": 5, "path": "0", "role": "Edit", "name": "Text editor", "action": "press"}
    assert act.destructive_if({**base, "key": "alt+f4"}) and act.destructive_if({**base, "key": "win+r"})
    assert not act.destructive_if({**base, "key": "ctrl+s"}) and act.session_scope({**base, "key": "ctrl+s"}) == "notepad"
    assert act.session_scope({**base, "key": "ctrl+w"}) == ""        # "Allow for this chat" never covers it
    assert point.destructive_if({"handle": 5, "action": "press", "key": "ctrl+q", "what": "the editor"})
    assert "middle_click" in point.parameters["properties"]["action"]["enum"]
    assert "scroll" in act.parameters["properties"]["action"]["enum"]


def test_an_element_with_no_click_action_gets_a_real_click_at_its_centre(monkeypatch):
    reg, tdc = _registry(monkeypatch)
    monkeypatch.setattr(ds, "check_in_charge_quiet", lambda **k: None)
    monkeypatch.setattr(ds, "driving", lambda: None)
    monkeypatch.setattr(ds, "frame_kind", lambda h: "")
    monkeypatch.setattr(dc, "act", lambda *a, **k: {"done": "", "need_point": [300, 200], "after": {}})
    clicked = []
    monkeypatch.setattr(ds, "point", lambda h, x, y, action, **k: clicked.append((h, action, k["at"])) or {"done": action})
    out = reg.execute("desktop_ui_act", {"handle": 5, "path": "0", "role": "Pane", "name": "Grid", "action": "click"})
    assert out.ok and clicked == [(5, "click", (300, 200))] and "centre with the mouse" in out.content


def test_a_typing_mismatch_is_told_to_the_model(monkeypatch):
    reg, tdc = _registry(monkeypatch)
    monkeypatch.setattr(ds, "check_in_charge", lambda: None)
    monkeypatch.setattr(ds, "driving", lambda: None)
    monkeypatch.setattr(ds, "frame_kind", lambda h: "")
    monkeypatch.setattr(dc, "act", lambda *a, **k: {"done": "typed 7 characters", "after": {},
                                                    "readback": 'mismatch: the field shows "ABCDE"'})
    out = reg.execute("desktop_ui_act", {"handle": 5, "path": "0", "role": "Edit", "name": "Code",
                                         "action": "type", "text": "abcdefg"})
    assert out.ok and "doesn't show what I typed" in out.content and "ABCDE" in out.content


def test_hold_and_release_need_no_point(monkeypatch):
    reg, _ = _registry(monkeypatch)
    got = []
    monkeypatch.setattr(ds, "point", lambda h, x, y, action, *a, **k: got.append((action, k.get("at"))) or {"done": action})
    monkeypatch.setattr(ds, "frame_kind", lambda h: "")
    monkeypatch.setattr(ds, "screenshot", lambda h, region=None: {"path": "p.png", "width": 10, "height": 10})
    out = reg.execute("desktop_point", {"handle": 5, "action": "hold", "key": "shift", "what": "Shift"})
    assert out.ok and got == [("hold", (0, 0))]


def test_the_layer_glides_at_the_action_speed(monkeypatch):
    from namma_agent.core import doom_layer
    monkeypatch.setattr(ds, "IS_WIN", True)
    monkeypatch.setattr(wi, "glide_ms", lambda name=None: 450)
    seen = {}
    monkeypatch.setattr(doom_layer, "before_action", lambda *a, **k: seen.update(k) or True)
    assert ds._show_point(0, 10, 10, "click", 3, None, "Save") is True and seen["glide_ms"] == 450
    assert ds._show_point(0, 10, 10, "hold", 3, None, "") is False


# ── opening apps by name (Windows) ────────────────────────────────────────────

ROWS = [{"Name": "Notepad", "AppID": "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"},
        {"Name": "Notepad++ Settings", "AppID": "npp.settings"},
        {"Name": "Character Map", "AppID": "{1AC14E77}\\charmap.exe"},
        {"Name": "Calculator", "AppID": "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"}]


def test_start_menu_names_match_exact_then_prefix_then_contains():
    from namma_agent.tools.apps import match_start_app
    assert match_start_app("notepad", ROWS)["Name"] == "Notepad"
    assert match_start_app("  CHARACTER   map ", ROWS)["Name"] == "Character Map"
    assert match_start_app("calc", ROWS)["Name"] == "Calculator"
    assert match_start_app("map", ROWS)["Name"] == "Character Map"
    assert match_start_app("photoshop", ROWS) is None and match_start_app("", ROWS) is None


def test_open_app_launches_the_start_menu_entry(monkeypatch):
    from namma_agent.tools import apps
    monkeypatch.setattr(apps, "_win_start_apps", lambda: ROWS)
    launched = []
    monkeypatch.setattr(apps.subprocess, "Popen", lambda argv, **k: launched.append(argv))
    monkeypatch.setattr(apps.os, "startfile", lambda p: pytest.fail("startfile for a Start-menu app"), raising=False)
    out = apps._open_windows("calculator")
    assert out.ok and launched == [["explorer.exe", "shell:AppsFolder\\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"]]
    # Not in the Start menu, Windows can't find it, the Start search isn't usable: a clear failure.
    monkeypatch.setattr(apps.os, "startfile", lambda p: (_ for _ in ()).throw(OSError("nope")), raising=False)
    monkeypatch.setattr(apps, "_start_menu_search", lambda name: False)
    out = apps._open_windows("frobnicator")
    assert not out.ok and "no app called" in out.error


def test_the_worker_source_declares_its_interfaces():
    """The C# the worker compiles: the interfaces we call, the password guard, the DPI fix."""
    src = (un.SOURCE).read_text(encoding="utf-8")
    for iid in ("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee", "d22108aa-8ac5-49a5-837b-37bbb3d7591e",
                "b32a92b5-bc25-4078-9c08-d7ee95c48e03", "e22ad333-b25f-460c-83d0-0581107395c9"):
        assert iid in src
    assert "PasswordWindow(hwnd)" in src and "SetProcessDpiAwarenessContext" in src
    assert "ElementFromHandleBuildCache" in src and un.HOST.exists()
    json.dumps(un.stats())
