"""Phase 26.5: the agent's hands on Windows — real mouse and keyboard input.

Everything goes through ``SendInput``:

* **absolute moves** over the whole virtual desktop (``MOUSEEVENTF_ABSOLUTE |
  MOUSEEVENTF_VIRTUALDESK``, 0–65535 across ``SM_*VIRTUALSCREEN``), so a point is exact on any
  monitor at any scaling, also one left of or above the primary;
* **motion at the chosen Action speed** (Skydive's names): Deliberate / Balanced / Fast =
  eased paths of 24 / 12 / 1 move events over ~450 / 200 / 0 ms; a drag sends moves the
  whole way (some apps ignore a jump);
* **typing** one ``KEYEVENTF_UNICODE`` character per call, 15 ms apart (26.0: batches lost
  characters in Windows 11 Notepad, 0/3; this was 3/3), Enter for a newline, Tab for a tab;
  before each character it stops if the user typed, clicked or moved the mouse, or another
  window came to the front (Freefall's check);
* **every event is tagged** ``dwExtraInfo = 0x4E414D41`` ("NAMA"), so 26.6's hooks can tell
  the agent's input from the user's;
* **key rules**: some chords are never sent (lock, the power menu, Task Manager, Ctrl+Alt+Del),
  some always ask first (close a window or app, Run) — :func:`key_rule`;
* **admin windows**: Windows blocks input from a normal process into an elevated one (UIPI),
  silently; :func:`check_uipi` says so up front instead;
* **focus**: :func:`bring_to_front` tries the ways that can work while another app is in front
  and reports which did, or says to ask the user to click the window.

The pure parts (maths, paths, rules) run on every OS and are what the tests cover.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)

TAG = 0x4E414D41                      # "NAMA": every event the agent injects carries it
SPEEDS = {"deliberate": (24, 0.45), "balanced": (12, 0.20), "fast": (1, 0.0)}
DEFAULT_SPEED = "balanced"
DRAG_MIN_STEPS, DRAG_MIN_S = 12, 0.15
CHAR_GAP = 0.015                      # seconds between typed characters
MAX_TYPE = 1000                       # characters in one go; longer is refused
MOUSE_SLACK = 6                       # pixels the cursor may drift before it counts as the user's

IS_WIN = os.name == "nt"


class InputError(RuntimeError):
    pass


class Interrupted(InputError):
    """The user did something while the agent was typing or moving: it stopped."""


# ── speed ─────────────────────────────────────────────────────────────────────

_speed_cache: dict = {"at": 0.0, "value": DEFAULT_SPEED}


def speed() -> str:
    """The Action speed from config (``doom.action_speed``), re-read every 30 s."""
    now = time.time()
    if now - _speed_cache["at"] > 30:
        value = DEFAULT_SPEED
        try:
            from namma_agent.config import load_config
            value = str(((load_config() or {}).get("doom") or {}).get("action_speed") or DEFAULT_SPEED).lower()
        except Exception:  # noqa: BLE001
            pass
        _speed_cache.update(at=now, value=value if value in SPEEDS else DEFAULT_SPEED)
    return _speed_cache["value"]


def glide_ms(name: Optional[str] = None) -> int:
    """How long the agent's on-screen cursor glides at this speed (26.3's layer uses it)."""
    return int(round(SPEEDS.get(name or speed(), SPEEDS[DEFAULT_SPEED])[1] * 1000))


# ── pure helpers ──────────────────────────────────────────────────────────────

def normalize(x: float, y: float, vx: int, vy: int, vw: int, vh: int) -> tuple[int, int]:
    """A physical point → SendInput's 0–65535 absolute coordinates over the virtual desktop
    (whose top-left may be negative when a monitor sits left of or above the primary)."""
    if vw <= 1 or vh <= 1:
        raise InputError("The screen size is unknown.")
    nx = round((float(x) - vx) * 65535 / (vw - 1))
    ny = round((float(y) - vy) * 65535 / (vh - 1))
    return max(0, min(65535, nx)), max(0, min(65535, ny))


def ease(t: float) -> float:
    """Ease in and out (smootherstep): slow start, quick middle, gentle landing."""
    t = max(0.0, min(1.0, t))
    return t * t * t * (t * (t * 6 - 15) + 10)


def path(start: tuple[float, float], end: tuple[float, float], name: str = DEFAULT_SPEED,
         min_steps: int = 0) -> list[tuple[int, int]]:
    """The move events from ``start`` to ``end`` at a speed; the last one is exactly ``end``."""
    steps = max(SPEEDS.get(name, SPEEDS[DEFAULT_SPEED])[0], min_steps, 1)
    sx, sy = start
    ex, ey = end
    out = []
    for i in range(1, steps + 1):
        k = ease(i / steps)
        out.append((int(round(sx + (ex - sx) * k)), int(round(sy + (ey - sy) * k))))
    out[-1] = (int(round(ex)), int(round(ey)))
    return out


def duration(name: str = DEFAULT_SPEED, minimum: float = 0.0) -> float:
    return max(SPEEDS.get(name, SPEEDS[DEFAULT_SPEED])[1], minimum)


ALIASES = {"control": "ctrl", "escape": "esc", "return": "enter", "windows": "win", "super": "win",
           "cmd": "win", "meta": "win", "del": "delete", "ins": "insert", "pgup": "pageup",
           "pgdn": "pagedown", "spacebar": "space", "option": "alt"}
MODIFIERS = ("ctrl", "alt", "shift", "win")

VK = {"enter": 0x0D, "tab": 0x09, "esc": 0x1B, "backspace": 0x08, "delete": 0x2E, "insert": 0x2D,
      "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23,
      "pageup": 0x21, "pagedown": 0x22, "space": 0x20, "ctrl": 0x11, "alt": 0x12, "shift": 0x10,
      "win": 0x5B, "capslock": 0x14, "printscreen": 0x2C, "menu": 0x5D,
      **{f"f{i}": 0x6F + i for i in range(1, 25)}}
#: Keys that need KEYEVENTF_EXTENDEDKEY (else apps read the numpad's twin).
EXTENDED = {0x26, 0x28, 0x25, 0x27, 0x24, 0x23, 0x21, 0x22, 0x2E, 0x2D, 0x5B, 0x5D}
MOUSE_BUTTONS = ("left", "right", "middle")


def parse_chord(spec: str) -> list[str]:
    """``Ctrl + Shift + s`` → ``['ctrl', 'shift', 's']``; raises on an unknown key."""
    parts = [ALIASES.get(p, p) for p in (s.strip().lower() for s in str(spec or "").replace(" ", "").split("+")) if p]
    if not parts:
        raise InputError("Name a key, for example enter, tab, esc or ctrl+s.")
    *mods, key = parts
    for m in mods:
        if m not in MODIFIERS:
            raise InputError(f"'{m}' can't hold down another key: modifiers are ctrl, alt, shift and win.")
    if len(set(mods)) != len(mods):
        raise InputError("A modifier is named twice.")
    if key not in VK and not (len(key) == 1 and (key.isalnum() or key in ",.;/'[]\\-=`")):
        raise InputError(f"'{key}' isn't a key I can press. Keys: letters, digits, {', '.join(sorted(VK))}.")
    return parts


def vk_of(key: str) -> int:
    if key in VK:
        return VK[key]
    if len(key) == 1 and key.isalnum():
        return ord(key.upper())
    oem = {";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
           "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE}
    if key in oem:
        return oem[key]
    raise InputError(f"unknown key {key!r}")


#: Never sent, whatever the model says (the user's session, the power menu, Task Manager).
BLOCKED = {
    ("win", "l"): "Win+L locks the computer",
    ("win", "x"): "Win+X opens the power menu (sign out, shut down)",
    ("ctrl", "alt", "delete"): "Ctrl+Alt+Del is the security screen",
    ("ctrl", "alt", "end"): "Ctrl+Alt+End is the security screen in a remote session",
    ("ctrl", "shift", "esc"): "Ctrl+Shift+Esc opens Task Manager",
}
#: Always ask first: they close something or run a command.
CONFIRM = {
    ("alt", "f4"): "Alt+F4 closes the window",
    ("ctrl", "w"): "Ctrl+W closes a tab or window",
    ("ctrl", "q"): "Ctrl+Q quits the app",
    ("win", "r"): "Win+R opens Run",
    ("ctrl", "shift", "w"): "Ctrl+Shift+W closes a window",
}


def key_rule(spec: str, *, messaging_text: bool = False, desktop_front: bool = False) -> tuple[str, str]:
    """("block" | "confirm" | "ok", why) for a chord.

    The Windows key is allowed alone (Start) and with a letter or digit, except the blocked
    ones; Alt+F4 with the desktop in front is the shut-down dialog, so it's blocked there.
    ``messaging_text``: Enter in a messaging app's text field sends a message, so it asks."""
    parts = parse_chord(spec)
    mods, key = sorted(parts[:-1], key=MODIFIERS.index), parts[-1]
    combo = tuple([*mods, key])
    if combo in BLOCKED:
        return "block", BLOCKED[combo] + "; I never press it."
    if "win" in mods:
        if not (len(key) == 1 and key.isalnum()) or len(mods) > 1:
            return "block", "With the Windows key only a letter or digit is allowed (or Win alone)."
    if combo == ("alt", "f4") and desktop_front:
        return "block", "Alt+F4 on the desktop opens the shut-down dialog; I never press it there."
    if combo in CONFIRM:
        return "confirm", CONFIRM[combo] + "."
    if combo == ("win",) or (len(parts) == 1 and key == "win"):
        return "ok", ""
    if key == "enter" and not mods and messaging_text:
        return "confirm", "Enter in a messaging app sends the message."
    return "ok", ""


