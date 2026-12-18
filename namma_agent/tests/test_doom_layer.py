"""Phase 26.3: Doom's on-screen layer — what the backend tells the desktop shell to draw.

The agent's own cursor glides to each target before the real input lands (for accessibility
actions too, which never move the mouse); the "using your computer" border moves from the tkinter
process into the shell's layer; Guide-mode ink marks things on the screen. No shell → nothing is
published, nothing waits, and desktop use works as before.
"""
from __future__ import annotations

import time

import pytest

from namma_agent.core import desktop, doom_layer
from namma_agent.core import desktop_screen as ds
from namma_agent.tools import desktop_control as tdc


@pytest.fixture
def shell(monkeypatch):
    """A desktop shell listening on the event bus."""
    events: list[tuple[str, dict]] = []
    monkeypatch.setenv("NAMMA_DESKTOP", "1")
    desktop.set_sink(lambda t, p: events.append((t, p)))
    yield events
    desktop.set_sink(None)


def _layer(events):
    return [p for t, p in events if t == "desktop_layer"]


def test_no_shell_no_layer_and_no_wait(monkeypatch):
    monkeypatch.delenv("NAMMA_DESKTOP", raising=False)
    t0 = time.monotonic()
    assert doom_layer.before_action(10, 10, "click") is False
    assert time.monotonic() - t0 < 0.1
    assert doom_layer.available() is False
    assert doom_layer.border(True) is False
    assert doom_layer.ink("pointer", 1, 1) is None


def test_the_cursor_glides_before_the_input(shell):
    t0 = time.monotonic()
    assert doom_layer.before_action(1250.4, 625, "type", rect=[1200, 600, 100, 50], label="Search box", glide_ms=120)
    assert time.monotonic() - t0 >= 0.11          # the real input waits for the glide
    [msg] = _layer(shell)
    assert msg["op"] == "cursor" and (msg["x"], msg["y"]) == (1250, 625)
    assert msg["rect"] == [1200, 600, 100, 50] and msg["label"] == "Search box" and msg["ms"] == 120
    assert "text" not in msg                     # what's typed never goes to the layer
    assert abs(msg["ts"] - time.time()) < 5
    doom_layer.before_action(5, 5, "drag", to=[50, 60], glide_ms=0)
    doom_layer.before_action(5, 5, "scroll", amount=-3, rect=[0, 0, 0, 10], glide_ms=0)
    drag, scroll = _layer(shell)[1:]
    assert drag["to"] == [50, 60]
    assert scroll["amount"] == -3 and "rect" not in scroll        # an empty rect is dropped
    assert doom_layer.before_action("x", 1, "click") is False


def test_ink_and_clear(shell):
    a = doom_layer.ink("arrow", 10, 10, to=[200, 100], text="This one")
    b = doom_layer.ink("circle", 50, 50, r=3)
    assert a and b and a != b
    with pytest.raises(ValueError, match="to="):
        doom_layer.ink("arrow", 1, 1)
    with pytest.raises(ValueError, match="kind"):
        doom_layer.ink("scribble", 1, 1)
    assert doom_layer.clear("ink")
    arrow, circle, clear = _layer(shell)
    assert arrow["to"] == [200, 100] and arrow["text"] == "This one"
    assert circle["r"] == 8                       # never a dot too small to see
    assert clear == {**clear, "op": "clear", "what": "ink"}


def test_the_border_moves_to_the_layer_with_a_shell(shell, monkeypatch):
    monkeypatch.setenv("NAMMA_DESKTOP_BORDER", "1")
    monkeypatch.setattr(ds, "BORDER_LINGER", 0.2)
    spawned = []
    monkeypatch.setattr(ds.subprocess, "Popen", lambda *a, **k: spawned.append(a) or None)
    ds._Border.show()
    ds._Border.show()                             # still on: not sent twice
    on = [m for m in _layer(shell) if m["op"] == "border"]
    assert len(on) == 1 and on[0]["on"] is True and "using your computer" in on[0]["label"]
    assert spawned == []                          # no tkinter window
    time.sleep(0.4)                               # lingers, then goes
    offs = [m for m in _layer(shell) if m["op"] == "border" and not m["on"]]
    assert len(offs) == 1
    ds._Border.hide()                             # already off: nothing more
    assert len([m for m in _layer(shell) if m["op"] == "border"]) == 2


def test_without_a_shell_the_border_is_still_tkinter(monkeypatch):
    monkeypatch.delenv("NAMMA_DESKTOP", raising=False)
    monkeypatch.setenv("NAMMA_DESKTOP_BORDER", "1")
    spawned = []

    class _P:
        stdin = None

        def poll(self):
            return 0
    monkeypatch.setattr(ds.subprocess, "Popen", lambda *a, **k: spawned.append(a) or _P())
    ds._Border.show()
    ds._Border.hide()
    assert spawned and "-c" in spawned[0][0]


