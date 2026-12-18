"""Desktop use, second half: see a window and act at a point on it.

The accessibility tree (core/desktop_control.py) is the first choice: it names each
element and acts without moving the user's mouse. Many apps list very little there
(a Chrome window gave 12 elements), so, like computer use in Codex, ChatGPT and
Claude, the agent can also look at a screenshot and click, type, scroll or press a
key at a point on it. This module does that, with the user in charge:

* **Screenshots** of one window (or the whole screen), scaled to a long edge of at
  most ``MAX_EDGE``; the model's coordinates are in that picture and are mapped back
  to the screen here. ``zoom`` returns a part at full detail to look at.
* **Every action returns a fresh screenshot**, so the model sees the result without
  another step.
* **The mouse is the user's**: if it moved since the agent's last action, the user is
  using the computer, so the agent pauses (:class:`MouseMoved`) and asks.
* **Esc twice stops it** (Windows): a watcher runs while the agent is driving; two
  Esc presses within ``ESC_WINDOW`` seconds stop every desktop action and call the
  stop hooks (the server stops the running turns).
* **A border** around the screen says the agent is driving, with how to stop it. It
  goes away a few seconds after the last action.
* **Never a secret**: text that holds a vault value isn't typed.

Input: Windows through ``user32`` (SendInput), Linux through ``xdotool``, macOS
through ``cliclick`` when installed. Screenshots through Pillow's ``ImageGrab``.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from namma_agent.core.logger import logger

MAX_EDGE = 1366
ESC_WINDOW = 0.8          # two Esc presses within this many seconds stop the agent
STOP_HOLD = 60.0          # how long desktop actions stay refused after a stop
MOUSE_SLACK = 6           # pixels the cursor may drift before it counts as the user's
BORDER_LINGER = 6.0       # seconds the border stays after the last action
POINT_ACTIONS = ("click", "double_click", "right_click", "move", "scroll", "type", "press", "drag")

IS_WIN = os.name == "nt"
IS_MAC = platform.system() == "Darwin"


class ScreenError(RuntimeError):
    pass


class MouseMoved(ScreenError):
    pass


class Stopped(ScreenError):
    pass


_lock = threading.RLock()
#: handle → what the last screenshot of it mapped: left, top, scale, width, height
_frames: dict[int, dict] = {}
_state = {"cursor": None, "cursor_at": 0.0, "paused_until": 0.0, "stopped_at": 0.0,
          "last_action": 0.0}
_stop_hooks: list[Callable[[], None]] = []


# ── Windows: geometry, focus, input ───────────────────────────────────────────

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    class _POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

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

    _MOUSE, _KEYBOARD = 0, 1
    _KEYUP, _UNICODE = 0x0002, 0x0004
    _M = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010)}
    _WHEEL = 0x0800
    VK = {"enter": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B, "backspace": 0x08,
          "delete": 0x2E, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
          "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "space": 0x20,
          "ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B,
          **{f"f{i}": 0x6F + i for i in range(1, 13)}}

    def _dpi_aware() -> None:
        try:   # per-monitor v2 for this thread: real pixels, as the screenshot has them
            _user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:  # noqa: BLE001 — older Windows: system awareness is close enough
            pass

    def _send(*inputs) -> None:
        arr = (_INPUT * len(inputs))(*inputs)
        if _user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT)) != len(inputs):
            raise ScreenError("Windows refused the input (a window running as administrator "
                              "can't be driven from here).")

    def _key_input(vk: int = 0, up: bool = False, char: str = "") -> "_INPUT":
        ki = _KEYBDINPUT(wVk=0 if char else vk, wScan=ord(char) if char else 0,
                         dwFlags=(_UNICODE if char else 0) | (_KEYUP if up else 0), time=0, dwExtraInfo=0)
        return _INPUT(type=_KEYBOARD, u=_INPUTUNION(ki=ki))

    def _mouse_input(flags: int, data: int = 0) -> "_INPUT":
        mi = _MOUSEINPUT(dx=0, dy=0, mouseData=ctypes.c_ulong(data & 0xFFFFFFFF).value, dwFlags=flags,
                         time=0, dwExtraInfo=0)
        return _INPUT(type=_MOUSE, u=_INPUTUNION(mi=mi))


def window_rect(handle: int) -> Optional[tuple[int, int, int, int]]:
    """(left, top, right, bottom) in screen pixels, or None (whole screen / unknown)."""
    if not handle or not IS_WIN:
        return None
    _dpi_aware()
    r = _RECT()
    if not _user32.IsWindow(wintypes.HWND(handle)) or not _user32.GetWindowRect(wintypes.HWND(handle), ctypes.byref(r)):
        raise ScreenError("That window is gone. List the windows again.")
    if _user32.IsIconic(wintypes.HWND(handle)):
        _user32.ShowWindow(wintypes.HWND(handle), 9)      # SW_RESTORE
        time.sleep(0.25)
        _user32.GetWindowRect(wintypes.HWND(handle), ctypes.byref(r))
    # The visible frame: GetWindowRect also counts the invisible resize border and
    # shadow, which put a strip of whatever is behind the window into the picture.
    try:
        vis = _RECT()
        if ctypes.WinDLL("dwmapi").DwmGetWindowAttribute(
                wintypes.HWND(handle), 9, ctypes.byref(vis), ctypes.sizeof(vis)) == 0 \
                and vis.right > vis.left and vis.bottom > vis.top:
            return vis.left, vis.top, vis.right, vis.bottom
    except OSError:
        pass
    return r.left, r.top, r.right, r.bottom


def app_of(handle: int) -> str:
    """The process name behind a window ('notepad'), or ""."""
    if not handle or not IS_WIN:
        return ""
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(wintypes.HWND(handle), ctypes.byref(pid))
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    h = k32.OpenProcess(0x1000, False, pid.value)    # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return Path(buf.value).stem.lower()
        return ""
    finally:
        k32.CloseHandle(h)


def focus(handle: int) -> None:
    if not handle or not IS_WIN:
        return
    hwnd = wintypes.HWND(handle)
    if _user32.GetForegroundWindow() == handle:
        return
    # Windows only lets the foreground app hand focus over. Joining its input queue
    # for a moment makes ours count as the foreground's (no key press, so the app the
    # user was in doesn't open its menu).
    k32 = ctypes.WinDLL("kernel32")
    fg = _user32.GetForegroundWindow()
    fg_tid = _user32.GetWindowThreadProcessId(wintypes.HWND(fg), None) if fg else 0
    me = k32.GetCurrentThreadId()
    attached = bool(fg_tid) and fg_tid != me and _user32.AttachThreadInput(me, fg_tid, True)
    try:
        _user32.SetForegroundWindow(hwnd)
        _user32.BringWindowToTop(hwnd)
    finally:
        if attached:
            _user32.AttachThreadInput(me, fg_tid, False)
    time.sleep(0.15)
    if _user32.GetForegroundWindow() != handle:
        raise ScreenError("Windows wouldn't bring that window to the front. Ask the user to click "
                          "it once, then try again.")


def cursor() -> Optional[tuple[int, int]]:
    if IS_WIN:
        _dpi_aware()
        p = _POINT()
        if _user32.GetCursorPos(ctypes.byref(p)):
            return p.x, p.y
        return None
    if shutil.which("xdotool") and not IS_MAC:
        try:
            out = subprocess.run(["xdotool", "getmouselocation", "--shell"], capture_output=True,
                                 text=True, encoding="utf-8", errors="replace", timeout=3).stdout
            vals = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
            return int(vals["X"]), int(vals["Y"])
        except Exception:  # noqa: BLE001
            return None
    return None


# ── screenshots ───────────────────────────────────────────────────────────────

def _shots_dir() -> Path:
    from namma_agent.config import data_dir
    d = data_dir() / "screens"
    d.mkdir(parents=True, exist_ok=True)
    # keep the newest 40
    try:
        old = sorted(d.glob("*.png"), key=lambda p: p.stat().st_mtime)[:-40]
        for p in old:
            p.unlink(missing_ok=True)
    except OSError:
        pass
    return d


def _grab(bbox: Optional[tuple[int, int, int, int]]):
    try:
        from PIL import ImageGrab
    except ImportError as exc:
        raise ScreenError("Screenshots need Pillow: pip install pillow") from exc
    if IS_WIN:
        _dpi_aware()
    try:
        return ImageGrab.grab(bbox=bbox, all_screens=bbox is not None) if IS_WIN else ImageGrab.grab(bbox=bbox)
    except Exception as exc:  # noqa: BLE001
        raise ScreenError(f"Couldn't take a screenshot: {exc}") from exc


def screenshot(handle: int = 0, region: Optional[list] = None) -> dict:
    """Capture a window (or the whole screen when handle is 0). With ``region``
    ([x0, y0, x1, y1] in the last screenshot of that window) it's a zoom: that part
    at full detail, only to look at."""
    rect = window_rect(handle) if handle else None
    with _lock:
        frame = _frames.get(int(handle or 0))
    if region:
        if not frame:
            raise ScreenError("Take a screenshot of the window first, then zoom into part of it.")
        try:
            x0, y0, x1, y1 = (float(v) for v in region)
        except (TypeError, ValueError) as exc:
            raise ScreenError("region is [x0, y0, x1, y1] in the screenshot") from exc
        s = frame["scale"]
        box = (int(frame["left"] + min(x0, x1) / s), int(frame["top"] + min(y0, y1) / s),
               int(frame["left"] + max(x0, x1) / s), int(frame["top"] + max(y0, y1) / s))
        if box[2] - box[0] < 4 or box[3] - box[1] < 4:
            raise ScreenError("That region is too small.")
        img = _grab(box)
        path = _shots_dir() / f"zoom-{int(time.time() * 1000)}.png"
        img.save(path)
        return {"path": str(path), "width": img.width, "height": img.height, "zoom": True}
    img = _grab(rect)
    if rect is None:
        left, top = 0, 0
    else:
        left, top = rect[0], rect[1]
    scale = min(1.0, MAX_EDGE / max(img.width, img.height))
    if scale < 1.0:
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))))
    path = _shots_dir() / f"screen-{int(time.time() * 1000)}.png"
    img.save(path)
    with _lock:
        _frames[int(handle or 0)] = {"left": left, "top": top, "scale": scale, "width": img.width,
                                     "height": img.height, "rect": rect, "at": time.time()}
        while len(_frames) > 50:
            _frames.pop(next(iter(_frames)))
    return {"path": str(path), "width": img.width, "height": img.height, "zoom": False}


def to_screen(handle: int, x: float, y: float) -> tuple[int, int]:
    """Map a point in the last screenshot of ``handle`` to the screen, refusing when
    there is none or the window moved since."""
    with _lock:
        frame = _frames.get(int(handle or 0))
    if not frame:
        raise ScreenError("Take a screenshot of that window first (desktop_screenshot); points "
                          "are in that picture.")
    if not (0 <= x <= frame["width"] and 0 <= y <= frame["height"]):
        raise ScreenError(f"({x:g}, {y:g}) is outside the screenshot ({frame['width']}x{frame['height']}).")
    if handle and frame.get("rect") is not None:
        now = window_rect(handle)
        if now != frame["rect"]:
            raise ScreenError("The window moved or changed size since the screenshot. Take a new one.")
    s = frame["scale"]
    return int(round(frame["left"] + x / s)), int(round(frame["top"] + y / s))


# ── who is in charge: the user's mouse, Esc twice, the border ─────────────────

def on_stop(fn: Callable[[], None]) -> None:
    """Called when the user presses Esc twice (the server stops the running turns)."""
    if fn not in _stop_hooks:
        _stop_hooks.append(fn)
        del _stop_hooks[:-4]          # one server at a time; old test apps drop off


def stop(reason: str = "esc") -> None:
    with _lock:
        _state["stopped_at"] = time.time()
    logger.info("[desktop] stopped by the user (%s)", reason)
    _Border.hide()
    for fn in list(_stop_hooks):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[desktop] stop hook failed: %s", exc)


def check_in_charge() -> None:
    """Refuse while the user stopped the agent or is using the mouse."""
    now = time.time()
    with _lock:
        if now - _state["stopped_at"] < STOP_HOLD:
            raise Stopped("The user pressed Esc twice to stop you using the computer. Stop now and "
                          "tell them what you'd done so far; don't try again unless they ask.")
        if now < _state["paused_until"]:
            raise MouseMoved("The user is using the mouse. Wait for them: stop and ask before you "
                             "carry on.")
        last = _state["cursor"]
    pos = cursor()
    if last is not None and pos is not None and now - _state["cursor_at"] < 600 \
            and (abs(pos[0] - last[0]) > MOUSE_SLACK or abs(pos[1] - last[1]) > MOUSE_SLACK):
        with _lock:
            _state["paused_until"] = now + 15
            _state["cursor"] = None
        raise MouseMoved("The user moved the mouse since your last action, so they're using the "
                         "computer. Stop and ask before you carry on.")


def check_in_charge_quiet() -> None:
    """Only the stop: for actions that don't touch the mouse or keyboard."""
    with _lock:
        stopped = time.time() - _state["stopped_at"] < STOP_HOLD
    if stopped:
        raise Stopped("The user pressed Esc twice to stop you using the computer. Stop now and "
                      "tell them what you'd done so far; don't try again unless they ask.")