def utf16_units(text: str) -> list[int]:
    """The UTF-16 code units KEYEVENTF_UNICODE needs (emoji and rare scripts are two)."""
    data = text.encode("utf-16-le", "surrogatepass")
    return [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]


def check_type_length(text: str) -> None:
    if len(text) > MAX_TYPE:
        raise InputError(f"That's {len(text):,} characters; I type at most {MAX_TYPE:,} at a time. "
                         "Split it into parts.")


# ── Windows ───────────────────────────────────────────────────────────────────

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    ULONG_PTR = ctypes.c_size_t

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    class _POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetAncestor.restype = wintypes.HWND
    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.WindowFromPoint.restype = wintypes.HWND
    _user32.WindowFromPoint.argtypes = [_POINT]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    _advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                              ctypes.POINTER(wintypes.DWORD)]
    _advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    _advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    _advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

_MOUSE, _KEYBOARD = 0, 1
_KEYUP, _UNICODE, _EXTENDED = 0x0002, 0x0004, 0x0001
_MOVE, _ABSOLUTE, _VIRTUALDESK = 0x0001, 0x8000, 0x4000
_WHEEL, _HWHEEL = 0x0800, 0x1000
_BUTTON = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
VK_PACKET = 0xE7

_held: set = set()                    # keys and buttons held down by `hold`, released at the end
#: 26.6: set by the hooks (desktop_screen.pause) the moment the user steps in; cleared on Resume.
user_in = threading.Event()
#: 26.6: the displays changed during an action: positions from before are stale.
display_changed = threading.Event()


