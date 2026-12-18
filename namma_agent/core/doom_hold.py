"""Doom's hold-to-talk release watcher and keyboard-layout check (Phase 26.1, D-26).

Electron's ``globalShortcut`` (Windows ``RegisterHotKey``) only reports presses, so in
hold mode the shell tells the backend which keys make up the chord and this module
watches them with ``GetAsyncKeyState`` every 15 ms (the pattern ``desktop_screen._EscWatch``
uses; no hook needed). The moment **any** of them is up — the key or a modifier — it
publishes ``desktop_doom {event: "key_up", reason, held_ms}``:

* ``released`` — a key of the chord went up (releasing Ctrl/Alt first counts);
* ``cap`` — held for a minute: the shell sends what was heard;
* ``watch-stop`` — the watcher's own 65 s limit (a stalled thread or a missed release
  never keeps the microphone open).

During a run (26.6) the release comes from Doom's keyboard hook instead (``user_watch``
reports ``key_up`` for the chord's keys only): :class:`HookHold`, no polling. The 15 ms poll is
used when the hook isn't running.

A second ``start`` while a watch is running is ignored (``globalShortcut`` repeats while
the chord is held). Windows only; elsewhere ``start`` says hold isn't available.

``keyboard_layout()`` reports which keys type a character with AltGr (which Windows sends
as Ctrl+Alt) on the layout of the window in front. A Ctrl+Alt chord on one of those keys
would take a character the user meant to type, so Settings warns and suggests a chord
that is free on that layout. (26.1 found English (India) types ḍ on AltGr+D, so
Ctrl+Alt+D is no universal answer.)
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)

IS_WIN = os.name == "nt"
POLL_S = 0.015
CAP_S = 60.0
WATCH_STOP_S = 65.0
_VALID_VK = range(0x01, 0xFF)

KeyState = Callable[[int], bool]
Publish = Callable[[str, dict], object]


def _win_key_down(vk: int) -> bool:
    import ctypes
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


class HoldWatcher:
    """Watch one held chord until any of its keys is released, the cap, or the watch limit.

    ``key_down``, ``clock`` and ``sleep`` are injectable for tests."""

    def __init__(self, vks: list[int], on_release: Callable[[str, int], None], *,
                 key_down: Optional[KeyState] = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, poll: float = POLL_S,
                 cap: float = CAP_S, stop_after: float = WATCH_STOP_S):
        self.vks = list(vks)
        self.on_release = on_release
        self.key_down = key_down or _win_key_down
        self.clock, self.sleep, self.poll = clock, sleep, poll
        self.cap, self.stop_after = cap, stop_after
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> str:
        """Block until the chord ends; report it once. Returns the reason."""
        start = self.clock()
        while True:
            held = self.clock() - start
            if self._cancel.is_set():
                reason = "cancelled"
                break
            if held >= self.stop_after:
                reason = "watch-stop"
                break
            try:
                all_down = all(self.key_down(vk) for vk in self.vks)
            except Exception as exc:  # noqa: BLE001 — a failed read ends the hold, never hangs it
                logger.debug("[doom] key read failed: %s", exc)
                all_down = False
            if not all_down:
                reason = "released"
                break
            if held >= self.cap:
                reason = "cap"
                break
            self.sleep(self.poll)
        held_ms = int(round((self.clock() - start) * 1000))
        if reason != "cancelled":
            try:
                self.on_release(reason, held_ms)
            except Exception as exc:  # noqa: BLE001
                logger.debug("[doom] release handler failed: %s", exc)
        return reason


class HookHold:
    """The same watch fed by the keyboard hook: ``on_release`` the moment a chord key goes up.
    ``watch_keys(vks, cb)`` registers with the hook (``cb=None`` stops); the cap and the watch
    limit run on a timer."""

    def __init__(self, vks: list[int], on_release: Callable[[str, int], None], *,
                 watch_keys: Callable, key_down: Optional[KeyState] = None,
                 clock: Callable[[], float] = time.monotonic, cap: float = CAP_S) -> None:
        self.vks = list(vks)
        self.on_release = on_release
        self.watch_keys = watch_keys
        self.key_down = key_down or _win_key_down
        self.clock, self.cap = clock, cap
        self._done = threading.Lock()
        self._finished = False
        self._timer: Optional[threading.Timer] = None
        self.start_at = 0.0

    def begin(self) -> bool:
        self.start_at = self.clock()
        if not self.watch_keys(self.vks, lambda vk: self._finish("released")):
            return False
        self._timer = threading.Timer(self.cap, lambda: self._finish("cap"))
        self._timer.daemon = True
        self._timer.start()
        try:                         # let go before the hook was told: report it now
            if not all(self.key_down(vk) for vk in self.vks):
                self._finish("released")
        except Exception:  # noqa: BLE001
            self._finish("released")
        return True

    def _end(self) -> bool:
        with self._done:
            if self._finished:
                return False
            self._finished = True
        if self._timer:
            self._timer.cancel()
        try:
            self.watch_keys(self.vks, None)
        except Exception:  # noqa: BLE001
            pass
        return True

    def _finish(self, reason: str) -> None:
        if self._end():
            held_ms = int(round((self.clock() - self.start_at) * 1000))
            try:
                self.on_release(reason, held_ms)
            except Exception as exc:  # noqa: BLE001
                logger.debug("[doom] release handler failed: %s", exc)

    def cancel(self) -> None:
        self._end()


_lock = threading.Lock()
_active = None          # HoldWatcher or HookHold


def _clean_vks(vks) -> Optional[list[int]]:
    if not isinstance(vks, (list, tuple)) or not 1 <= len(vks) <= 5:
        return None
    out = []
    for v in vks:
        if isinstance(v, bool) or not isinstance(v, int) or v not in _VALID_VK:
            return None
        out.append(v)
    return out


def start(vks, publish: Publish, *, key_down: Optional[KeyState] = None,
          clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
          background: bool = True, watch_keys: Optional[Callable] = None) -> dict:
    """Start watching ``vks`` (Windows virtual-key codes) for release. Idempotent while a
    watch runs. ``publish`` is ``desktop.publish``. ``watch_keys``: the hook's key watch
    (default: Doom's, when its hooks are running)."""
    global _active
    clean = _clean_vks(vks)
    if clean is None:
        return {"ok": False, "error": "Give the chord's keys as 1–5 virtual-key codes."}
    if not IS_WIN and key_down is None:
        return {"ok": False, "error": "Hold to talk needs the Windows app on this computer."}
    with _lock:
        if _active is not None:
            return {"ok": True, "already": True}

        def released(reason: str, held_ms: int) -> None:
            global _active
            with _lock:
                _active = None
            publish("desktop_doom", {"event": "key_up", "reason": reason, "held_ms": held_ms})

        if watch_keys is None and key_down is None and IS_WIN:
            from namma_agent.core import user_watch
            if user_watch.running():
                watch_keys = user_watch.watch_keys
        if watch_keys is not None:
            hooked = HookHold(clean, released, watch_keys=watch_keys, key_down=key_down, clock=clock)
            _active = hooked
        else:
            hooked = None
            _active = HoldWatcher(clean, released, key_down=key_down, clock=clock, sleep=sleep)
        watcher = _active
    if hooked is not None:
        if hooked.begin():
            return {"ok": True, "already": False, "via": "hook"}
        with _lock:                       # the hook went away meanwhile: poll instead
            _active = watcher = HoldWatcher(clean, released, key_down=key_down, clock=clock, sleep=sleep)
    if background:
        threading.Thread(target=watcher.run, name="doom-hold", daemon=True).start()
    else:
        watcher.run()
    return {"ok": True, "already": False, "via": "poll"}


def cancel() -> bool:
    """Stop a running watch without reporting a release (the panel closed)."""
    global _active
    with _lock:
        w, _active = _active, None
    if w:
        w.cancel()
    return w is not None


def active() -> bool:
    return _active is not None


# ── keyboard layout: does Ctrl+Alt type characters here (AltGr)? ─────────────

_VK_SPACE = 0x20
# Letters, digits and the OEM punctuation keys: where AltGr layouts put their extra characters.
_PROBE_VKS = [_VK_SPACE] + list(range(0x30, 0x3A)) + list(range(0x41, 0x5B)) + [
    0xBA, 0xBB, 0xBC, 0xBD, 0xBE, 0xBF, 0xC0, 0xDB, 0xDC, 0xDD, 0xDE, 0xE2]


def _altgr_char(vk: int, hkl, shift: bool = False) -> str:
    import ctypes
    u = ctypes.windll.user32
    state = (ctypes.c_ubyte * 256)()
    state[0x11] = state[0x12] = 0x80          # Ctrl and Alt down: what AltGr sends
    state[0xA2] = state[0xA5] = 0x80          # left Ctrl, right Alt
    if shift:
        state[0x10] = state[0xA0] = 0x80
    buf = ctypes.create_unicode_buffer(8)
    scan = u.MapVirtualKeyExW(vk, 0, hkl)
    # flag 0x4: don't change the keyboard state (no dead-key side effects), Windows 10 1607+
    n = u.ToUnicodeEx(vk, scan, state, buf, 8, 0x4, hkl)
    return buf.value[:n] if n > 0 else ""


def keyboard_layout() -> dict:
    """The keyboard layout of the window in front: its id, whether it has AltGr, and the
    virtual-key codes that type something with AltGr (``altgr_vks``) or with AltGr+Shift
    (``altgr_shift_vks``). Windows only."""
    if not IS_WIN:
        return {"ok": False, "error": "Windows only."}
    import ctypes
    u = ctypes.windll.user32
    try:
        tid = u.GetWindowThreadProcessId(u.GetForegroundWindow(), None)
        u.GetKeyboardLayout.restype = ctypes.c_void_p
        hkl = ctypes.c_void_p(u.GetKeyboardLayout(tid))
        layout = f"{(hkl.value or 0) & 0xFFFFFFFF:08X}"
        def types(vk: int, shift: bool) -> bool:
            c = _altgr_char(vk, hkl, shift)
            return bool(c) and c.isprintable() and not (vk == _VK_SPACE and c == " ")
        plain = [vk for vk in _PROBE_VKS if types(vk, False)]
        shifted = [vk for vk in _PROBE_VKS if types(vk, True)]
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"Couldn't read the keyboard layout: {exc}"[:200]}
    return {"ok": True, "layout": layout, "has_altgr": bool(plain or shifted),
            "altgr_vks": plain, "altgr_shift_vks": shifted}
