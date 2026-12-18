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
* **The mouse is the user's** (26.6): on Windows, low-level hooks (``user_watch``) see the
  user's own mouse or keys the moment they move, and the agent **pauses**: the action under way
  ends, the next one waits until the user presses Resume (or says *carry on*); nothing resumes
  by itself. Without the hooks (another OS, or they couldn't start), a cursor that moved since
  the agent's last action means the same, checked before each action (:class:`MouseMoved`).
* **Esc twice stops it**: two Esc presses within ``ESC_WINDOW`` seconds, the panel's Stop, the
  shortcut again, the screen locking, sleep or a remote session ending stop every desktop action
  and call the stop hooks (the server stops the running turns).
* **A border** around the screen says the agent is driving, with how to stop it. It
  goes away a few seconds after the last action.
* **Never a secret**: text that holds a vault value isn't typed.

Input: Windows through ``user32`` (SendInput), Linux through ``xdotool``, macOS
through ``cliclick`` when installed. Screenshots through Pillow's ``ImageGrab``.
"""
from __future__ import annotations

import json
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
STOP_HOLD = 60.0          # how long desktop actions stay refused after a stop (a new ask clears it)
PAUSE_WAIT = 300.0        # the longest an action waits for Resume before the agent gives up
ACTIVE_S = 60.0           # the user's input pauses the agent only this long after its last action
MOUSE_SLACK = 6           # pixels the cursor may drift before it counts as the user's
BORDER_LINGER = 6.0       # seconds the border stays after the last action
POINT_ACTIONS = ("click", "double_click", "right_click", "middle_click", "move", "scroll", "hscroll",
                 "type", "press", "drag", "hold", "release")
#: Windows only (26.5): middle click, sideways scroll, and holding a key or button.
WIN_ONLY = ("middle_click", "hscroll", "hold", "release")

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
          "last_action": 0.0, "paused": False, "pause_reason": "", "stop_reason": "",
          "wait_released": ""}
_stop_hooks: list[Callable[[], None]] = []
_pause_hooks: list[Callable[[bool, str], None]] = []
_changed = threading.Condition(_lock)   # pause, resume, stop: wakes an action waiting for Resume


def _always() -> bool:
    return True


_busy: Callable[[], bool] = _always   # the server says whether a turn is running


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

    # Input moved to core/win_input.py (26.5): SendInput, tagged, at the Action speed.

    def _dpi_aware() -> None:
        try:   # per-monitor v2 for this thread: real pixels, as the screenshot has them
            _user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:  # noqa: BLE001 — older Windows: system awareness is close enough
            pass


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


def window_title(handle: int) -> str:
    if not handle or not IS_WIN:
        return ""
    buf = ctypes.create_unicode_buffer(512)
    _user32.GetWindowTextW(wintypes.HWND(handle), buf, 512)
    return buf.value


def _pid_of(handle: int) -> int:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(wintypes.HWND(handle), ctypes.byref(pid))
    return int(pid.value)


def _own_pids() -> set[int]:
    """This backend and the desktop shell that started it: their windows (the Doom panel, the
    border) are never "the user's window"."""
    pids = {os.getpid()}
    raw = os.environ.get("NAMMA_DESKTOP_PARENT_PID", "").strip()
    if raw.isdigit():
        pids.add(int(raw))
    return pids


def _is_user_window(h: int, own: set[int]) -> bool:
    hwnd = wintypes.HWND(h)
    if not _user32.IsWindowVisible(hwnd) or _user32.IsIconic(hwnd):
        return False
    if _user32.GetWindowLongW(hwnd, -20) & 0x80:          # WS_EX_TOOLWINDOW
        return False
    if not window_title(h).strip() or _pid_of(h) in own:
        return False
    try:
        cloaked = wintypes.DWORD()
        if ctypes.WinDLL("dwmapi").DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked),
                                                         ctypes.sizeof(cloaked)) == 0 and cloaked.value:
            return False                                  # on another virtual desktop, or a hidden Store app
    except OSError:
        pass
    return True


def user_window() -> int:
    """The window the user is working in (0 when there's none): the one in front, or, when
    that's one of ours (the Doom panel), the next real window below it."""
    if not IS_WIN:
        return 0
    _dpi_aware()
    own = _own_pids()
    h = _user32.GetForegroundWindow() or 0
    for _ in range(400):
        if not h:
            return 0
        if _is_user_window(h, own):
            return int(h)
        h = _user32.GetWindow(wintypes.HWND(h), 2) or 0     # GW_HWNDNEXT: the next one down
    return 0


def focus(handle: int, allow_click: bool = False) -> str:
    """Bring ``handle`` to the front (26.5: UIA SetFocus, SetForegroundWindow, minimise +
    restore, then a title-bar click when ``allow_click``). Returns the way that worked."""
    if not handle or not IS_WIN:
        return ""
    from namma_agent.core import win_input as wi
    try:
        return wi.bring_to_front(int(handle), allow_click=allow_click)
    except wi.InputError as exc:
        raise ScreenError(str(exc)) from exc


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


def note_display_frame(handle: int, frame) -> None:
    """Doom's look (26.4): points for ``handle`` (and for the whole screen, 0) are now in this
    display frame of ``screen_feed``, which may show more than the window."""
    rect = None
    if handle:
        try:
            rect = window_rect(handle)
        except ScreenError:
            rect = None
    kx, ky = frame.scale_xy
    entry = {"kind": "display", "left": frame.origin_x, "top": frame.origin_y, "scale": kx, "scale_y": ky,
             "width": frame.width, "height": frame.height, "at": time.time(), "ref": frame.ref}
    with _lock:
        _frames[int(handle or 0)] = {**entry, "rect": rect}
        if handle:
            _frames[0] = {**entry, "rect": None}
        while len(_frames) > 50:
            _frames.pop(next(iter(_frames)))


def frame_kind(handle: int) -> str:
    """What the last picture of ``handle`` was: "display" (a Doom look), "window" or "" (none)."""
    with _lock:
        frame = _frames.get(int(handle or 0))
    return "" if not frame else str(frame.get("kind") or "window")


def frame_scale(handle: int) -> float:
    """How much the last screenshot of ``handle`` was shrunk (1.0 = full size; none taken = 1.0)."""
    with _lock:
        frame = _frames.get(int(handle or 0))
    return float(frame["scale"]) if frame else 1.0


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
    return int(round(frame["left"] + x / s)), int(round(frame["top"] + y / frame.get("scale_y", s)))


# ── who is in charge: the user's mouse, Esc twice, the border ─────────────────

def on_stop(fn: Callable[[], None]) -> None:
    """Called when the user stops the agent from the keyboard or the system does (the server
    stops the running turns)."""
    if fn not in _stop_hooks:
        _stop_hooks.append(fn)
        del _stop_hooks[:-4]          # one server at a time; old test apps drop off


def on_pause(fn: Callable[[bool, str], None]) -> None:
    """Called with (paused, reason) when the agent pauses for the user or resumes (26.6)."""
    if fn not in _pause_hooks:
        _pause_hooks.append(fn)
        del _pause_hooks[:-4]


def set_busy(fn: Callable[[], bool]) -> None:
    """How to tell whether a turn is running (the user's input pauses only a running agent)."""
    global _busy
    _busy = fn


STOP_WORDS = {
    "esc twice": "The user pressed Esc twice to stop you using the computer.",
    "stop": "The user pressed Stop.",
    "lock": "The screen was locked, so you were stopped.",
    "logoff": "The user signed out, so you were stopped.",
    "suspend": "The computer went to sleep, so you were stopped.",
    "console_disconnect": "The user's session was disconnected, so you were stopped.",
    "remote_disconnect": "The remote session ended, so you were stopped.",
    "link_lost": "The desktop app lost its link to the server, so you were stopped.",
}
_NOTICES = {
    "esc twice": "Stopped: you pressed Esc twice while I was using the computer.",
    "lock": "Stopped: the screen was locked while I was using the computer.",
    "logoff": "Stopped: you signed out while I was using the computer.",
    "suspend": "Stopped: the computer went to sleep while I was using it.",
    "console_disconnect": "Stopped: the session was disconnected while I was using the computer.",
    "remote_disconnect": "Stopped: the remote session ended while I was using the computer.",
    "link_lost": "Lost the connection to your server, so Doom stopped.",
}


def stop_notice(reason: str) -> str:
    return _NOTICES.get(reason, "Stopped while I was using the computer.")


def stop(reason: str = "esc", hooks: bool = True) -> None:
    """Stop every desktop action: let go of held keys, clear Doom's ink, hide the border, refuse
    actions for ``STOP_HOLD`` (until the user asks again), wake an action waiting for Resume and,
    with ``hooks``, stop the running turns (``hooks=False``: the server is already doing that)."""
    with _lock:
        _state["stopped_at"] = time.time()
        _state["stop_reason"] = reason
        was_paused = _state["paused"]
        _state["paused"] = False
        _changed.notify_all()
    logger.info("[desktop] stopped (%s)", reason)
    if IS_WIN:
        from namma_agent.core import win_input
        win_input.release_all()        # never leave a key or button held down
        win_input.user_in.clear()
    try:
        from namma_agent.core import user_watch
        user_watch.disarm()
    except Exception:  # noqa: BLE001
        pass
    try:
        from namma_agent.core import doom_layer
        doom_layer.clear("all")
    except Exception:  # noqa: BLE001
        pass
    _Border.hide()
    if was_paused:
        _tell_pause(False, "stopped")
    if hooks:
        for fn in list(_stop_hooks):
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                logger.warning("[desktop] stop hook failed: %s", exc)


def stopped_message() -> str:
    why = STOP_WORDS.get(_state["stop_reason"], "The user stopped you.")
    return f"{why} Stop now and tell them what you'd done so far; don't try again unless they ask."


def sleep_unless_stopped(seconds: float) -> None:
    """Wait (Doom's ``wait`` step) but end at once on a stop: Esc twice, Stop, a lost link (26.11).
    Raises :class:`Stopped` then."""
    end = time.monotonic() + max(0.0, float(seconds))
    with _lock:
        while True:
            if _state["stopped_at"] and time.time() - _state["stopped_at"] < STOP_HOLD:
                raise Stopped(stopped_message())
            left = end - time.monotonic()
            if left <= 0:
                return
            _changed.wait(left)


def clear_stop(pause: bool = True) -> None:
    """A new ask: the user wants the agent again (lifts the stop hold and, with ``pause``, a
    pause left from an earlier turn; the server passes False while another turn runs, so a
    message in another chat never resumes it)."""
    with _lock:
        _state["stopped_at"] = 0.0
        was = _state["paused"] and pause
        if pause:
            _state["paused"] = False
        _state["paused_until"] = 0.0
        _changed.notify_all()
    if IS_WIN and was:
        from namma_agent.core import win_input
        win_input.user_in.clear()
    if was:
        _tell_pause(False, "new ask")


def recently_driving(within: float = ACTIVE_S) -> bool:
    return time.time() - _state["last_action"] < within


def _tell_pause(paused: bool, reason: str) -> None:
    for fn in list(_pause_hooks):
        try:
            fn(paused, reason)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[desktop] pause hook failed: %s", exc)


def pause(reason: str = "you're using the computer") -> bool:
    """The user took over: the action under way stops at its next step, the next one waits for
    Resume. True when this paused it (False: already paused, stopped, or nothing running)."""
    with _lock:
        if _state["paused"] or time.time() - _state["stopped_at"] < STOP_HOLD:
            return False
        _state["paused"] = True
        _state["pause_reason"] = reason
        _state["cursor"] = None
        _changed.notify_all()
    if IS_WIN:
        from namma_agent.core import win_input
        win_input.user_in.set()
    logger.info("[desktop] paused: %s", reason)
    _tell_pause(True, reason)
    return True


def user_stepped_in(kind: str = "input") -> bool:
    """From the hooks: the user moved the mouse, clicked, scrolled or pressed a key. Pauses the
    agent if it is running and acted within ``ACTIVE_S``."""
    if not recently_driving():
        return False
    try:
        if not _busy():
            return False
    except Exception:  # noqa: BLE001
        pass
    return pause({"key": "you pressed a key", "click": "you clicked",
                  "wheel": "you scrolled"}.get(kind, "you're using the mouse"))


def resume(source: str = "resume") -> bool:
    """Carry on after a pause (the panel's Resume, or "carry on"). The user's hand is still on
    the mouse for a moment, so their input counts again only after a short grace."""
    with _lock:
        if not _state["paused"]:
            return False
        _state["paused"] = False
        _state["paused_until"] = 0.0
        _state["cursor"] = None
        _changed.notify_all()
    if IS_WIN:
        from namma_agent.core import win_input
        win_input.user_in.clear()
    try:
        from namma_agent.core import user_watch
        user_watch.arm(user_watch.RESUME_GRACE_MS)
    except Exception:  # noqa: BLE001
        pass
    logger.info("[desktop] resumed (%s)", source)
    _tell_pause(False, source)
    return True


def paused() -> bool:
    return bool(_state["paused"])


def release_wait(why: str) -> None:
    """End an action's wait for Resume now (the user sent a new message instead)."""
    with _lock:
        if _state["paused"]:
            _state["wait_released"] = why
            _changed.notify_all()


def wait_if_paused(timeout: float = PAUSE_WAIT) -> None:
    """While paused, wait for Resume. Raises :class:`Stopped` if stopped meanwhile and
    :class:`MouseMoved` if nobody resumed in time or the user sent a new message."""
    deadline = time.monotonic() + timeout
    with _lock:
        _state["wait_released"] = ""
        while _state["paused"]:
            if time.time() - _state["stopped_at"] < STOP_HOLD:
                break
            if _state["wait_released"]:
                why, _state["wait_released"] = _state["wait_released"], ""
                raise MouseMoved(f"Paused: {why}. Stop here and answer it; carry on only if they ask.")
            left = deadline - time.monotonic()
            if left <= 0:
                raise MouseMoved("The user took over the computer and didn't say to go on. Stop here: "
                                 "tell them where you got to and that they can say carry on.")
            _changed.wait(min(left, 0.5))
        if time.time() - _state["stopped_at"] < STOP_HOLD:
            raise Stopped(stopped_message())


def system_event(what: str) -> None:
    """From the hooks' window: the screen locked, the computer is going to sleep, the session
    disconnected (stop), or the displays changed (old frames, marks and screenshots are stale)."""
    if what == "display":
        logger.info("[desktop] displays changed: dropping old frames and marks")
        with _lock:
            _frames.clear()
        try:
            from namma_agent.core import screen_feed
            screen_feed.clear()
        except Exception:  # noqa: BLE001
            pass
        if IS_WIN and recently_driving(5):
            from namma_agent.core import win_input
            win_input.display_changed.set()
        return
    if recently_driving() or paused():
        stop(what)


def check_in_charge() -> None:
    """Before input: refuse while stopped, wait while paused, and (without the hooks) pause if
    the mouse moved since the agent's last action."""
    now = time.time()
    with _lock:
        if now - _state["stopped_at"] < STOP_HOLD:
            raise Stopped(stopped_message())
    wait_if_paused()
    if IS_WIN:
        from namma_agent.core import win_input
        win_input.display_changed.clear()
    if _hooks_on():
        return
    with _lock:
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


def _hooks_on() -> bool:
    try:
        from namma_agent.core import user_watch
        return user_watch.running()
    except Exception:  # noqa: BLE001
        return False


def interrupted(why: str) -> None:
    """An action stopped part-way because the user stepped in: pause (with the hooks, until
    Resume; without them, for 15 s as before)."""
    if _hooks_on():
        pause(why.split(",")[0].replace("You ", "you "))
        return
    with _lock:
        _state["paused_until"] = time.time() + 15
        _state["cursor"] = None


def check_in_charge_quiet(acting: bool = False) -> None:
    """Only the stop (reads); ``acting``: an action that doesn't use the mouse or keyboard (a
    UI Automation invoke) also waits while paused: the user is using their windows."""
    with _lock:
        stopped = time.time() - _state["stopped_at"] < STOP_HOLD
    if stopped:
        raise Stopped(stopped_message())
    if acting:
        wait_if_paused()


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
    """The 'agent is driving' border. With the desktop shell it's drawn by Doom's on-screen layer
    (26.3, ``desktop_layer {op: "border"}``); without one, a tiny tkinter process, closed by
    closing its stdin."""
    _proc: Optional[subprocess.Popen] = None
    _timer: Optional[threading.Timer] = None
    _layer_on = False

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
            if cls._layer_on or (cls._proc and cls._proc.poll() is None):
                return
            from namma_agent.config import assistant_name
            label = f"{assistant_name()} is using your computer · Esc Esc to stop" if IS_WIN \
                else f"{assistant_name()} is using your computer"
            from namma_agent.core import doom_layer
            if doom_layer.border(True, label):
                cls._layer_on = True
                return
            try:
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
            layer, cls._layer_on = cls._layer_on, False
        if layer:
            from namma_agent.core import doom_layer
            doom_layer.border(False)
        if proc and proc.poll() is None:
            try:
                proc.stdin.close()
                proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                proc.kill()


def driving() -> None:
    """The agent is about to act: show the border and watch the user (26.6: the hooks; the
    Esc poll where they can't run)."""
    with _lock:
        _state["last_action"] = time.time()
    _Border.show()
    try:
        from namma_agent.core import user_watch
        hooked = user_watch.touch()
    except Exception:  # noqa: BLE001
        hooked = False
    if not hooked:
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
          amount: int = 3, to: Optional[list] = None, label: str = "",
          at: Optional[tuple] = None) -> dict:
    """Do one thing at (x, y) in the last screenshot of ``handle``; ``at`` = a screen point
    (physical pixels) instead, as a mark from Doom's look gives (exact at any scale)."""
    action = str(action or "").lower()
    if action not in POINT_ACTIONS:
        raise ScreenError(f"action must be one of {', '.join(POINT_ACTIONS)}")
    if action in WIN_ONLY and not IS_WIN:
        raise ScreenError(f"{action} is Windows only for now")
    check_in_charge()
    _no_secrets(text)
    if at is not None:
        sx, sy = int(at[0]), int(at[1])
    else:
        sx, sy = to_screen(handle, float(x), float(y))
    driving()
    glided = _show_point(handle, sx, sy, action, amount, to, label)
    extra: dict = {}
    if IS_WIN:
        extra = _win_point(handle, sx, sy, action, text, key, amount, to, glided=glided) or {}
    elif IS_MAC:
        _mac_point(sx, sy, action, text, key, amount)
    else:
        _x11_point(sx, sy, action, text, key, amount)
    time.sleep(0.35)
    _note_cursor()
    from namma_agent.core import screen_feed
    screen_feed.action_ran()          # the shell sends the next settled frame (26.4)
    return {"done": action, "x": sx, "y": sy, **extra}


def _show_point(handle, sx, sy, action, amount, to, label) -> bool:
    """Doom's on-screen layer (26.3): glide the agent's cursor there first, so the user sees
    where the input is about to land. Nothing happens without the desktop shell."""
    from namma_agent.core import doom_layer
    drop = None
    if action == "drag" and to and len(to) == 2:
        try:
            drop = to_screen(handle, float(to[0]), float(to[1]))
        except (ScreenError, TypeError, ValueError):
            drop = None           # _win_point reports the bad drop point
    glide = doom_layer.GLIDE_MS
    if IS_WIN:
        from namma_agent.core import win_input
        glide = win_input.glide_ms()      # 26.5: the Action speed sets the glide
    if action in ("hold", "release"):
        return False
    return bool(doom_layer.before_action(sx, sy, action, to=drop,
                                         amount=int(amount) if action in ("scroll", "hscroll") else 0,
                                         label=label, glide_ms=glide))


_BUTTONS = {"click": ("left", 1), "double_click": ("left", 2), "right_click": ("right", 1),
            "middle_click": ("middle", 1)}


def _check_spot(handle: int, sx: int, sy: int) -> None:
    """Refuse a click that would land on another app's window covering the target (26.5).
    Popups and menus of the same app are fine; so are our own layer windows."""
    from namma_agent.core import win_input as wi
    hit = wi.window_at(sx, sy)
    target = wi.root_of(handle) or handle
    if not hit or hit == target:
        return
    hit_pid, own = wi.pid_of(hit), _own_pids()
    if hit_pid in own or hit_pid == wi.pid_of(target):
        return
    title = window_title(hit) or app_of(hit) or "another window"
    raise ScreenError(f'"{title}" covers that spot, so the click would land there. Look again '
                      "(screen_look), or bring the window you want forward first.")


def _readback(text: str, handle: int = 0, path: Optional[str] = None) -> str:
    """After typing, read the field back through UI Automation: "ok", "mismatch: …" or
    "unknown" (no field value to read, or a password box). Never assumed fine."""
    try:
        from namma_agent.core import uia_native
        if path is None:
            out = uia_native.call("focused", limit=4000, timeout=5)
        else:
            out = uia_native.call("value", handle=int(handle), path=path, limit=4000, timeout=5)
    except Exception:  # noqa: BLE001 — the worker isn't there: we can't tell
        return "unknown"
    node = out.get("node") or {}
    value = node.get("value")
    if not out.get("ok") or node.get("password") or value is None:
        return "unknown"
    want = text.replace("\r\n", "\n")
    have = str(value).replace("\r\n", "\n").replace("\r", "\n")
    if want and want in have:
        return "ok"
    return "mismatch: the field shows " + json.dumps(have[-160:], ensure_ascii=False)


def _win_point(handle, sx, sy, action, text, key, amount, to, glided: bool = False) -> dict:
    """Real input through SendInput (26.5): tagged, at the Action speed, typing one character
    at a time with the user's interruptions checked."""
    from namma_agent.core import win_input as wi
    wi._dpi_aware()
    # The layer already showed the glide: the real cursor follows in a short hop.
    name = "fast" if glided else wi.speed()
    try:
        wi.check_uipi(handle)
        if action in ("hold", "release"):
            if action == "hold":
                wi.hold(key)
            else:
                wi.release(key)
            return {}
        if action == "press":
            rule, why = wi.key_rule(key, desktop_front=wi.desktop_in_front())
            if rule == "block":
                raise ScreenError(why)
            how = focus(handle, allow_click=True)        # keys go to the window in front
            wi.press(key)
            return {"focus": how}
        _check_spot(handle, sx, sy)
        if action == "move":
            wi.move(sx, sy, name)
        elif action in _BUTTONS:
            button, count = _BUTTONS[action]
            wi.click(sx, sy, button, count, name)
        elif action in ("scroll", "hscroll"):
            wi.scroll(sx, sy, int(amount), horizontal=action == "hscroll", name=name)
        elif action == "drag":
            if not to or len(to) != 2:
                raise ScreenError("drag needs to=[x, y] in the screenshot")
            tx, ty = to_screen(handle, float(to[0]), float(to[1]))
            wi.drag(sx, sy, tx, ty, name=name)
        elif action == "type":
            if not text:
                raise ScreenError("type needs text")
            wi.check_type_length(text)
            wi.click(sx, sy, "left", 1, name)             # put the caret there first
            time.sleep(0.1)
            typed = wi.type_text(text, target_root=wi.root_of(handle) or handle)
            return {"typed": typed, "readback": _readback(text)}
    except wi.Interrupted as exc:
        interrupted(str(exc))
        raise MouseMoved(str(exc)) from exc
    except wi.InputError as exc:
        raise ScreenError(str(exc)) from exc
    return {}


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