def _check_hooks() -> None:
    if user_in.is_set():
        raise Interrupted("You started using the computer, so I stopped. Tell me when to go on.")
    if display_changed.is_set():
        raise Interrupted("The screen layout changed, so I stopped. Look at the screen again first.")
_lock = threading.RLock()


def _dpi_aware() -> None:
    try:   # per-monitor v2 for this thread: physical pixels, as frames and UIA give them
        _user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:  # noqa: BLE001
        pass


def _send(*inputs) -> None:
    arr = (_INPUT * len(inputs))(*inputs)
    if _user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT)) != len(inputs):
        raise InputError("Windows refused the input (the window in front may run as administrator, "
                         "or the screen is locked).")


def _key(vk: int = 0, up: bool = False, unit: int = 0) -> "_INPUT":
    flags = (_UNICODE if unit else 0) | (_KEYUP if up else 0) | (_EXTENDED if vk in EXTENDED else 0)
    ki = _KEYBDINPUT(wVk=0 if unit else vk, wScan=unit, dwFlags=flags, time=0, dwExtraInfo=TAG)
    return _INPUT(type=_KEYBOARD, u=_INPUTUNION(ki=ki))


def _mouse(flags: int, data: int = 0, dx: int = 0, dy: int = 0) -> "_INPUT":
    mi = _MOUSEINPUT(dx=dx, dy=dy, mouseData=ctypes.c_ulong(data & 0xFFFFFFFF).value, dwFlags=flags,
                     time=0, dwExtraInfo=TAG)
    return _INPUT(type=_MOUSE, u=_INPUTUNION(mi=mi))


