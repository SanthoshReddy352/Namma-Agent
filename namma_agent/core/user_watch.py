"""Phase 26.6: Doom's watch on the user (Windows).

While the agent drives the computer (and ``LINGER_S`` after its last action), one small
process (``user_watch.cs``, hosted by ``uia_host.ps1``) holds low-level mouse and keyboard
hooks and tells this module, the moment it happens, that the *user* stepped in. The agent's
own input is told apart by Windows' injected flag **and** the ``"NAMA"`` tag win_input puts on
every event, so the agent never pauses itself.

The hooks live in their own process, not a Python thread: a low-level hook that doesn't return
within ``LowLevelHooksTimeout`` (~300 ms) is removed by Windows, and the user's mouse waits on
it meanwhile, so it must never queue behind the GIL.

What comes back (and what this module does with it, through :mod:`desktop_screen`):

* ``user`` (a move past 6 px, a click, the wheel, a key) → :func:`desktop_screen.user_stepped_in`;
* ``esc`` → two within ``ESC_WINDOW`` (by the events' own times) → stop;
* ``session`` lock / logoff / disconnect and ``power`` suspend → stop;
* ``display`` (a monitor added, removed or rescaled) → old frames and marks are dropped;
* ``key_up`` of a watched key → hold-to-talk's release (:mod:`doom_hold`);
* ``tick`` every 0.5 s → the watchdog: input arrived (``idle_ms`` small) that the hooks never
  saw (``hook_ms`` much larger) means Windows dropped them, so they are put back.

No key other than Esc and the watched chord is ever named by the watcher.
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "user_watch.cs"
HOST = HERE / "uia_host.ps1"
ENTRY = "NammaWatch.Watcher"
START_TIMEOUT = 25.0
LINGER_S = 60.0              # hooks stay this long after the agent's last action
RETRY_AFTER = 60.0           # after a failed start, the old polling is used this long
ESC_WINDOW_MS = 800          # two Esc presses this close stop the agent (desktop_screen.ESC_WINDOW)
RESUME_GRACE_MS = 1500       # after Resume, the hand still on the mouse doesn't pause again
WATCHDOG_MISS_MS = 600       # input this much newer than the hooks' last call: they were dropped

_IS_WIN = os.name == "nt"


def _command() -> list[str]:
    """How the watcher is started (tests swap in a fake)."""
    from namma_agent.core.desktop_control import _powershell
    return [_powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(HOST), str(SOURCE), ENTRY]


class _Watch:
    def __init__(self) -> None:
        self.proc: Optional[subprocess.Popen] = None
        self.lock = threading.RLock()
        self.ready = threading.Event()
        self.starting = False
        self.failed_at = 0.0
        self.last_error = ""
        self.started_ms = 0.0
        self.starts = 0
        self.reinstalls = 0
        self.armed = False
        self.last_touch = 0.0
        self.esc_times: list[int] = []
        self.key_cbs: dict[int, Callable[[int], None]] = {}
        self.last_tick: dict = {}
        self.events = 0

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None and self.ready.is_set()

    # ── process ──────────────────────────────────────────────────────────
    def start(self, wait: bool = False) -> bool:
        """Start the watcher (in the background unless ``wait``). False when it can't run."""
        with self.lock:
            if self.alive() or self.starting:
                pass
            elif not _IS_WIN or time.time() - self.failed_at < RETRY_AFTER:
                return False
            else:
                self.starting = True
                self.ready.clear()
                threading.Thread(target=self._spawn, name="user-watch-start", daemon=True).start()
        if wait:
            self.ready.wait(START_TIMEOUT)
        return True

    def _spawn(self) -> None:
        t = time.perf_counter()
        try:
            proc = subprocess.Popen(
                _command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as exc:  # noqa: BLE001
            self._failed(str(exc))
            return
        with self.lock:
            self.proc = proc
        first: dict = {}
        try:
            line = proc.stdout.readline()          # type: ignore[union-attr]
            first = json.loads(line) if line.strip() else {}
        except Exception:  # noqa: BLE001
            first = {}
        if not first.get("ready"):
            self._failed(first.get("error") or "it didn't answer")
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
            return
        self.started_ms = (time.perf_counter() - t) * 1000
        self.starts += 1
        logger.info("[doom] user watch %s ready in %.0f ms", first.get("pid"), self.started_ms)
        with self.lock:
            self.starting = False
            self.ready.set()
            if self.armed:
                self._send({"op": "arm", "grace_ms": 0})
            if self.key_cbs:
                self._send({"op": "watch", "vks": sorted(self.key_cbs)})
        self._pump(proc)

    def _failed(self, why: str) -> None:
        with self.lock:
            self.starting = False
            self.failed_at = time.time()
            self.last_error = f"The input watch didn't start: {why}"
            self.proc = None
        logger.warning("[doom] %s", self.last_error)

    def _pump(self, proc: subprocess.Popen) -> None:
        try:
            for line in proc.stdout:               # type: ignore[union-attr]
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                self.events += 1
                try:
                    self.handle(ev)
                except Exception as exc:  # noqa: BLE001 — one bad event never ends the watch
                    logger.debug("[doom] watch event failed: %s", exc)
        except Exception:  # noqa: BLE001
            pass
        with self.lock:
            if self.proc is proc:
                self.proc = None
                self.ready.clear()

    def _send(self, op: dict) -> bool:
        p = self.proc
        if p is None or p.poll() is not None or p.stdin is None:
            return False
        try:
            p.stdin.write(json.dumps(op) + "\n")
            p.stdin.flush()
            return True
        except Exception:  # noqa: BLE001
            return False

    def stop(self) -> None:
        with self.lock:
            p, self.proc = self.proc, None
            self.ready.clear()
            self.armed = False
        if p is None:
            return
        try:
            p.stdin.close()                        # type: ignore[union-attr]
            p.wait(timeout=2)
        except Exception:  # noqa: BLE001
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass

    # ── events ───────────────────────────────────────────────────────────
    def handle(self, ev: dict) -> None:
        from namma_agent.core import desktop_screen as ds
        kind = ev.get("ev")
        if kind == "user":
            ds.user_stepped_in(str(ev.get("kind") or "input"))
        elif kind == "esc":
            t = int(ev.get("t") or 0)
            self.esc_times = [x for x in self.esc_times if 0 <= t - x < ESC_WINDOW_MS] + [t]
            if len(self.esc_times) >= 2:
                self.esc_times = []
                ds.stop("esc twice")
        elif kind == "key_up":
            cb = self.key_cbs.get(int(ev.get("vk") or 0))
            if cb:
                cb(int(ev["vk"]))
        elif kind in ("session", "power"):
            ds.system_event(str(ev.get("what") or kind))
        elif kind == "display":
            ds.system_event("display")
        elif kind == "tick":
            self.last_tick = ev
            idle, hook = ev.get("idle_ms"), ev.get("hook_ms")
            if not ev.get("hooked", True) or (
                    isinstance(idle, int) and isinstance(hook, int) and 0 <= idle < 2000
                    and hook - idle > WATCHDOG_MISS_MS):
                self.reinstalls += 1
                logger.warning("[doom] input hooks went quiet (input %s ms ago, hooks %s ms): re-installing",
                               idle, hook)
                self._send({"op": "reinstall"})


_watch = _Watch()


def available() -> bool:
    return _watch.alive() or (_IS_WIN and time.time() - _watch.failed_at >= RETRY_AFTER)


def running() -> bool:
    """The hooks are in and reporting (so the polling fallbacks aren't needed)."""
    return _watch.alive()


def touch() -> bool:
    """The agent is acting: make sure the watch runs and is armed. False when it can't run."""
    _watch.last_touch = time.time()
    if not _watch.start():
        return False
    if not _watch.armed:
        arm(0)
    return True


def arm(grace_ms: int = 0) -> None:
    """Count the user's input from now (``grace_ms`` later: after Resume)."""
    _watch.armed = True
    _watch.esc_times = []
    _watch._send({"op": "arm", "grace_ms": int(grace_ms)})


def disarm() -> None:
    _watch.armed = False
    _watch._send({"op": "disarm"})


def watch_keys(vks: list[int], on_up: Optional[Callable[[int], None]]) -> bool:
    """Hold to talk during a run: call ``on_up(vk)`` when one of ``vks`` is let go (``None``
    stops watching). False when the watch isn't running (the caller polls instead)."""
    if not running():
        return False
    _watch.key_cbs = {int(v): on_up for v in vks} if on_up else {}
    return _watch._send({"op": "watch", "vks": sorted(_watch.key_cbs)})


def prewarm() -> None:
    """Doom's capture started: start the watch so it's ready for the first action."""
    _watch.last_touch = time.time()
    _watch.start()


def stats() -> dict:
    return {"alive": _watch.alive(), "armed": _watch.armed, "starts": _watch.starts,
            "start_ms": round(_watch.started_ms), "reinstalls": _watch.reinstalls,
            "events": _watch.events, "last_error": _watch.last_error, "tick": dict(_watch.last_tick)}


def stop() -> None:
    _watch.stop()


def _reaper() -> None:
    while True:
        time.sleep(5)
        try:
            if _watch.proc is not None and not _watch.key_cbs \
                    and time.time() - _watch.last_touch > LINGER_S:
                logger.info("[doom] user watch idle: removing the hooks")
                _watch.stop()
        except Exception:  # noqa: BLE001
            pass


threading.Thread(target=_reaper, name="user-watch-reaper", daemon=True).start()
atexit.register(stop)
