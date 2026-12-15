"""Phase 22.3: the desktop wake-word spotter.

A worker thread reads the microphone (``sounddevice``, 16 kHz mono) into a fixed-size
RAM ring buffer and feeds :class:`~namma_agent.core.wakeword.StreamingDetector`. On
"Hey <assistant name>" it calls ``on_wake`` — in the desktop app that asks the shell to
open the floating voice orb (``desktop_command {action: "voice_orb"}``).

* Audio is never written anywhere: the ring buffer and the detector's buffers are numpy
  arrays in memory, overwritten as new audio arrives (tests patch every file-writing call
  to prove it).
* While the screen is locked the microphone is closed and nothing is heard; the spotter
  polls the lock state once a second and reopens the mic after unlock.
* ``status()`` drives the tray toggle and its indicator: off, listening, paused
  (screen locked), no_model (no model for this name yet: run scripts/train_wakeword.py),
  unavailable (no microphone / sounddevice).
"""
from __future__ import annotations

import os
import platform
import threading
import time
from typing import Callable, Optional

import numpy as np

from namma_agent.core.logger import logger
from namma_agent.core.wakeword import (
    CHUNK,
    SAMPLE_RATE,
    StreamingDetector,
    WakeHead,
    load_head,
    phrase_for,
)


class AudioRing:
    """A fixed-capacity int16 ring buffer: the newest ``seconds`` of audio, in RAM only.
    ``write`` from the audio callback, ``read`` from the worker; old audio is overwritten."""

    def __init__(self, seconds: float = 2.0):
        self.cap = int(seconds * SAMPLE_RATE)
        self.buf = np.zeros(self.cap, dtype=np.int16)
        self.w = 0          # total samples written
        self.r = 0          # total samples read
        self.lock = threading.Lock()
        self.dropped = 0

    def write(self, samples: np.ndarray) -> None:
        s = np.asarray(samples, dtype=np.int16).reshape(-1)
        if len(s) > self.cap:
            s = s[-self.cap:]
        with self.lock:
            i = self.w % self.cap
            n = min(len(s), self.cap - i)
            self.buf[i:i + n] = s[:n]
            self.buf[: len(s) - n] = s[n:]
            self.w += len(s)
            if self.w - self.r > self.cap:            # the reader fell behind: skip ahead
                self.dropped += self.w - self.r - self.cap
                self.r = self.w - self.cap

    def read(self, n: int) -> Optional[np.ndarray]:
        with self.lock:
            if self.w - self.r < n:
                return None
            i = self.r % self.cap
            k = min(n, self.cap - i)
            out = np.concatenate([self.buf[i:i + k], self.buf[: n - k]])
            self.r += n
            return out

    def clear(self) -> None:
        with self.lock:
            self.buf[:] = 0
            self.r = self.w


def screen_locked() -> bool:
    """True while the Windows session is locked (the secure desktop has the input).
    Other systems: False (the shell's own lock events still pause the spotter)."""
    if platform.system() != "Windows":
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        desk = user32.OpenInputDesktop(0, False, 0x0100)       # DESKTOP_SWITCHDESKTOP
        if not desk:
            return True
        try:
            return not user32.SwitchDesktop(desk)
        finally:
            user32.CloseDesktop(desk)
    except Exception:  # noqa: BLE001
        return False


def _sounddevice_source(ring: AudioRing):
    """Open the default microphone into ``ring``; returns an object with ``close()``."""
    import sounddevice as sd

    def cb(indata, frames, t, status):  # noqa: ARG001 — sounddevice's signature
        ring.write(indata[:, 0])
    stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=CHUNK, callback=cb)
    stream.start()
    return stream