def virtual_screen() -> tuple[int, int, int, int]:
    """(x, y, width, height) of the whole virtual desktop, in physical pixels."""
    _dpi_aware()
    m = _user32.GetSystemMetrics
    return m(76), m(77), m(78), m(79)


def cursor() -> tuple[int, int]:
    _dpi_aware()
    p = _POINT()
    _user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def _move_event(x: int, y: int) -> "_INPUT":
    nx, ny = normalize(x, y, *virtual_screen())
    return _mouse(_MOVE | _ABSOLUTE | _VIRTUALDESK, dx=nx, dy=ny)


def move(x: int, y: int, name: Optional[str] = None, *, min_steps: int = 0, min_s: float = 0.0,
         guard: Optional["Guard"] = None, stoppable: bool = True) -> None:
    """Move the real cursor to (x, y) along an eased path at the Action speed. ``stoppable``:
    stop part-way if the user takes the mouse (26.6); a drag with the button down never does."""
    name = name or speed()
    pts = path(cursor(), (x, y), name, min_steps=min_steps)
    gap = duration(name, min_s) / len(pts) if len(pts) > 1 else 0.0
    for px, py in pts:
        if stoppable:
            _check_hooks()             # the user took the mouse: don't fight them for it
        _send(_move_event(px, py))
        if guard:
            guard.moved_to(px, py)
        if gap:
            time.sleep(gap)


def click(x: int, y: int, button: str = "left", count: int = 1, name: Optional[str] = None) -> None:
    move(x, y, name)
    _check_hooks()
    down, up = _BUTTON[button]
    for i in range(max(1, count)):
        _send(_mouse(down), _mouse(up))
        if i + 1 < count:
            time.sleep(0.05)


def drag(x0: int, y0: int, x1: int, y1: int, button: str = "left", name: Optional[str] = None) -> None:
    """Press at (x0, y0), move the whole way (at least 12 events over 0.15 s), release."""
    move(x0, y0, name)
    _check_hooks()
    down, up = _BUTTON[button]
    _send(_mouse(down))
    try:
        time.sleep(0.05)
        # Held: finish the drag's moves (dropping part-way could drop it in the wrong place).
        move(x1, y1, name, min_steps=DRAG_MIN_STEPS, min_s=DRAG_MIN_S, stoppable=False)
        time.sleep(0.05)
    finally:
        _send(_mouse(up))


def scroll(x: int, y: int, amount: int, horizontal: bool = False, name: Optional[str] = None) -> None:
    """``amount`` notches: + scrolls down (or right), - up (or left)."""
    move(x, y, name)
    if horizontal:
        _send(_mouse(_HWHEEL, 120 * int(amount)))
    else:
        _send(_mouse(_WHEEL, -120 * int(amount)))


def press(spec: str) -> None:
    """Press a chord (all down in order, all up in reverse). Callers check :func:`key_rule`."""
    parts = parse_chord(spec)
    held = [m for m in MODIFIERS if m in _held and m not in parts]
    rule, why = key_rule("+".join([*held, *parts]))       # a held Win + "l" is still Win+L
    if rule == "block":
        raise InputError(why)
    codes = [vk_of(p) for p in parts]
    _send(*[_key(c) for c in codes], *[_key(c, up=True) for c in reversed(codes)])


def hold(what: str) -> None:
    """Hold a key or mouse button down until :func:`release` (Freefall's set)."""
    w = ALIASES.get(str(what).lower(), str(what).lower())
    with _lock:
        if w in MOUSE_BUTTONS:
            _send(_mouse(_BUTTON[w][0]))
        else:
            parse_chord(w)
            mods = [m for m in MODIFIERS if m in _held]
            if mods and w not in MODIFIERS and key_rule("+".join([*mods, w]))[0] == "block":
                raise InputError(key_rule("+".join([*mods, w]))[1])
            _send(_key(vk_of(w)))
        _held.add(w)


def release(what: str = "") -> list[str]:
    """Release one held key/button, or all of them (always done when a run ends or stops)."""
    w = ALIASES.get(str(what).lower(), str(what).lower()) if what else ""
    with _lock:
        names = [w] if w else sorted(_held)
        for n in names:
            if n not in _held:
                continue
            if n in MOUSE_BUTTONS:
                _send(_mouse(_BUTTON[n][1]))
            else:
                _send(_key(vk_of(n), up=True))
            _held.discard(n)
        return names


# ── the user stays in charge while typing ─────────────────────────────────────

