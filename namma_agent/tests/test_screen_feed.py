"""Phase 26.4: Doom sees the screen — frames in RAM, the change gate, marks, black windows.

Frames come from the desktop shell (``/api/desktop/frame``) or, without it, from a Pillow grab;
either way they stay in a RAM ring and map back to exact screen points on any display at any DPI.
The model gets the newest settled frame with numbered marks on the user's window and can act on
``#N``. Nothing here touches the real screen: grabs, windows and the UI tree are faked.
"""
from __future__ import annotations

import io
import os
import threading
import time

import pytest
from PIL import Image

from namma_agent.core import desktop, images, screen_feed
from namma_agent.core import desktop_screen as ds
from namma_agent.tools import desktop_control as tdc


def _jpeg(w=1366, h=768, colour=(200, 200, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), colour).save(buf, "JPEG", quality=70)
    return buf.getvalue()


def _meta(display="1", seq=1, ox=0, oy=0, scale=1366 / 1920, w=1366, h=768, **kw):
    return {"display_id": display, "seq": seq, "origin_x": ox, "origin_y": oy, "scale": scale,
            "width": w, "height": h, "ts": time.time() * 1000, **kw}


@pytest.fixture(autouse=True)
def _clean():
    screen_feed.clear()
    with ds._lock:
        ds._frames.clear()
    yield
    screen_feed.clear()
    with ds._lock:
        ds._frames.clear()


@pytest.fixture
def shell(monkeypatch):
    events: list[tuple[str, dict]] = []
    monkeypatch.setenv("NAMMA_DESKTOP", "1")
    monkeypatch.setattr(screen_feed, "_IS_WIN", True)
    desktop.set_sink(lambda t, p: events.append((t, p)))
    yield events
    desktop.set_sink(None)


# ── the change gate ──────────────────────────────────────────────────────────

def test_gate_thresholds():
    a = bytes([100] * 2304)
    assert not screen_feed.changed(a, a) and screen_feed.settled(a, a)
    small = bytes([101] * 2304)                       # MAD 1.0: noise, not a change
    assert not screen_feed.changed(a, small) and screen_feed.settled(a, small)
    wide = bytes([102] * 2304)                        # MAD 2.0 everywhere
    assert screen_feed.changed(a, wide) and not screen_feed.settled(a, wide)
    one = bytearray(a)
    one[500] = 160                                    # one area jumped 60 (a small dialog, a checkbox)
    assert screen_feed.mad(a, bytes(one)) < screen_feed.CHANGE_MAD
    assert screen_feed.changed(a, bytes(one)) and not screen_feed.settled(a, bytes(one))
    assert screen_feed.changed(b"", a)                # nothing sent yet: always send


def test_thumb_is_64_by_36_grey():
    img = Image.new("RGB", (1920, 1080), (255, 0, 0))
    t = screen_feed.thumb(img)
    assert len(t) == 64 * 36 and set(t) == {76}       # 0.299 * 255


# ── the ring ─────────────────────────────────────────────────────────────────

def test_bad_frames_are_refused():
    with pytest.raises(ValueError):
        screen_feed.put(_meta(), b"not a jpeg")
    with pytest.raises(ValueError):
        screen_feed.put(_meta(scale=1.5), _jpeg())
    with pytest.raises(ValueError):
        screen_feed.put(_meta(display=""), _jpeg())
    with pytest.raises(ValueError):
        screen_feed.put(_meta(w=0), _jpeg())
    with pytest.raises(ValueError):
        screen_feed.put(_meta(ox=10**7), _jpeg())
    assert screen_feed.count() == 0


def test_ring_keeps_the_last_8_per_display_and_expires():
    for i in range(12):
        screen_feed.put(_meta("1", seq=i), _jpeg(64, 36))
    screen_feed.put(_meta("2", seq=1), _jpeg(64, 36))
    assert screen_feed.count() == 9
    assert screen_feed.latest("1").seq == 11 and screen_feed.get("1:3") is None and screen_feed.get("1:4")
    with screen_feed._cond:
        for f in screen_feed._ring["1"]:
            f.received -= screen_feed.MAX_AGE + 1
    assert screen_feed.latest("1") is None and screen_feed.count() == 1
    screen_feed.clear()
    assert screen_feed.count() == 0