def focus_quiet(handle: int) -> None:
    """Bring a window forward to look at it (after the stop check); a refusal is fine:
    the screenshot then shows whatever covers it."""
    check_in_charge_quiet()
    try:
        focus(handle)
    except ScreenError:
        pass


def _note_cursor() -> None:
    pos = cursor()
    with _lock:
        _state["cursor"], _state["cursor_at"], _state["last_action"] = pos, time.time(), time.time()


class _EscWatch:
    """Windows: two Esc presses within ESC_WINDOW seconds stop the agent. Runs only
    while the agent is driving (and a while after)."""
    _thread: Optional[threading.Thread] = None

    @classmethod
    def ensure(cls) -> None:
        if not IS_WIN or (cls._thread and cls._thread.is_alive()):
            return
        cls._thread = threading.Thread(target=cls._run, name="desktop-esc", daemon=True)
        cls._thread.start()

    @staticmethod
    def _run() -> None:
        presses: list[float] = []
        was_down = False
        while time.time() - _state["last_action"] < 120:
            down = bool(_user32.GetAsyncKeyState(0x1B) & 0x8000)
            if down and not was_down:
                now = time.time()
                presses = [t for t in presses if now - t < ESC_WINDOW] + [now]
                if len(presses) >= 2:
                    presses = []
                    stop("esc twice")
            was_down = down
            time.sleep(0.03)