class Guard:
    """Freefall's check before each character: stop if the user typed, clicked or moved the
    mouse, or another window came to the front. 26.6's hooks see the user exactly (``user_in``);
    key states, the cursor and the foreground window are checked too (and alone without them)."""

    def __init__(self, target_root: int = 0) -> None:
        self.target = int(target_root or 0)
        self.pos = cursor()
        self.baseline = self._down()            # keys already held (e.g. the Doom shortcut)

    @staticmethod
    def _down() -> set:
        get = _user32.GetAsyncKeyState
        return {vk for vk in range(1, 0xFF) if vk != VK_PACKET and get(vk) & 0x8000}

    def moved_to(self, x: int, y: int) -> None:
        self.pos = (x, y)

    def check(self) -> None:
        _check_hooks()                          # 26.6: the hooks saw the user, exactly
        now = self._down()
        self.baseline &= now                    # a key let go counts again when pressed anew
        fresh = now - self.baseline
        if fresh:
            raise Interrupted("You pressed a key or clicked, so I stopped typing. Tell me when to go on.")
        x, y = cursor()
        if abs(x - self.pos[0]) > MOUSE_SLACK or abs(y - self.pos[1]) > MOUSE_SLACK:
            raise Interrupted("You moved the mouse, so I stopped. Tell me when to go on.")
        if self.target:
            fg = root_of(_user32.GetForegroundWindow() or 0)
            if fg and fg != self.target:
                raise Interrupted("Another window came to the front, so I stopped typing there.")


def type_text(text: str, target_root: int = 0, gap: float = CHAR_GAP,
              on_progress: Optional[Callable[[int], None]] = None) -> int:
    """Type ``text`` into whatever has focus, one character per call. Returns how many were
    typed; raises :class:`Interrupted` (with how far it got) if the user stepped in."""
    check_type_length(text)
    if any(m in _held for m in MODIFIERS):
        raise InputError("A modifier key is held down (hold); release it before typing.")
    guard = Guard(target_root)
    done = 0
    for ch in text:
        guard.check()
        if ch == "\r":
            done += 1
            continue
        if ch == "\n":
            _send(_key(VK["enter"]), _key(VK["enter"], up=True))
        elif ch == "\t":
            _send(_key(VK["tab"]), _key(VK["tab"], up=True))
        else:              # both halves of an emoji go in one call, so they arrive together
            _send(*[e for unit in utf16_units(ch) for e in (_key(unit=unit), _key(unit=unit, up=True))])
        done += 1
        if on_progress:
            on_progress(done)
        time.sleep(gap)
    return done


# ── windows: who's in front, admin windows, focus ─────────────────────────────

def root_of(hwnd: int) -> int:
    if not hwnd:
        return 0
    return int(_user32.GetAncestor(wintypes.HWND(hwnd), 2) or 0)     # GA_ROOT


def foreground() -> int:
    return root_of(int(_user32.GetForegroundWindow() or 0))


def pid_of(hwnd: int) -> int:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value)


def window_at(x: int, y: int) -> int:
    _dpi_aware()
    return root_of(int(_user32.WindowFromPoint(_POINT(int(x), int(y))) or 0))


def class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256)
    return buf.value


def desktop_in_front() -> bool:
    """The desktop or taskbar is the foreground (Alt+F4 there is the shut-down dialog)."""
    fg = foreground()
    return bool(fg) and class_name(fg) in ("Progman", "WorkerW", "Shell_TrayWnd")


_INTEGRITY = {0x0000: "untrusted", 0x1000: "low", 0x2000: "medium", 0x2100: "medium+",
              0x3000: "high", 0x4000: "system"}


def integrity(pid: int = 0) -> int:
    """A process's integrity level RID (0x2000 medium, 0x3000 high = admin); -1 unknown."""
    PROCESS_QUERY_LIMITED_INFORMATION, TOKEN_QUERY, TokenIntegrityLevel = 0x1000, 0x0008, 25
    if pid:
        hp = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not hp:
            return -1
    else:
        hp = _kernel32.GetCurrentProcess()
    tok = wintypes.HANDLE()
    try:
        if not _advapi32.OpenProcessToken(hp, TOKEN_QUERY, ctypes.byref(tok)):
            return -1
        try:
            need = wintypes.DWORD()
            _advapi32.GetTokenInformation(tok, TokenIntegrityLevel, None, 0, ctypes.byref(need))
            buf = ctypes.create_string_buffer(need.value or 64)
            if not _advapi32.GetTokenInformation(tok, TokenIntegrityLevel, buf, len(buf), ctypes.byref(need)):
                return -1
            sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]       # TOKEN_MANDATORY_LABEL.Label.Sid
            n = _advapi32.GetSidSubAuthorityCount(ctypes.c_void_p(sid))[0]
            return int(_advapi32.GetSidSubAuthority(ctypes.c_void_p(sid), n - 1)[0])
        finally:
            _kernel32.CloseHandle(tok)
    finally:
        if pid:
            _kernel32.CloseHandle(hp)


