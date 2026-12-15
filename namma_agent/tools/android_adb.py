"""Phase 21.7: the desktop agent drives a phone over ADB (USB or Wi-Fi).

Tools:
  android_devices      — phones ADB can see (serial, state, model)
  android_screenshot   — the phone's screen as a picture the model can look at
  android_screen_text  — the screen as a compact list of elements (text, id, centre, clickable)
  android_tap          — tap a point, or the element whose text matches
  android_swipe        — swipe / scroll
  android_type         — type text into the focused field
  android_key          — back, home, recents, enter, delete, volume…
  android_launch       — open an app by package name
  android_connect      — attach a phone that is already paired for wireless debugging

Looking is free; every action on the phone is destructive (the approval card), and
each one shows a "being controlled" notice on the phone. These are the owner's
tools only (category ``phone…``: hidden from other senders). What the screen says
is untrusted content: it comes from whatever app is open.

Needs ``adb`` (Android platform-tools) and USB debugging turned on by the owner.
Pairing for wireless debugging (``adb pair`` with the code the phone shows) is the
owner's step: the code is never typed by the agent.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

from namma_agent.core.tools import ToolRegistry, ToolResult

CATEGORY = "phone_adb"
UNTRUSTED = "phone_untrusted"
TIMEOUT = 20
NOTICE_TAG = "namma_adb_control"

KEYS = {
    "back": "KEYCODE_BACK", "home": "KEYCODE_HOME", "recents": "KEYCODE_APP_SWITCH",
    "enter": "KEYCODE_ENTER", "delete": "KEYCODE_DEL", "tab": "KEYCODE_TAB",
    "volume_up": "KEYCODE_VOLUME_UP", "volume_down": "KEYCODE_VOLUME_DOWN",
    "power": "KEYCODE_POWER", "menu": "KEYCODE_MENU", "search": "KEYCODE_SEARCH",
    "notifications": "notifications",
}
_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
_PACKAGE = re.compile(r"^[A-Za-z][\w]*(\.[A-Za-z_][\w]*)+$")
_HOSTPORT = re.compile(r"^[\w.\-]+:\d{2,5}$")


# ── adb plumbing ──────────────────────────────────────────────────────────────

def find_adb() -> Optional[str]:
    """adb on PATH, in the Android SDK (ANDROID_HOME / ANDROID_SDK_ROOT), or in the usual places."""
    from namma_agent.core.engram.environment import find_binary
    hit = find_binary("adb")
    if hit:
        return hit
    exe = "adb.exe" if os.name == "nt" else "adb"
    roots = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")]
    if os.name == "nt":
        roots.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk"))
        # Android Studio lets the SDK live on any drive; X:\Android\Sdk is the common pick.
        roots += [f"{d}:\\Android\\Sdk" for d in "CDEFG"]
    else:
        roots += [str(Path.home() / "Android" / "Sdk"), str(Path.home() / "Library" / "Android" / "sdk")]
    for r in roots:
        if r:
            p = Path(r) / "platform-tools" / exe
            if p.is_file():
                return str(p)
    return None


_NO_ADB = ("adb (Android platform-tools) isn't installed. Install it from "
           "https://developer.android.com/tools/releases/platform-tools, turn on USB debugging "
           "on the phone and connect it, then try again.")


def _run(argv: list[str], binary: bool = False, timeout: int = TIMEOUT) -> subprocess.CompletedProcess:
    if binary:
        return subprocess.run(argv, capture_output=True, timeout=timeout)
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


def parse_devices(out: str) -> list[dict]:
    """`adb devices -l` → [{serial, state, model, device}]."""
    devs = []
    for line in out.splitlines()[1:]:
        line = line.strip()
        if not line or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        info = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
        devs.append({"serial": parts[0], "state": parts[1],
                     "model": info.get("model", "").replace("_", " "), "device": info.get("device", "")})
    return devs


class _Phone:
    """One adb target, picked from the serial or the only phone attached."""

    def __init__(self, adb: str, serial: str):
        self.adb, self.serial = adb, serial

    def argv(self, *args: str) -> list[str]:
        return [self.adb, "-s", self.serial, *args]

    def shell(self, *args: str, timeout: int = TIMEOUT) -> subprocess.CompletedProcess:
        return _run(self.argv("shell", *args), timeout=timeout)


def _pick(args: dict) -> tuple[Optional[_Phone], Optional[ToolResult]]:
    adb = find_adb()
    if not adb:
        return None, ToolResult(ok=False, content="", error=_NO_ADB)
    try:
        devs = parse_devices(_run([adb, "devices", "-l"]).stdout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, ToolResult(ok=False, content="", error=f"adb didn't answer: {exc}")
    ready = [d for d in devs if d["state"] == "device"]
    want = str(args.get("serial") or "").strip()
    if want:
        hit = next((d for d in devs if d["serial"] == want), None)
        if not hit:
            return None, ToolResult(ok=False, content="", error=f"No phone '{want}' is attached. {_describe(devs)}")
        if hit["state"] != "device":
            return None, ToolResult(ok=False, content="", error=_state_help(hit))
        return _Phone(adb, want), None
    if len(ready) == 1:
        return _Phone(adb, ready[0]["serial"]), None
    if not ready:
        blocked = next((d for d in devs if d["state"] != "device"), None)
        return None, ToolResult(ok=False, content="", error=_state_help(blocked) if blocked else
                                "No phone is attached. Connect it by USB with USB debugging on "
                                "(or pair it for wireless debugging), then try again.")
    return None, ToolResult(ok=False, content="", error="More than one phone is attached; say which "
                            f"with `serial`. {_describe(devs)}")


def _state_help(d: dict) -> str:
    s = d["state"]
    if s == "unauthorized":
        return (f"Phone {d['serial']} hasn't allowed this computer yet: the owner must tap "
                "'Allow' on the USB debugging prompt on the phone.")
    if s == "offline":
        return f"Phone {d['serial']} is offline: unplug and reconnect it."
    return f"Phone {d['serial']} isn't ready ({s})."


def _describe(devs: list[dict]) -> str:
    if not devs:
        return "No phones are attached."
    return "Attached: " + "; ".join(f"{d['serial']} ({d['model'] or '?'}, {d['state']})" for d in devs) + "."


def _notice(p: _Phone, what: str) -> None:
    """The phone-side "being controlled" notice: an ongoing notification for two
    minutes after each action: the Namma app's own when it's installed, otherwise the
    shell's `cmd notification` (Android 10+). Best effort; never blocks the action."""
    from namma_agent.config import assistant_name
    name = assistant_name()
    body = f"{name} on your computer is controlling this phone over ADB: {what}. Unplug USB to stop."
    try:
        listed = p.shell("pm", "list", "packages", "com.namma.agent", timeout=5).stdout or ""
        apps = [pkg for pkg in ("com.namma.agent", "com.namma.agent.debug") if f"package:{pkg}\n" in listed + "\n"]
        for pkg in apps:      # the app's own notice (its receiver only accepts the shell)
            p.shell("am", "broadcast", "-a", "com.namma.agent.ADB_CONTROL", "-p", pkg,
                    "--es", "what", shlex.quote(what), timeout=5)
        if not apps:          # no app: the shell's own notification instead
            p.shell("cmd", "notification", "post", "-S", "bigtext", "-t",
                    shlex.quote(f"{name} is using this phone"), NOTICE_TAG, shlex.quote(body), timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


# ── the screen as text ───────────────────────────────────────────────────────

def compact_tree(xml_text: str, limit: int = 150) -> list[dict]:
    """uiautomator XML → visible elements worth acting on: text or description,
    a resource id, or clickable; each with its centre point. Password fields are
    shown as such without their text."""
    start = xml_text.find("<?xml")
    if start < 0:
        start = xml_text.find("<hierarchy")
    end = xml_text.rfind("</hierarchy>")
    if start < 0 or end < 0:
        return []
    root = ET.fromstring(xml_text[start:end + len("</hierarchy>")])
    out: list[dict] = []
    for n in root.iter("node"):
        a = n.attrib
        m = _BOUNDS.match(a.get("bounds", ""))
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        if x2 <= x1 or y2 <= y1:
            continue
        text = (a.get("text") or "").strip()
        desc = (a.get("content-desc") or "").strip()
        rid = (a.get("resource-id") or "").split("/")[-1]
        clickable = a.get("clickable") == "true" or a.get("long-clickable") == "true"
        editable = a.get("class", "").endswith("EditText")
        if not (text or desc or clickable or editable):
            continue
        if a.get("password") == "true":
            text = "[password field]"
        out.append({"text": text[:120], "desc": desc[:120], "id": rid, "kind": a.get("class", "").split(".")[-1],
                    "x": (x1 + x2) // 2, "y": (y1 + y2) // 2, "clickable": clickable, "editable": editable,
                    "package": a.get("package", "")})
        if len(out) >= limit:
            break
    return out


def format_tree(nodes: list[dict]) -> str:
    if not nodes:
        return "The screen has no readable elements (it may be a game, a video or a protected screen): take a screenshot."
    pkgs = sorted({n["package"] for n in nodes if n["package"]})
    lines = [f"App: {', '.join(pkgs) or '?'}. Elements (tap at x,y):"]
    for n in nodes:
        label = n["text"] or n["desc"] or n["id"] or n["kind"]
        tags = [t for t, on in (("button", n["clickable"]), ("field", n["editable"])) if on]
        extra = f" id={n['id']}" if n["id"] and n["id"] != label else ""
        lines.append(f"- \"{label}\" ({n['kind']}{', ' + ', '.join(tags) if tags else ''}) at {n['x']},{n['y']}{extra}")
    return "\n".join(lines)


def find_node(nodes: list[dict], target: str) -> Optional[dict]:
    """Exact text/description first, then contains; clickable ones preferred."""
    t = target.strip().lower()
    if not t:
        return None
    def score(n):
        for field in ("text", "desc", "id"):
            v = n[field].lower()
            if v == t:
                return 0 if n["clickable"] else 1
        if any(t in n[f].lower() for f in ("text", "desc")):
            return 2 if n["clickable"] else 3
        return None
    ranked = sorted((s, i, n) for i, n in enumerate(nodes) if (s := score(n)) is not None)
    return ranked[0][2] if ranked else None


def _dump(p: _Phone) -> tuple[Optional[list[dict]], str]:
    r = _run(p.argv("exec-out", "uiautomator", "dump", "/dev/tty"), timeout=30)
    out = r.stdout or ""
    if "<hierarchy" not in out:
        # Some phones won't dump to the tty: dump to a file and read it back.
        p.shell("uiautomator", "dump", "/sdcard/window_dump.xml", timeout=30)
        out = p.shell("cat", "/sdcard/window_dump.xml").stdout or ""
        p.shell("rm", "-f", "/sdcard/window_dump.xml")
    if "<hierarchy" not in out:
        return None, ("Couldn't read the screen's elements (uiautomator failed: "
                      f"{(r.stderr or out).strip()[:200] or 'no output'}). Take a screenshot instead.")
    try:
        return compact_tree(out), ""
    except ET.ParseError as exc:
        return None, f"The screen dump couldn't be read ({exc}). Take a screenshot instead."


def input_text_arg(text: str) -> Optional[str]:
    """The argument for `input text`: spaces as %s, quoted for the phone's shell.
    None when the text has characters `input text` can't type (non-ASCII)."""
    if any(ord(c) > 126 or (ord(c) < 32 and c not in "\n") for c in text):
        return None
    return shlex.quote(text.replace("%", "\\%").replace(" ", "%s"))


# ── handlers ─────────────────────────────────────────────────────────────────

def _devices(args: dict) -> ToolResult:
    adb = find_adb()
    if not adb:
        return ToolResult(ok=False, content="", error=_NO_ADB)
    try:
        devs = parse_devices(_run([adb, "devices", "-l"]).stdout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return ToolResult(ok=False, content="", error=f"adb didn't answer: {exc}")
    return ToolResult(ok=True, content=_describe(devs), data={"devices": devs})


def _screenshot(args: dict) -> ToolResult:
    p, err = _pick(args)
    if err:
        return err
    r = _run(p.argv("exec-out", "screencap", "-p"), binary=True, timeout=30)
    png = r.stdout or b""
    if not png.startswith(b"\x89PNG"):
        msg = (r.stderr or b"").decode("utf-8", "replace").strip()
        return ToolResult(ok=False, content="", error="The phone didn't return a screenshot"
                          + (f": {msg[:200]}" if msg else " (a protected screen shows as black or fails).") )
    out = Path(tempfile.gettempdir()) / f"namma_phone_{p.serial.replace(':', '_')}_{int(time.time())}.png"
    out.write_bytes(png)
    return ToolResult(ok=True, content=f"Phone screenshot saved to {out}", data={"path": str(out)},
                      provenance="untrusted")


def _screen_text(args: dict) -> ToolResult:
    p, err = _pick(args)
    if err:
        return err
    nodes, why = _dump(p)
    if nodes is None:
        return ToolResult(ok=False, content="", error=why)
    return ToolResult(ok=True, content=format_tree(nodes), data={"elements": nodes}, provenance="untrusted")


def _tap(args: dict) -> ToolResult:
    p, err = _pick(args)
    if err:
        return err
    target = str(args.get("text") or "").strip()
    if target:
        nodes, why = _dump(p)
        if nodes is None:
            return ToolResult(ok=False, content="", error=why)
        n = find_node(nodes, target)
        if not n:
            return ToolResult(ok=False, content="", error=f"Nothing on the screen matches \"{target}\". "
                              "Read the screen with android_screen_text and tap by x,y.")
        x, y, what = n["x"], n["y"], f"tapped \"{n['text'] or n['desc'] or n['id']}\""
    elif args.get("x") is not None and args.get("y") is not None:
        x, y, what = int(args["x"]), int(args["y"]), f"tapped {int(args['x'])},{int(args['y'])}"
    else:
        return ToolResult(ok=False, content="", error="Give either `text` or both `x` and `y`.")
    _notice(p, what)
    r = p.shell("input", "tap", str(x), str(y))
    return _done(r, what[:1].upper() + what[1:] + ".")


def _swipe(args: dict) -> ToolResult:
    p, err = _pick(args)
    if err:
        return err
    direction = str(args.get("direction") or "").lower()
    if direction:
        size = p.shell("wm", "size").stdout or ""
        m = re.search(r"(\d+)x(\d+)", size.splitlines()[-1] if size.strip() else "")
        w, h = (int(m.group(1)), int(m.group(2))) if m else (1080, 2000)
        cx, cy = w // 2, h // 2
        vec = {"up": (cx, int(h * .75), cx, int(h * .25)), "down": (cx, int(h * .25), cx, int(h * .75)),
               "left": (int(w * .8), cy, int(w * .2), cy), "right": (int(w * .2), cy, int(w * .8), cy)}.get(direction)
        if not vec:
            return ToolResult(ok=False, content="", error="direction must be up, down, left or right")
    else:
        try:
            vec = tuple(int(args[k]) for k in ("x1", "y1", "x2", "y2"))
        except (KeyError, TypeError, ValueError):
            return ToolResult(ok=False, content="", error="Give a direction, or x1, y1, x2 and y2.")
    ms = max(50, min(int(args.get("ms") or 300), 3000))
    what = f"swiped {direction or 'from %d,%d to %d,%d' % vec}"
    _notice(p, what)
    return _done(p.shell("input", "swipe", *map(str, vec), str(ms)), what[:1].upper() + what[1:] + ".")


def _type(args: dict) -> ToolResult:
    p, err = _pick(args)
    if err:
        return err
    text = str(args.get("text") or "")
    if not text:
        return ToolResult(ok=False, content="", error="Nothing to type.")
    arg = input_text_arg(text)
    if arg is None:
        return ToolResult(ok=False, content="", error="ADB can only type plain ASCII text; this has other "
                          "characters. Ask the owner to type it, or use the phone's own share/compose tools.")
    _notice(p, "typing")
    r = p.shell("input", "text", arg)
    if r.returncode == 0 and args.get("enter"):
        p.shell("input", "keyevent", "KEYCODE_ENTER")
    return _done(r, f"Typed {len(text)} characters" + (" and pressed Enter." if args.get("enter") else "."))


def _key(args: dict) -> ToolResult:
    p, err = _pick(args)
    if err:
        return err
    k = str(args.get("key") or "").lower().strip()
    if k not in KEYS:
        return ToolResult(ok=False, content="", error=f"Unknown key. Use one of: {', '.join(KEYS)}.")
    _notice(p, f"pressed {k}")
    r = p.shell("cmd", "statusbar", "expand-notifications") if k == "notifications" else \
        p.shell("input", "keyevent", KEYS[k])
    return _done(r, f"Pressed {k}.")


def _launch(args: dict) -> ToolResult:
    p, err = _pick(args)
    if err:
        return err
    pkg = str(args.get("package") or "").strip()
    if not _PACKAGE.match(pkg):
        return ToolResult(ok=False, content="", error="`package` must be an app's package name, e.g. "
                          "com.android.settings. List them with `adb shell pm list packages`.")
    _notice(p, f"opened {pkg}")
    r = p.shell("monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1")
    if "No activities found" in (r.stdout or "") + (r.stderr or ""):
        return ToolResult(ok=False, content="", error=f"{pkg} isn't installed or has no launcher screen.")
    return _done(r, f"Opened {pkg}.")


def _connect(args: dict) -> ToolResult:
    adb = find_adb()
    if not adb:
        return ToolResult(ok=False, content="", error=_NO_ADB)
    hp = str(args.get("address") or "").strip()
    if not _HOSTPORT.match(hp):
        return ToolResult(ok=False, content="", error="`address` must be host:port, as the phone's "
                          "Wireless debugging screen shows it.")
    r = _run([adb, "connect", hp])
    out = (r.stdout or r.stderr or "").strip()
    if "connected to" in out and "cannot" not in out:
        return ToolResult(ok=True, content=f"Connected to {hp}.")
    return ToolResult(ok=False, content="", error=f"adb couldn't connect: {out[:200]}. If the phone isn't paired "
                      "yet, the owner runs `adb pair <ip:port>` with the code the phone shows.")


def _done(r: subprocess.CompletedProcess, ok_text: str) -> ToolResult:
    if r.returncode == 0 and "Exception" not in (r.stderr or "") and "INJECT_EVENTS" not in (r.stderr or ""):
        return ToolResult(ok=True, content=ok_text)
    err = (r.stderr or r.stdout or "").strip()
    if "INJECT_EVENTS" in err:
        return ToolResult(ok=False, content="", error="The phone blocks input from ADB. On Xiaomi phones the "
                          "owner turns on Developer options → USB debugging (Security settings), then tries again.")
    return ToolResult(ok=False, content="", error=f"adb failed: {err[:300] or 'no output'}")


_SERIAL = {"serial": {"type": "string", "description": "which phone (from android_devices); optional when only one is attached"}}


def register(registry: ToolRegistry) -> None:
    registry.register("android_devices", "List Android phones attached to this computer over ADB (USB or Wi-Fi).",
                      {"type": "object", "properties": {}}, _devices, category=CATEGORY)
    registry.register("android_screenshot", "Take a screenshot of an attached Android phone and look at it.",
                      {"type": "object", "properties": dict(_SERIAL)}, _screenshot, category=UNTRUSTED)
    registry.register("android_screen_text",
                      "Read the attached Android phone's current screen as a list of elements with tap points "
                      "(cheaper than a screenshot; use before tapping).",
                      {"type": "object", "properties": dict(_SERIAL)}, _screen_text, category=UNTRUSTED)
    registry.register("android_tap", "Tap on the attached Android phone: by element text (preferred) or x,y.", {
        "type": "object", "properties": {**_SERIAL,
            "text": {"type": "string", "description": "the element's text or description to tap"},
            "x": {"type": "integer"}, "y": {"type": "integer"}},
    }, _tap, destructive=True, category=CATEGORY)
    registry.register("android_swipe", "Swipe or scroll on the attached Android phone.", {
        "type": "object", "properties": {**_SERIAL,
            "direction": {"type": "string", "enum": ["up", "down", "left", "right"],
                          "description": "finger direction: 'up' scrolls the page down"},
            "x1": {"type": "integer"}, "y1": {"type": "integer"}, "x2": {"type": "integer"}, "y2": {"type": "integer"},
            "ms": {"type": "integer", "description": "duration, 50-3000 ms"}},
    }, _swipe, destructive=True, category=CATEGORY)
    registry.register("android_type", "Type text into the focused field on the attached Android phone (ASCII only).", {
        "type": "object", "properties": {**_SERIAL, "text": {"type": "string"},
            "enter": {"type": "boolean", "description": "press Enter after typing"}},
        "required": ["text"],
    }, _type, destructive=True, category=CATEGORY)
    registry.register("android_key", "Press a key on the attached Android phone (back, home, recents, enter…).", {
        "type": "object", "properties": {**_SERIAL, "key": {"type": "string", "enum": list(KEYS)}},
        "required": ["key"],
    }, _key, destructive=True, category=CATEGORY)
    registry.register("android_launch", "Open an app on the attached Android phone by its package name.", {
        "type": "object", "properties": {**_SERIAL, "package": {"type": "string"}},
        "required": ["package"],
    }, _launch, destructive=True, category=CATEGORY)
    registry.register("android_connect",
                      "Attach a phone over Wi-Fi that the owner already paired for wireless debugging (host:port).", {
        "type": "object", "properties": {"address": {"type": "string", "description": "ip:port"}},
        "required": ["address"],
    }, _connect, destructive=True, category=CATEGORY)