_BORDER_SCRIPT = r"""
import os, sys, threading, tkinter as tk
label = sys.argv[1]
root = tk.Tk(); root.withdraw()
w, h = root.winfo_screenwidth(), root.winfo_screenheight()
bars = []
def show(t):
    if os.name != "nt":
        t.deiconify(); return
    import ctypes
    u = ctypes.windll.user32
    t.update_idletasks()
    hwnd = u.GetParent(t.winfo_id()) or t.winfo_id()
    # never takes focus, clicks pass through, no taskbar button
    u.SetWindowLongW(hwnd, -20, u.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x20 | 0x80 | 0x8)
    u.ShowWindow(hwnd, 4)                       # SW_SHOWNOACTIVATE
def bar(x, y, bw, bh, text=None):
    t = tk.Toplevel(root); t.withdraw(); t.overrideredirect(True); t.attributes("-topmost", True)
    try: t.attributes("-alpha", 0.85)
    except Exception: pass
    t.geometry(f"{bw}x{bh}+{x}+{y}"); t.configure(bg="#f59e0b")
    if text:
        tk.Label(t, text=text, bg="#f59e0b", fg="#111", font=("Segoe UI", 9, "bold")).pack(fill="both")
    bars.append(t); show(t)
bar(0, h - 4, w, 4); bar(0, 0, 4, h); bar(w - 4, 0, 4, h); bar(0, 0, w, 4)
bar(w // 2 - 190, 0, 380, 22, label)
threading.Thread(target=lambda: (sys.stdin.read(), root.after(0, root.destroy)), daemon=True).start()
root.mainloop()
"""


