"""Doom's safety checks that aren't about one step (Phase 26.9).

* **Windows security prompts** — User Account Control, a credential prompt, Windows Security,
  BitLocker, the lock screen. They run on the secure desktop or in protected processes; Doom
  never touches them: it stops and hands them to the user (the run pauses until Resume).
* **Private mode** — only the target window leaves the PC: everything else in the picture is
  blacked out before it is sent to the model.
* **The frame's hash** for the audit trail (the picture itself is never kept).
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)
_IS_WIN = os.name == "nt"

#: Process name → what the user sees. Doom never acts while one of these is in front.
SECURE_APPS = {
    "consent": "A User Account Control prompt",
    "credentialuibroker": "A Windows sign-in prompt",
    "credentialui": "A Windows sign-in prompt",
    "logonui": "The Windows sign-in screen",
    "lockapp": "The lock screen",
    "sechealthui": "Windows Security",
    "securityhealthhost": "Windows Security",
    "securityhealthsystray": "Windows Security",
    "bdeunlock": "A BitLocker prompt",
    "bdeuisrv": "A BitLocker prompt",
    "fvenotify": "A BitLocker prompt",
    "fveprompt": "A BitLocker prompt",
    "useraccountcontrolsettings": "User Account Control settings",
}
#: Exact window titles (a web page "Windows Security tips" isn't one).
_SECURE_TITLES = {"user account control": "A User Account Control prompt",
                  "windows security": "A Windows security prompt"}


def classify_prompt(app: str = "", title: str = "", desktop: str = "Default") -> str:
    """What secure prompt is up ("" when none): the input desktop isn't the user's (UAC's secure
    desktop is "Winlogon"; None/"" = we couldn't open it, which is what the secure desktop does),
    or the window in front belongs to one of :data:`SECURE_APPS`, or its title names one."""
    if desktop is None or (desktop and desktop.lower() != "default"):
        return "A secure Windows prompt (User Account Control or the sign-in screen)"
    a = (app or "").strip().lower()
    a = a[:-4] if a.endswith(".exe") else a
    if a in SECURE_APPS:
        return SECURE_APPS[a]
    return _SECURE_TITLES.get((title or "").strip().lower(), "")


def hand_off(what: str) -> str:
    return (f"{what} is open. It's yours to answer — Doom never touches it. "
            "Answer it yourself, then press Resume.")


def _input_desktop() -> Optional[str]:
    """The input desktop's name ("Default" normally), None when it can't be opened (the secure
    desktop), "Default" off Windows or on any other error."""
    if not _IS_WIN:
        return "Default"
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.OpenInputDesktop.restype = wintypes.HANDLE
        user32.OpenInputDesktop.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        user32.GetUserObjectInformationW.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                     wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
        user32.CloseDesktop.argtypes = (wintypes.HANDLE,)
        h = user32.OpenInputDesktop(0, False, 0x0001)          # DESKTOP_READOBJECTS
        if not h:
            return None
        try:
            buf = ctypes.create_unicode_buffer(256)
            need = wintypes.DWORD()
            if not user32.GetUserObjectInformationW(h, 2, buf, ctypes.sizeof(buf), ctypes.byref(need)):
                return "Default"
            return buf.value or "Default"
        finally:
            user32.CloseDesktop(h)
    except Exception as exc:  # noqa: BLE001 — never block Doom on a failed probe
        logger.debug("[doom] input desktop probe failed: %s", exc)
        return "Default"


def secure_prompt() -> str:
    """The secure prompt in front now ("" when none)."""
    if not _IS_WIN:
        return ""
    desktop = _input_desktop()
    app = title = ""
    try:
        from namma_agent.core import desktop_screen as ds
        from namma_agent.core import win_input as wi
        h = wi.foreground()
        if h:
            app, title = ds.app_of(h), ds.window_title(h)
    except Exception:  # noqa: BLE001
        pass
    return classify_prompt(app, title, desktop)


# ── Private mode ─────────────────────────────────────────────────────────────

def mask_outside(jpeg: bytes, frame, rect: Optional[tuple]) -> bytes:
    """The picture with everything outside the window ``rect`` (screen px) blacked out. With no
    window the whole picture is black: nothing but the target may leave the PC."""
    from PIL import Image

    from namma_agent.core import screen_feed
    img = Image.open(io.BytesIO(jpeg)).convert("RGB")
    out = Image.new("RGB", img.size, (0, 0, 0))
    if rect:
        left, top, right, bottom = rect
        x0, y0 = frame.to_picture(left, top)
        x1, y1 = frame.to_picture(right, bottom)
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(img.width, x1), min(img.height, y1)
        if x1 > x0 and y1 > y0:
            out.paste(img.crop((x0, y0, x1, y1)), (x0, y0))
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=getattr(screen_feed, "JPEG_Q", 80))
    return buf.getvalue()


def private_on() -> bool:
    """Private mode is on and a Doom run is going (other screen tools keep their own rules)."""
    from namma_agent.core import doom
    return bool(doom.settings().get("private")) and doom.current() is not None


def clip_to(region: tuple, rect: Optional[tuple]) -> Optional[tuple]:
    """A screen region (x0, y0, x1, y1) clipped to the window; None when they don't overlap."""
    if not rect:
        return None
    x0, y0 = max(region[0], rect[0]), max(region[1], rect[1])
    x1, y1 = min(region[2], rect[2]), min(region[3], rect[3])
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None


# ── the audit trail ──────────────────────────────────────────────────────────

def frame_hash(jpeg: Optional[bytes]) -> str:
    return hashlib.sha256(jpeg).hexdigest()[:16] if jpeg else ""


def _front() -> tuple[int, str, str]:
    try:
        from namma_agent.core import desktop_screen as ds
        from namma_agent.core import win_input as wi
        h = wi.foreground()
        return (h, ds.app_of(h), ds.window_title(h)) if h else (0, "", "")
    except Exception:  # noqa: BLE001
        return 0, "", ""


def front_refused() -> str:
    """Why Doom mustn't act in the window in front ("" when it may): a secure prompt, a password
    manager, or an app the user's lists keep Doom out of. For instant commands (26.7), which act
    on whatever is in front."""
    what = secure_prompt()
    if what:
        return hand_off(what)
    _h, app, title = _front()
    from namma_agent.core import doom
    from namma_agent.tools import desktop_control as tdc
    a = doom.norm_app(app)
    if a in tdc.PASSWORD_MANAGERS or a in SECURE_APPS:
        return tdc._app_rule(a, title) or hand_off(SECURE_APPS.get(a, "A secure prompt"))
    return doom.app_refused(a)


def focused_password() -> bool:
    """The focused control is a password box (typing there is refused: sign-ins use the vault)."""
    try:
        from namma_agent.core import desktop_control as dc
        node = (dc._native("focused", limit=80) or {}).get("node") or {}
        return bool(node.get("password"))
    except Exception:  # noqa: BLE001 — unknown: the worker's own check still refuses set_value
        return False


# ── 26.13: Windows specifics ─────────────────────────────────────────────────
#: Windows 10 2004: the first build where a window can be left out of captures
#: (WDA_EXCLUDEFROMCAPTURE). Older builds black it out instead (WDA_MONITOR), so the desktop app
#: hides Doom's windows for the moment of each picture.
MIN_EXCLUDE_BUILD = 19041
#: SHQueryUserNotificationState: QUNS_RUNNING_D3D_FULL_SCREEN — an exclusive full-screen
#: Direct3D app (most games). Doom's panel and layer can't draw over it, and taking the focus
#: would minimise it.
QUNS_RUNNING_D3D_FULL_SCREEN = 3
FULLSCREEN_MESSAGE = ("A full-screen game or app is in front, and Doom can't work over it. Switch it to "
                      "windowed (or borderless) mode, then ask again.")
IMAGE_FILE_MACHINE_ARM64 = 0xAA64


def windows_build() -> int:
    """This PC's Windows build number (0 when not Windows or unknown)."""
    if not _IS_WIN:
        return 0
    try:
        import sys
        return int(sys.getwindowsversion().build)
    except Exception:  # noqa: BLE001
        return 0


def native_arm() -> bool:
    """Windows on ARM (the bundled x64 Python then runs under emulation)."""
    if not _IS_WIN:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.windll.kernel32
        fn = getattr(k, "IsWow64Process2", None)
        if fn is None:
            return False
        proc_m, native_m = wintypes.USHORT(), wintypes.USHORT()
        if not fn(k.GetCurrentProcess(), ctypes.byref(proc_m), ctypes.byref(native_m)):
            return False
        return native_m.value == IMAGE_FILE_MACHINE_ARM64
    except Exception:  # noqa: BLE001
        return False


def notification_state() -> int:
    """Windows' "what is the user doing" state (SHQueryUserNotificationState), 0 when unknown."""
    if not _IS_WIN:
        return 0
    try:
        import ctypes
        state = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return 0
        return int(state.value)
    except Exception:  # noqa: BLE001
        return 0


def exclusive_fullscreen() -> bool:
    return notification_state() == QUNS_RUNNING_D3D_FULL_SCREEN


def fullscreen_refused() -> str:
    """"" or why Doom can't start or act now: an exclusive full-screen app is in front."""
    return FULLSCREEN_MESSAGE if exclusive_fullscreen() else ""