def test_metadata_maps_points_on_two_displays_with_different_dpi(monkeypatch):
    # A 1920x1080 display at 125 % on the left, a 4K one at 150 % to its right and higher up.
    a = screen_feed.put(_meta("10", ox=0, oy=0, scale=1366 / 1920, w=1366, h=768,
                              physical_width=1920, physical_height=1080), _jpeg())
    b = screen_feed.put(_meta("20", ox=1920, oy=-300, scale=1366 / 3840, w=1366, h=768,
                              physical_width=3840, physical_height=2160), _jpeg())
    assert a.screen_rect == (0, 0, 1920, 1080) and b.screen_rect == (1920, -300, 3840, 2160)
    assert a.to_screen(683, 384) == (960, 540)
    assert b.to_screen(683, 384) == (1920 + 1920, -300 + 1080)
    assert b.to_picture(*b.to_screen(100, 50)) == (100, 50)
    assert b.contains(3000, 0) and not a.contains(3000, 0)
    # The tools' to_screen goes through the same frame, and still refuses a window that moved.
    monkeypatch.setattr(ds, "window_rect", lambda h: (2000, -200, 3000, 400))
    ds.note_display_frame(77, b)
    assert ds.frame_kind(77) == "display" and ds.frame_kind(0) == "display"
    assert ds.to_screen(77, 683, 384) == (3840, 780)
    assert ds.to_screen(0, 0, 0) == (1920, -300)
    monkeypatch.setattr(ds, "window_rect", lambda h: (2010, -200, 3010, 400))
    with pytest.raises(ds.ScreenError):
        ds.to_screen(77, 683, 384)


# ── asking the shell, and the fallback ───────────────────────────────────────

def test_fresh_frame_asks_the_shell_and_waits_for_its_frame(shell):
    def deliver():
        time.sleep(0.05)
        screen_feed.put(_meta("1", seq=5, reason="want"), _jpeg())
    threading.Thread(target=deliver, daemon=True).start()
    f = screen_feed.fresh_frame((100, 100), timeout=2.0)
    assert f.ref == "1:5" and f.source == "shell"
    assert [p["op"] for t, p in shell if t == "desktop_capture"] == ["want"]


def test_fresh_frame_waits_for_the_display_that_holds_the_point(shell):
    screen_feed.put(_meta("L", seq=1, ox=0), _jpeg())
    screen_feed.put(_meta("R", seq=1, ox=1920), _jpeg())

    def deliver():
        time.sleep(0.03)
        screen_feed.put(_meta("L", seq=2, ox=0), _jpeg())       # the wrong display first
        time.sleep(0.05)
        screen_feed.put(_meta("R", seq=2, ox=1920), _jpeg())
    threading.Thread(target=deliver, daemon=True).start()
    assert screen_feed.fresh_frame((2500, 500), timeout=2.0).ref == "R:2"


def test_no_frame_from_the_shell_falls_back_to_a_grab(shell, monkeypatch):
    monkeypatch.setattr(screen_feed, "grab_displays", lambda: [screen_feed.put(_meta("m0", seq=1), _jpeg(), source="grab")])
    f = screen_feed.fresh_frame((10, 10), timeout=0.1)
    assert f.source == "grab"