ADMIN_MESSAGE = ("That window runs as administrator; I can't control it from here (Windows blocks "
                 "it). Ask the user to do this step, or to run me as administrator.")


def uipi_blocked(target_level: int, own_level: int) -> bool:
    """Windows drops input from a lower integrity level into a higher one (UIPI)."""
    return target_level >= 0 and own_level >= 0 and target_level > own_level


def check_uipi(hwnd: int) -> None:
    if not IS_WIN or not hwnd:
        return
    if uipi_blocked(integrity(pid_of(root_of(hwnd) or hwnd)), integrity(0)):
        raise InputError(ADMIN_MESSAGE)


#: What worked the last times (the live check reads it): strategy → [tries, successes].
focus_stats: dict = {}


def _note(strategy: str, ok: bool) -> None:
    s = focus_stats.setdefault(strategy, [0, 0])
    s[0] += 1
    s[1] += int(ok)


def bring_to_front(hwnd: int, *, allow_click: bool = False, wait: float = 0.25) -> str:
    """Make ``hwnd`` the foreground window. 26.0 found ``SetForegroundWindow``,
    ``AttachThreadInput`` and an Alt tap all fail while another app is in front, so try, in
    order: already in front; UIA ``SetFocus``; ``SetForegroundWindow``; minimise + restore; a
    real click on its title bar (``allow_click``: only when real input is wanted anyway).
    Returns the strategy that worked; raises :class:`InputError` when none did."""
    root = root_of(hwnd) or hwnd
    if foreground() == root:
        return "already"

    def ok() -> bool:
        time.sleep(wait)
        return foreground() == root

    tries: list[tuple[str, Callable[[], None]]] = []

    def uia() -> None:
        from namma_agent.core import uia_native
        uia_native.call("focus", handle=int(root), path="", timeout=5)

    def plain() -> None:
        _user32.SetForegroundWindow(wintypes.HWND(root))

    def min_restore() -> None:
        if _user32.IsIconic(wintypes.HWND(root)):
            _user32.ShowWindow(wintypes.HWND(root), 9)          # SW_RESTORE
        else:
            _user32.ShowWindow(wintypes.HWND(root), 6)          # SW_MINIMIZE
            time.sleep(0.15)
            _user32.ShowWindow(wintypes.HWND(root), 9)
        _user32.SetForegroundWindow(wintypes.HWND(root))

    def title_click() -> None:
        r = _RECT()
        _dpi_aware()
        _user32.GetWindowRect(wintypes.HWND(root), ctypes.byref(r))
        x, y = (r.left + r.right) // 2, r.top + 12
        if window_at(x, y) != root:
            raise InputError("its title bar is covered")
        click(x, y)

    tries += [("uia_setfocus", uia), ("set_foreground", plain), ("minimise_restore", min_restore)]
    if allow_click:
        tries.append(("title_click", title_click))
    for name, fn in tries:
        try:
            fn()
            good = ok()
        except Exception as exc:  # noqa: BLE001 — a strategy that errors just didn't work
            logger.debug("[input] focus %s failed: %s", name, exc)
            good = False
        _note(name, good)
        if good:
            logger.info("[input] brought %s to the front by %s", root, name)
            return name
    raise InputError("Windows wouldn't bring that window to the front. Ask the user to click it once, "
                     "then try again (I won't type into the wrong window).")


def release_all() -> None:
    """Let go of anything held (a stop, the end of a run, a crash)."""
    try:
        release()
    except Exception:  # noqa: BLE001
        pass


__all__ = ["TAG", "SPEEDS", "normalize", "ease", "path", "parse_chord", "key_rule", "utf16_units",
           "check_type_length", "InputError", "Interrupted", "speed", "glide_ms", "uipi_blocked"]