def test_a_point_action_shows_the_cursor_first(shell, monkeypatch):
    from PIL import Image
    monkeypatch.setattr(ds, "window_rect", lambda h: (100, 50, 2832, 1586))
    monkeypatch.setattr(ds, "_grab", lambda bbox: Image.new("RGB", ((bbox[2] - bbox[0]), (bbox[3] - bbox[1]))))
    ds.screenshot(77)
    order = []
    monkeypatch.setattr(doom_layer, "GLIDE_MS", 0)
    real = doom_layer.before_action
    monkeypatch.setattr(doom_layer, "before_action", lambda *a, **k: (order.append(("layer", a, k)), real(*a, **{**k, "glide_ms": 0}))[1])
    monkeypatch.setattr(ds, "check_in_charge", lambda: None)
    monkeypatch.setattr(ds, "driving", lambda: None)
    monkeypatch.setattr(ds, "_note_cursor", lambda: None)
    monkeypatch.setattr(ds, "time", type("T", (), {"sleep": staticmethod(lambda s: None), "time": staticmethod(time.time)}))
    for name in ("_win_point", "_mac_point", "_x11_point"):
        monkeypatch.setattr(ds, name, lambda *a, **k: order.append(("input",)))
    ds.point(77, 683, 384, "drag", to=[0, 0], label="the slider")
    assert [o[0] for o in order] == ["layer", "input"]
    _, args, kw = order[0]
    assert args[:3] == (1466, 818, "drag") and kw["to"] == (100, 50) and kw["label"] == "the slider"
    assert _layer(shell)[-1]["to"] == [100, 50]


def test_an_accessibility_action_glides_to_the_element_it_read(shell, monkeypatch):
    monkeypatch.setattr(tdc, "_seen", lambda h: ("Untitled - Notepad", "notepad"))
    monkeypatch.setattr(tdc, "_app_rule", lambda *a, **k: "")
    monkeypatch.setattr(tdc.dc, "read_tree", lambda *a, **k: {
        "window": {"handle": 5, "title": "Untitled - Notepad", "app": "notepad"}, "truncated": False,
        "nodes": [{"path": "", "role": "Window", "name": "Notepad", "x": 960, "y": 510, "rect": [0, 0, 1920, 1020], "actions": []},
                  {"path": "0.2", "role": "Button", "name": "Save", "x": 120, "y": 40, "rect": [100, 30, 40, 20], "actions": ["click"]},
                  {"path": "0.3", "role": "Button", "name": "Hidden", "x": 0, "y": 0, "rect": None, "offscreen": True, "actions": ["click"]}]})
    seen = []
    monkeypatch.setattr(tdc.dc, "act", lambda *a, **k: seen.append(_layer(shell)[-1] if _layer(shell) else None) or {"done": "invoked"})
    monkeypatch.setattr(tdc.ds, "check_in_charge_quiet", lambda **k: None)
    monkeypatch.setattr(tdc.ds, "driving", lambda: None)
    monkeypatch.setattr(doom_layer, "GLIDE_MS", 0)
    monkeypatch.setattr(doom_layer.time, "sleep", lambda s: None)
    assert tdc._tree({"handle": 5}).ok
    assert tdc._act({"handle": 5, "path": "0.2", "role": "Button", "name": "Save", "action": "click"}).ok
    cur = seen[0]
    assert cur["op"] == "cursor" and (cur["x"], cur["y"]) == (120, 40) and cur["rect"] == [100, 30, 40, 20]
    assert cur["label"] == "Save" and cur["action"] == "click"
    n = len(_layer(shell))
    tdc._act({"handle": 5, "path": "0.3", "role": "Button", "name": "Hidden", "action": "click"})
    assert len(_layer(shell)) == n                # nothing known about where it is: no cursor


def test_screen_ink_tool(shell, monkeypatch):
    from PIL import Image

    from namma_agent.core.tools import ToolRegistry
    monkeypatch.setattr(ds, "window_rect", lambda h: None)
    monkeypatch.setattr(ds, "_grab", lambda bbox: Image.new("RGB", (2732, 1536)))
    ds.screenshot(0)                               # the whole screen, shrunk to half
    reg = ToolRegistry()
    tdc.register(reg)
    tool = reg.get("screen_ink") if hasattr(reg, "get") else reg._tools["screen_ink"]
    assert tool.destructive is False
    assert tool.requires() == ("" if not ds.available() else ds.available())
    r = tdc._ink({"kind": "circle", "handle": 0, "x": 100, "y": 50, "r": 30, "text": "Save"})
    assert r.ok, r.error
    circle = _layer(shell)[-1]
    assert (circle["x"], circle["y"], circle["r"]) == (200, 100, 60)
    assert not tdc._ink({"kind": "arrow", "handle": 0, "x": 1, "y": 1}).ok
    assert tdc._ink({"kind": "arrow", "handle": 0, "x": 1, "y": 1, "to": [10, 10]}).ok
    assert not tdc._ink({"kind": "note", "handle": 0, "x": 1, "y": 1}).ok          # a note needs text
    assert not tdc._ink({"kind": "pointer", "handle": 0, "x": 99999, "y": 1}).ok    # off the picture
    assert tdc._ink({"kind": "clear"}).ok
    assert _layer(shell)[-1]["op"] == "clear"


def test_screen_ink_needs_the_desktop_app(monkeypatch):
    from namma_agent.core.tools import ToolRegistry
    monkeypatch.delenv("NAMMA_DESKTOP", raising=False)
    reg = ToolRegistry()
    tdc.register(reg)
    tool = reg._tools["screen_ink"]
    if not ds.available():
        assert "desktop app" in tool.requires()
