"""Phase 21.7: the desktop agent drives a phone over ADB (all adb calls faked)."""
from __future__ import annotations

import subprocess

import pytest

from namma_agent.core.tools import ToolRegistry
from namma_agent.tools import android_adb as A

DUMP = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node index="0" text="" resource-id="" class="android.widget.FrameLayout" package="com.android.settings" content-desc="" clickable="false" bounds="[0,0][1080,2400]">
<node index="1" text="Wi-Fi" resource-id="android:id/title" class="android.widget.TextView" package="com.android.settings" content-desc="" clickable="false" bounds="[40,300][400,360]" />
<node index="2" text="" resource-id="com.android.settings:id/row" class="android.widget.LinearLayout" package="com.android.settings" content-desc="Wi-Fi settings" clickable="true" bounds="[0,280][1080,380]" />
<node index="3" text="secret" resource-id="pw" class="android.widget.EditText" package="com.android.settings" content-desc="" clickable="true" password="true" bounds="[0,500][1080,600]" />
<node index="4" text="" resource-id="" class="android.view.View" package="com.android.settings" content-desc="" clickable="false" bounds="[0,700][1080,800]" />
<node index="5" text="Zero" resource-id="" class="android.widget.TextView" package="com.android.settings" content-desc="" clickable="false" bounds="[10,10][10,50]" />
</node></hierarchy>
UI hierchary dumped to: /dev/tty"""


def test_parse_devices():
    out = ("List of devices attached\n"
           "c648da24               device usb:1-1 product:whyred model:Redmi_Note_5_Pro device:whyred transport_id:3\n"
           "192.168.1.5:41234      unauthorized transport_id:4\n"
           "* daemon started successfully\n")
    devs = A.parse_devices(out)
    assert devs[0] == {"serial": "c648da24", "state": "device", "model": "Redmi Note 5 Pro", "device": "whyred"}
    assert devs[1]["state"] == "unauthorized" and len(devs) == 2


def test_compact_tree_keeps_actionable_and_hides_passwords():
    nodes = A.compact_tree(DUMP)
    labels = [(n["text"], n["desc"]) for n in nodes]
    assert ("Wi-Fi", "") in labels and ("", "Wi-Fi settings") in labels
    pw = next(n for n in nodes if n["editable"])
    assert pw["text"] == "[password field]"
    assert all(n["text"] != "Zero" for n in nodes)          # zero-width: dropped
    assert next(n for n in nodes if n["desc"] == "Wi-Fi settings")["x"] == 540
    text = A.format_tree(nodes)
    assert text.startswith("App: com.android.settings.") and "at 540,330" in text
    assert "secret" not in text
    assert "no readable elements" in A.format_tree([])


def test_find_node_prefers_exact_and_clickable():
    nodes = A.compact_tree(DUMP)
    assert A.find_node(nodes, "wi-fi settings")["clickable"] is True
    assert A.find_node(nodes, "Wi-Fi")["text"] == "Wi-Fi"             # exact text beats a contains match
    assert A.find_node(nodes, "settings")["desc"] == "Wi-Fi settings"
    assert A.find_node(nodes, "bluetooth") is None and A.find_node(nodes, " ") is None


def test_input_text_arg():
    assert A.input_text_arg("hello world") == "hello%sworld"
    assert A.input_text_arg("it's 50%") == "'it'\"'\"'s%s50\\%'"
    assert A.input_text_arg("नमस्ते") is None


class FakeAdb:
    """Records every adb call and answers like a phone."""

    def __init__(self, devices="List of devices attached\nSER1 device model:Pixel_9\n"):
        self.calls: list[list[str]] = []
        self.devices = devices

    def __call__(self, argv, binary=False, timeout=A.TIMEOUT):
        self.calls.append(argv)
        def done(out="", err="", code=0):
            return subprocess.CompletedProcess(argv, code, out.encode() if binary and isinstance(out, str) else out,
                                               err.encode() if binary else err)
        if argv[1:] == ["devices", "-l"]:
            return done(self.devices)
        if "screencap" in argv:
            return done(b"\x89PNG\r\n fake")
        if "uiautomator" in argv and "exec-out" in argv:
            return done(DUMP)
        if argv[-2:] == ["wm", "size"]:
            return done("Physical size: 1080x2400\n")
        return done()


@pytest.fixture
def adb(monkeypatch):
    fake = FakeAdb()
    monkeypatch.setattr(A, "find_adb", lambda: "adb")
    monkeypatch.setattr(A, "_run", fake)
    return fake


def _shell_calls(fake, what):
    return [c for c in fake.calls if "shell" in c and what in c]


def test_no_adb_says_how_to_install(monkeypatch):
    monkeypatch.setattr(A, "find_adb", lambda: None)
    r = A._screenshot({})
    assert not r.ok and "platform-tools" in r.error


def test_picking_a_phone(adb):
    adb.devices = "List of devices attached\n"
    assert "No phone is attached" in A._tap({"x": 1, "y": 2}).error
    adb.devices = "List of devices attached\nA device\nB device\n"
    assert "More than one phone" in A._tap({"x": 1, "y": 2}).error
    adb.devices = "List of devices attached\nA unauthorized\n"
    assert "Allow" in A._tap({"x": 1, "y": 2}).error
    adb.devices = "List of devices attached\nA device\nB device\n"
    assert A._tap({"x": 1, "y": 2, "serial": "B"}).ok
    assert any(c[:3] == ["adb", "-s", "B"] for c in adb.calls)


def test_tap_by_text_shows_the_notice_first(adb):
    r = A._tap({"text": "Wi-Fi settings"})
    assert r.ok and r.content == 'Tapped "Wi-Fi settings".'
    taps = _shell_calls(adb, "tap")
    assert taps and taps[0][-2:] == ["540", "330"]
    notice = _shell_calls(adb, "notification")
    assert notice and adb.calls.index(notice[0]) < adb.calls.index(taps[0])
    assert not A._tap({"text": "Bluetooth"}).ok


def test_screenshot_and_screen_text_are_untrusted(adb, tmp_path, monkeypatch):
    monkeypatch.setattr(A.tempfile, "gettempdir", lambda: str(tmp_path))
    shot = A._screenshot({})
    assert shot.ok and shot.provenance == "untrusted" and shot.data["path"].endswith(".png")
    text = A._screen_text({})
    assert text.ok and text.provenance == "untrusted" and "Wi-Fi" in text.content
    assert not _shell_calls(adb, "notification")              # looking shows no notice


def test_swipe_type_key_launch(adb):
    assert A._swipe({"direction": "up"}).ok
    sw = _shell_calls(adb, "swipe")[0]
    assert sw[-5:] == ["540", "1800", "540", "600", "300"]
    assert A._type({"text": "hi there", "enter": True}).ok
    assert _shell_calls(adb, "text")[0][-1] == "hi%sthere"
    assert _shell_calls(adb, "KEYCODE_ENTER")
    assert not A._type({"text": "ಕನ್ನಡ"}).ok
    assert A._key({"key": "back"}).ok and _shell_calls(adb, "KEYCODE_BACK")
    assert not A._key({"key": "selfdestruct"}).ok
    assert not A._launch({"package": "rm -rf /"}).ok
    assert A._launch({"package": "com.android.settings"}).ok


def test_connect_validates_the_address(adb):
    assert not A._connect({"address": "not an address; ls"}).ok


def test_registered_owner_only_and_gated():
    reg = ToolRegistry()
    A.register(reg)
    look = {"android_devices", "android_screenshot", "android_screen_text"}
    for name in ("android_devices", "android_screenshot", "android_screen_text", "android_tap", "android_swipe",
                 "android_type", "android_key", "android_launch", "android_connect"):
        t = reg.get(name)
        assert t.category.startswith("phone"), name                 # hidden from non-owner turns
        assert t.destructive == (name not in look), name
    assert reg.get("android_screen_text").category == "phone_untrusted"
    from namma_agent.core import images, policy
    assert "android_screenshot" in images.IMAGE_TOOLS
    assert "phone_untrusted" in policy.DEFAULT_UNTRUSTED_CATEGORIES