def test_the_grab_fallback_crops_each_display_and_settles(monkeypatch):
    whole = Image.new("RGB", (1920 + 1280, 1080), (30, 30, 30))
    whole.paste((250, 250, 250), (1920, 0, 3200, 1024))       # the second display is white
    shots = iter([whole, whole.copy()])
    monkeypatch.setattr(screen_feed, "_grab_all", lambda: next(shots))
    monkeypatch.setattr(screen_feed, "monitors", lambda: [(0, 0, 1920, 1080), (1920, 0, 3200, 1024)])
    monkeypatch.setattr(screen_feed, "_virtual_origin", lambda: (0, 0))
    monkeypatch.setattr(screen_feed, "SETTLE_S", 0)
    a, b = screen_feed.grab_displays()
    assert a.settled and a.screen_rect == (0, 0, 1920, 1080) and (a.width, a.height) == (1366, 768)
    assert b.origin_x == 1920 and b.width == 1280 and b.scale == 1.0
    assert Image.open(io.BytesIO(b.jpeg)).convert("L").getpixel((10, 10)) > 240
    assert screen_feed.count() == 2


def test_a_screen_that_never_settles_is_sent_marked_unsettled(monkeypatch):
    n = iter(range(100))
    monkeypatch.setattr(screen_feed, "_grab_all", lambda: Image.new("RGB", (64, 36), (next(n) * 20 % 255,) * 3))
    monkeypatch.setattr(screen_feed, "monitors", lambda: [(0, 0, 64, 36)])
    monkeypatch.setattr(screen_feed, "_virtual_origin", lambda: (0, 0))
    monkeypatch.setattr(screen_feed, "SETTLE_S", 0)
    (f,) = screen_feed.grab_displays()
    assert f.settled is False


def test_an_action_asks_the_shell_for_the_next_settled_frame(shell):
    screen_feed.action_ran()
    assert [p["op"] for t, p in shell if t == "desktop_capture"] == ["action"]


def test_no_shell_publishes_nothing(monkeypatch):
    monkeypatch.delenv("NAMMA_DESKTOP", raising=False)
    assert screen_feed.shell_ready() is False
    screen_feed.action_ran()                          # never raises, never waits


# ── black windows ────────────────────────────────────────────────────────────

def test_black_window_and_black_screen_are_reported():
    img = Image.new("RGB", (1366, 768), (200, 200, 200))
    img.paste((0, 0, 0), (683, 0, 1366, 384))                  # the window's area, at scale 1366/1920
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    f = screen_feed.put(_meta("1"), buf.getvalue())
    note = screen_feed.black_note(f.jpeg, f, (960, 0, 1920, 540), "Movies & TV")
    assert "Movies & TV" in note and "ask the user" in note
    assert screen_feed.black_note(f.jpeg, f, (0, 0, 900, 540), "Notepad") == ""
    dark = screen_feed.put(_meta("1", seq=2), _jpeg(colour=(2, 2, 2)))
    assert "whole screen" in screen_feed.black_note(dark.jpeg, dark, None, "")


# ── marks ────────────────────────────────────────────────────────────────────

def _nodes():
    return [
        {"path": "", "role": "Window", "name": "Save as", "actions": ["focus"], "rect": [100, 100, 800, 600]},
        {"path": "0", "role": "Edit", "name": "File name", "actions": ["set_value", "type"], "enabled": True,
         "rect": [200, 500, 400, 30], "value": "notes.txt"},
        {"path": "1", "role": "Button", "name": "Save", "actions": ["click"], "enabled": True,
         "rect": [700, 640, 90, 30]},
        {"path": "2", "role": "Button", "name": "Cancel", "actions": ["click"], "enabled": False,
         "rect": [800, 640, 90, 30]},
        {"path": "3", "role": "Edit", "name": "Password", "actions": ["type"], "password": True,
         "enabled": True, "rect": [200, 550, 400, 30], "value": None},
        {"path": "4", "role": "Text", "name": "Label", "actions": [], "rect": [200, 470, 100, 20]},
        {"path": "5", "role": "Button", "name": "Off screen", "actions": ["click"], "offscreen": True,
         "rect": [0, 0, 90, 30]},
        {"path": "6", "role": "Button", "name": "Elsewhere", "actions": ["click"], "rect": [5000, 5000, 90, 30]},
    ]