class _Border:
    """The 'agent is driving' border: a tiny tkinter process, closed by closing its stdin."""
    _proc: Optional[subprocess.Popen] = None
    _timer: Optional[threading.Timer] = None

    @classmethod
    def show(cls) -> None:
        if os.environ.get("NAMMA_DESKTOP_BORDER", "1") == "0":
            return
        with _lock:
            if cls._timer:
                cls._timer.cancel()
            cls._timer = threading.Timer(BORDER_LINGER, cls.hide)
            cls._timer.daemon = True
            cls._timer.start()
            if cls._proc and cls._proc.poll() is None:
                return
            try:
                from namma_agent.config import assistant_name
                label = f"{assistant_name()} is using your computer · Esc Esc to stop" if IS_WIN \
                    else f"{assistant_name()} is using your computer"
                flags = 0x08000000 if IS_WIN else 0          # CREATE_NO_WINDOW
                cls._proc = subprocess.Popen([sys.executable, "-c", _BORDER_SCRIPT, label],
                                             stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL, creationflags=flags)
            except Exception as exc:  # noqa: BLE001 — no tkinter: no border, still works
                logger.info("[desktop] no border: %s", exc)
                cls._proc = None

    @classmethod
    def hide(cls) -> None:
        with _lock:
            proc, cls._proc = cls._proc, None
        if proc and proc.poll() is None:
            try:
                proc.stdin.close()
                proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                proc.kill()