class WakeSpotter:
    def __init__(self, on_wake: Callable[[], None], phrase: Optional[str] = None,
                 head: Optional[WakeHead] = None, source: Optional[Callable[[AudioRing], object]] = None,
                 locked: Callable[[], bool] = screen_locked, on_state: Optional[Callable[[str], None]] = None,
                 detector_factory: Optional[Callable[[WakeHead], StreamingDetector]] = None):
        if phrase is None:
            from namma_agent.config import assistant_name
            phrase = phrase_for(assistant_name())
        self.phrase = phrase
        self.head = head if head is not None else load_head(phrase)
        self.on_wake = on_wake
        self.source = source or _sounddevice_source
        self.locked = locked
        self.on_state = on_state
        self.detector_factory = detector_factory or (lambda h: StreamingDetector(h))
        self.ring = AudioRing()
        self.state = "off"
        self.error = ""
        self.detections = 0
        self.external_lock = False        # the shell's lock-screen event
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- control -------------------------------------------------------------

    def start(self) -> dict:
        if self._thread and self._thread.is_alive():
            return self.status()
        if self.head is None:
            self._set("no_model", f'No wake-word model for "{self.phrase}" yet: run scripts/train_wakeword.py.')
            return self.status()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wake-spotter", daemon=True)
        self._thread.start()
        return self.status()

    def stop(self) -> dict:
        self._stop.set()
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=3)
        self._thread = None
        self.ring.clear()
        self._set("off")
        return self.status()

    def status(self) -> dict:
        return {"state": self.state, "phrase": self.phrase, "error": self.error, "detections": self.detections,
                "threshold": self.head.threshold if self.head else None,
                "model": (self.head.meta if self.head else {})}

    # -- worker ----------------------------------------------------------------

    def _set(self, state: str, error: str = "") -> None:
        changed = state != self.state
        self.state, self.error = state, error
        if changed and self.on_state:
            try:
                self.on_state(state)
            except Exception:  # noqa: BLE001
                pass

    def _is_locked(self) -> bool:
        try:
            return self.external_lock or bool(self.locked())
        except Exception:  # noqa: BLE001
            return False

    def _run(self) -> None:
        try:
            detector = self.detector_factory(self.head)
        except Exception as exc:  # noqa: BLE001
            self._set("unavailable", str(exc))
            return
        stream = None
        last_check = time.monotonic()
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                if stream is None or now - last_check >= 1.0:
                    last_check = now
                    locked = self._is_locked()
                else:
                    locked = False
                if locked:
                    if stream is not None:
                        _close(stream)
                        stream = None
                    self.ring.clear()
                    detector.reset()
                    self._set("paused")
                    self._stop.wait(1.0)
                    continue
                if stream is None:
                    try:
                        stream = self.source(self.ring)
                    except Exception as exc:  # noqa: BLE001 — no mic, no sounddevice
                        msg = str(exc)
                        if isinstance(exc, ImportError):
                            msg = "The wake word needs sounddevice: pip install sounddevice"
                        self._set("unavailable", msg)
                        self._stop.wait(5.0)
                        continue
                    self._set("listening")
                chunk = self.ring.read(CHUNK)
                if chunk is None:
                    self._stop.wait(0.02)
                    continue
                if detector.feed(chunk):
                    self.detections += 1
                    logger.info("[wake] heard \"%s\" (score %.2f)", self.phrase, detector.last_score)
                    try:
                        self.on_wake()
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("[wake] on_wake failed: %s", exc)
        finally:
            if stream is not None:
                _close(stream)
            self.ring.clear()


def _close(stream) -> None:
    try:
        stop = getattr(stream, "stop", None)
        if callable(stop):
            stop()
        stream.close()
    except Exception:  # noqa: BLE001
        pass


# -- the service's one spotter --------------------------------------------------

_spotter: Optional[WakeSpotter] = None
_spot_lock = threading.Lock()


def get() -> Optional[WakeSpotter]:
    return _spotter


def ensure(on_wake: Callable[[], None], on_state: Optional[Callable[[str], None]] = None) -> WakeSpotter:
    global _spotter
    with _spot_lock:
        if _spotter is None:
            _spotter = WakeSpotter(on_wake=on_wake, on_state=on_state)
        return _spotter


def reset_for_tests() -> None:
    global _spotter
    with _spot_lock:
        if _spotter is not None:
            _spotter.stop()
        _spotter = None


def desktop_capable() -> bool:
    """Only the desktop app listens (a headless server or VPS has no one to hear)."""
    from namma_agent.core import desktop
    return desktop.enabled() or os.environ.get("NAMMA_WAKE_FORCE", "") == "1"


# -- the desktop app's wake word: on/off, persisted, wired to the shell ---------

def configured_on(config: dict) -> bool:
    return bool(((config.get("voice") or {}).get("wake_word") or {}).get("enabled", False))


def desktop_hooks():
    """on_wake / on_state for the desktop app: open the voice orb; tell the tray."""
    from namma_agent.core import desktop

    def on_wake():
        desktop.command("voice_orb")

    def on_state(state: str):
        sp = get()
        desktop.publish("desktop_wake", sp.status() if sp else {"state": state})
    return on_wake, on_state


def start_if_configured(config: dict) -> Optional[dict]:
    """Called when the desktop shell attaches: listen if the owner turned the wake word on."""
    if not (configured_on(config) and desktop_capable()):
        return None
    on_wake, on_state = desktop_hooks()
    return ensure(on_wake, on_state).start()


def set_enabled(on: bool, persist: Callable[[bool], None]) -> dict:
    """The tray toggle / Settings switch. ``persist`` saves voice.wake_word.enabled."""
    persist(bool(on))
    if not on:
        sp = get()
        return sp.stop() if sp else {"state": "off"}
    if not desktop_capable():
        return {"state": "unavailable", "error": "The wake word listens in the desktop app only."}
    on_wake, on_state = desktop_hooks()
    return ensure(on_wake, on_state).start()


def status() -> dict:
    sp = get()
    if sp is not None:
        return sp.status()
    from namma_agent.config import assistant_name
    phrase = phrase_for(assistant_name())
    head = load_head(phrase)
    return {"state": "off" if head else "no_model", "phrase": phrase, "error": "", "detections": 0,
            "threshold": head.threshold if head else None, "model": head.meta if head else {}}


def set_locked(locked: bool) -> dict:
    """The shell's lock-screen / unlock-screen events (the polled check covers Windows too)."""
    sp = get()
    if sp is not None:
        sp.external_lock = bool(locked)
        return sp.status()
    return status()