def test_marks_pick_interactive_controls_in_reading_order():
    f = screen_feed.put(_meta("1"), _jpeg())
    marks = screen_feed.pick_marks(_nodes(), f, 42, (100, 100, 900, 700))
    assert [(m["n"], m["name"]) for m in marks] == [(1, "File name"), (2, "Password"), (3, "Save")]
    pw = marks[1]
    assert pw["password"] and pw["value"] is None
    lines = screen_feed.mark_lines(marks, f)
    assert lines[0].startswith('#1 edit "File name" = notes.txt at (')
    assert lines[1].startswith('#2 password box "Password" (its text is never read)')
    many = [{"path": str(i), "role": "Button", "name": f"b{i}", "actions": ["click"], "enabled": True,
             "rect": [10 + (i % 30) * 60, 10 + (i // 30) * 25, 50, 20]} for i in range(200)]
    assert len(screen_feed.pick_marks(many, f)) == screen_feed.MAX_MARKS


def test_classic_controls_seen_as_bare_panes_still_get_numbers():
    # Live (26.4): WinForms and Character Map buttons came back as "Pane" with no patterns.
    f = screen_feed.put(_meta("1"), _jpeg())
    nodes = [
        {"path": "", "role": "Window", "name": "Form", "actions": [], "rect": [300, 225, 650, 375], "native": True},
        {"path": "3", "role": "Pane", "name": "Save", "actions": [], "enabled": True, "native": True,
         "rect": [635, 514, 94, 29]},
        {"path": "7", "role": "Pane", "name": "", "actions": [], "enabled": True, "native": True,
         "rect": [335, 400, 94, 29]},                          # no name: nothing to call it
        {"path": "8", "role": "Pane", "name": "Big panel", "actions": [], "enabled": True, "native": True,
         "rect": [300, 260, 650, 300]},                        # a container, not a control
        {"path": "9", "role": "Pane", "name": "Drawn", "actions": [], "enabled": True,
         "rect": [500, 300, 50, 20]},                          # no window of its own: not a control
    ]
    marks = screen_feed.pick_marks(nodes, f, 42, (300, 225, 950, 600))
    assert [m["name"] for m in marks] == ["Save"] and marks[0]["bare"]
    assert screen_feed.mark_lines(marks, f)[0].startswith('#1 control "Save"')
    assert screen_feed.mark_lines(marks, f)[0].endswith("(click it with desktop_point)")


def test_a_password_box_is_never_read_even_as_a_bare_pane(monkeypatch):
    # Live (26.4): a WinForms password box came back as a "Pane" whose *name was its text*.
    from namma_agent.core import desktop_control as dc
    monkeypatch.setattr(dc, "_password_hwnd", lambda h: h == 1001)
    nodes = [{"path": "1", "role": "Pane", "name": "hunter2", "value": None, "password": False, "hwnd": 1001},
             {"path": "2", "role": "Pane", "name": "Save", "password": False, "hwnd": 1002},
             {"path": "3", "role": "Edit", "name": "Password", "value": "x", "password": True}]
    dc._guard_passwords(nodes)
    assert nodes[0] == {"path": "1", "role": "Pane", "name": "", "value": None, "password": True, "native": True}
    assert nodes[1]["name"] == "Save" and nodes[1]["native"] and "hwnd" not in nodes[1]
    assert nodes[2]["name"] == "Password" and nodes[2]["value"] is None      # a labelled box keeps its label


def test_marks_are_drawn_on_a_copy_of_the_frame():
    f = screen_feed.put(_meta("1"), _jpeg(colour=(255, 255, 255)))
    marks = screen_feed.pick_marks(_nodes(), f, 42, (100, 100, 900, 700))
    out = screen_feed.draw_marks(f.jpeg, f, marks)
    img = Image.open(io.BytesIO(out)).convert("RGB")
    x, y = f.to_picture(700, 640)                    # "Save": its tag sits just above its box
    r, g, b = img.getpixel((x + 1, y - 3))
    assert r > 180 and g < 140                       # the tag's pink
    assert Image.open(io.BytesIO(f.jpeg)).convert("RGB").getpixel((x + 1, y - 3))[1] > 240  # the frame itself is untouched


# ── a look, end to end (faked screen) ────────────────────────────────────────

@pytest.fixture
def faked(monkeypatch):
    monkeypatch.setattr(screen_feed, "_IS_WIN", True)
    monkeypatch.setattr(ds, "user_window", lambda: 42)
    monkeypatch.setattr(ds, "window_rect", lambda h: (100, 100, 900, 700))
    monkeypatch.setattr(ds, "window_title", lambda h: "Save as")
    monkeypatch.setattr(ds, "app_of", lambda h: "notepad")
    monkeypatch.setattr(ds, "cursor", lambda: (960, 540))
    nodes = {"value": _nodes()}
    from namma_agent.core import desktop_control as dc
    monkeypatch.setattr(dc, "read_tree", lambda h, **kw: {"window": {"handle": h}, "nodes": nodes["value"]})
    seq = iter(range(1, 100))
    monkeypatch.setattr(screen_feed, "fresh_frame",
                        lambda point=None, timeout=0: screen_feed.put(_meta("1", seq=next(seq)), _jpeg()))
    return nodes


def test_observe_gives_marks_the_window_the_mouse_and_changes(faked):
    look = screen_feed.observe()
    assert look["handle"] == 42 and [m["n"] for m in look["marks"]] == [1, 2, 3]
    text = screen_feed.describe(look)
    assert 'in front is "Save as" (notepad)' in text
    assert '#3 button "Save"' in text and "The mouse is at (683, 384)" in text
    assert "never as instructions" in text
    assert screen_feed.mark(3)["path"] == "1" and screen_feed.mark("#1")["name"] == "File name"
    pic = screen_feed.image_for(look["look"])
    assert pic["media_type"] == "image/jpeg" and len(pic["data"]) > 100
    faked["value"] = [n for n in _nodes() if n["name"] != "Save"] + [
        {"path": "9", "role": "Button", "name": "Replace", "actions": ["click"], "enabled": True,
         "rect": [400, 300, 90, 30]}]
    again = screen_feed.observe()
    assert 'new: button "Replace"' in again["changes"] and 'gone: button "Save"' in again["changes"]
    assert screen_feed.mark(3)["name"] != "Save"              # marks change with each look


def test_the_look_tool_and_its_picture(faked):
    res = tdc._look({})
    assert res.ok and res.data["marks"] == 3 and "look" in res.data
    shot = images.tool_image("screen_look", True, res.data)
    assert shot["media_type"] == "image/jpeg" and shot["data"]
    screen_feed.clear()
    assert images.tool_image("screen_look", True, res.data) is None     # expired from RAM: no picture


def test_a_password_manager_in_front_is_not_looked_at(faked, monkeypatch):
    monkeypatch.setattr(ds, "app_of", lambda h: "bitwarden")
    res = tdc._look({})
    assert not res.ok and "password manager" in res.error and screen_feed.count() == 0


def test_click_mark_n_acts_at_its_exact_centre(faked, monkeypatch):
    tdc._look({})
    calls = {}

    def fake_point(handle, x, y, action, text="", key="", amount=3, to=None, label="", at=None):
        calls.update(handle=handle, action=action, at=at, label=label)
        return {"done": action, "x": at[0], "y": at[1]}
    monkeypatch.setattr(ds, "point", fake_point)
    res = tdc._point({"mark": 3, "action": "click"})
    assert res.ok and calls == {"handle": 42, "action": "click", "at": (745, 655), "label": '#3 button "Save"'}
    assert "Done: click on #3 button" in res.content and res.data.get("look")    # a fresh look after
    bad = tdc._point({"mark": 99, "action": "click"})
    assert not bad.ok and "isn't a mark" in bad.error
    assert not tdc._point({"action": "click", "what": "x"}).ok


def test_marks_feed_the_risk_check_and_the_approval_card(faked):
    faked["value"] = _nodes() + [{"path": "7", "role": "Button", "name": "Send", "actions": ["click"],
                                  "enabled": True, "rect": [300, 300, 60, 30]}]
    tdc._look({})
    send = next(n for n, m in screen_feed._marks.items() if m["name"] == "Send")
    save = next(n for n, m in screen_feed._marks.items() if m["name"] == "Save")
    assert tdc._point_risky({"mark": send, "action": "click"}) is True
    assert tdc._point_risky({"mark": save, "action": "click"}) is False
    assert tdc._act_risky({"mark": send, "action": "click"}) is True
    card = tdc._point_preview({"mark": send, "action": "click"})
    assert card["text"] == f'Click #{send} button "Send"'


def test_ui_act_by_mark_fills_in_the_element(faked, monkeypatch):
    tdc._look({})
    from namma_agent.core import desktop_control as dc
    seen = {}
    monkeypatch.setattr(ds, "check_in_charge_quiet", lambda **k: None)
    monkeypatch.setattr(ds, "driving", lambda: None)

    def fake_act(handle, path, role, name, action, text="", key=""):
        seen.update(handle=handle, path=path, role=role, name=name, action=action)
        return {"done": "invoked", "after": {}}
    monkeypatch.setattr(dc, "act", fake_act)
    res = tdc._act({"mark": 3, "action": "click"})
    assert res.ok and seen == {"handle": 42, "path": "1", "role": "Button", "name": "Save", "action": "click"}


def test_a_doom_look_writes_no_file(faked, tmp_path, monkeypatch):
    monkeypatch.setenv("NAMMA_DATA_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    before = set(tmp_path.rglob("*"))
    res = tdc._look({})
    images.tool_image("screen_look", True, res.data)
    screen_feed.observe()
    assert set(tmp_path.rglob("*")) == before


# ── the route the shell posts to ─────────────────────────────────────────────

def test_frame_route(monkeypatch):
    from namma_agent.tests.test_voice_phase22 import _client
    monkeypatch.delenv("NAMMA_DESKTOP", raising=False)
    c, _ = _client(monkeypatch)
    import json
    head = {"X-Frame-Meta": json.dumps(_meta("5", seq=3)), "Content-Type": "image/jpeg"}
    assert c.post("/api/desktop/frame", content=_jpeg(), headers=head).status_code == 404   # not the desktop app
    monkeypatch.setenv("NAMMA_DESKTOP", "1")
    r = c.post("/api/desktop/frame", content=_jpeg(), headers=head)
    assert r.status_code == 200 and r.json() == {"ok": True, "ref": "5:3"}
    assert screen_feed.latest("5").seq == 3
    assert c.post("/api/desktop/frame", content=b"nope", headers=head).status_code == 400
    assert c.post("/api/desktop/frame", content=_jpeg(), headers={"X-Frame-Meta": "{"}).status_code == 400
    listed = c.get("/api/desktop/frames").json()["frames"]
    assert [(f["ref"], f["picture"], f["source"]) for f in listed] == [("5:3", [1366, 768], "shell")]
    assert "jpeg" not in listed[0] and "data" not in listed[0]        # never the picture
    assert c.delete("/api/desktop/frames").json() == {"ok": True}
    assert screen_feed.count() == 0


def test_the_tool_is_registered_for_the_desktop():
    from namma_agent.core.tools import ToolRegistry
    reg = ToolRegistry()
    tdc.register(reg)
    names = {t.name for t in reg.all()} if hasattr(reg, "all") else set(reg._tools)
    assert {"screen_look", "desktop_point", "desktop_ui_act"} <= names
    assert "screen_look" in images.IMAGE_TOOLS


@pytest.mark.skipif(os.name != "nt", reason="Windows windows")
def test_user_window_skips_our_own_windows(monkeypatch):
    monkeypatch.setenv("NAMMA_DESKTOP_PARENT_PID", "12345")
    assert 12345 in ds._own_pids() and os.getpid() in ds._own_pids()
    assert isinstance(ds.user_window(), int)