def driving() -> None:
    """The agent is about to act: show the border and watch for Esc twice."""
    with _lock:
        _state["last_action"] = time.time()
    _Border.show()
    _EscWatch.ensure()


# ── acting at a point ─────────────────────────────────────────────────────────

def _no_secrets(text: str) -> None:
    if not text:
        return
    try:
        from namma_agent.core.secrets import redact
        if redact(text) != text:
            raise ScreenError("That text holds a saved secret. Sign-ins go through the vault; "
                              "never type secrets into other apps.")
    except ImportError:
        pass


def _keys(spec: str) -> list[str]:
    parts = [p.strip().lower() for p in str(spec or "").replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ScreenError("give a key, e.g. enter or ctrl+s")
    return parts


def point(handle: int, x: float, y: float, action: str, text: str = "", key: str = "",
          amount: int = 3, to: Optional[list] = None) -> dict:
    """Do one thing at (x, y) in the last screenshot of ``handle``."""
    action = str(action or "").lower()
    if action not in POINT_ACTIONS:
        raise ScreenError(f"action must be one of {', '.join(POINT_ACTIONS)}")
    check_in_charge()
    _no_secrets(text)
    sx, sy = to_screen(handle, float(x), float(y))
    driving()
    if IS_WIN:
        _win_point(handle, sx, sy, action, text, key, amount, to)
    elif IS_MAC:
        _mac_point(sx, sy, action, text, key, amount)
    else:
        _x11_point(sx, sy, action, text, key, amount)
    time.sleep(0.35)
    _note_cursor()
    return {"done": action, "x": sx, "y": sy}


def _win_point(handle, sx, sy, action, text, key, amount, to) -> None:
    _dpi_aware()
    focus(handle)
    _user32.SetCursorPos(sx, sy)
    time.sleep(0.05)
    down, up = _M["right" if action == "right_click" else "left"]
    if action in ("click", "right_click"):
        _send(_mouse_input(down), _mouse_input(up))
    elif action == "double_click":
        _send(_mouse_input(down), _mouse_input(up), _mouse_input(down), _mouse_input(up))
    elif action == "scroll":
        _send(_mouse_input(_WHEEL, -120 * int(amount)))     # positive amount scrolls down
    elif action == "drag":
        if not to or len(to) != 2:
            raise ScreenError("drag needs to=[x, y] in the screenshot")
        tx, ty = to_screen(handle, float(to[0]), float(to[1]))
        _send(_mouse_input(down))
        for i in range(1, 11):
            _user32.SetCursorPos(int(sx + (tx - sx) * i / 10), int(sy + (ty - sy) * i / 10))
            time.sleep(0.02)
        _send(_mouse_input(up))
    elif action == "type":
        if not text:
            raise ScreenError("type needs text")
        _send(_mouse_input(down), _mouse_input(up))          # put the caret there first
        time.sleep(0.1)
        for ch in text:
            if ch == "\n":
                _send(_key_input(VK["enter"]), _key_input(VK["enter"], up=True))
            else:
                _send(_key_input(char=ch), _key_input(char=ch, up=True))
    elif action == "press":
        parts = _keys(key)
        for p in parts:
            if p not in VK and not (len(p) == 1 and p.isalnum()):
                raise ScreenError(f"unknown key {p!r}")
        if parts == ["win", "r"] or "win" in parts:
            raise ScreenError("The Windows key isn't allowed (it opens Run and system menus).")
        codes = [VK[p] if p in VK else ord(p.upper()) for p in parts]
        _send(*[_key_input(c) for c in codes], *[_key_input(c, up=True) for c in reversed(codes)])


def _run(argv: list[str]) -> None:
    try:
        subprocess.run(argv, check=True, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=15)
    except FileNotFoundError as exc:
        raise ScreenError(f"Install {argv[0]} to act on the screen here.") from exc
    except subprocess.CalledProcessError as exc:
        raise ScreenError(f"{argv[0]} failed: {(exc.stderr or '').strip()[:200]}") from exc


def _x11_point(sx, sy, action, text, key, amount) -> None:
    base = ["xdotool", "mousemove", str(sx), str(sy)]
    if action == "move":
        _run(base)
    elif action in ("click", "right_click", "double_click"):
        _run(base + ["click", "--repeat", "2" if action == "double_click" else "1",
                     "3" if action == "right_click" else "1"])
    elif action == "scroll":
        _run(base + ["click", "--repeat", str(abs(int(amount))), "5" if amount > 0 else "4"])
    elif action == "type":
        _run(base + ["click", "1"])
        _run(["xdotool", "type", "--delay", "12", "--", text])
    elif action == "press":
        _run(["xdotool", "key", "+".join(_keys(key))])
    else:
        raise ScreenError(f"{action} isn't supported on this system yet")


def _mac_point(sx, sy, action, text, key, amount) -> None:
    if action == "move":
        _run(["cliclick", f"m:{sx},{sy}"])
    elif action in ("click", "right_click", "double_click"):
        verb = {"click": "c", "right_click": "rc", "double_click": "dc"}[action]
        _run(["cliclick", f"{verb}:{sx},{sy}"])
    elif action == "type":
        _run(["cliclick", f"c:{sx},{sy}", f"t:{text}"])
    elif action == "press":
        _run(["cliclick", "kp:" + _keys(key)[-1]])
    else:
        raise ScreenError(f"{action} isn't supported on macOS yet")


def available() -> str:
    """'' when this computer can take screenshots and act at a point, else why not."""
    if IS_WIN:
        return ""
    if IS_MAC:
        return "" if shutil.which("cliclick") else "install cliclick (brew install cliclick)"
    if not os.environ.get("DISPLAY"):
        return "no screen here (this is a server)"
    return "" if shutil.which("xdotool") else "install xdotool"
