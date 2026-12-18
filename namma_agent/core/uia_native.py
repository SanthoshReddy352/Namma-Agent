"""Phase 26.5: the UI Automation worker (Windows).

Reading a window used to start a new PowerShell for every call and walk the tree one
cross-process call per property (0.9–1.5 s a read, measured in 26.0), through the managed
``System.Windows.Automation`` client, which on Windows 11 gives classic Win32 and WinForms
controls as bare "Pane"s (seen live in 26.4). Now one long-lived process runs
``uia_native.cs`` (compiled by ``uia_host.ps1`` when it starts): the native COM client
(``CUIAutomation8``), one ``CacheRequest`` per read, JSON lines in and out.

* started on first use, or early by :func:`prewarm` (Doom's capture starting is the hint);
* a call that takes too long kills it; the next call starts a fresh one;
* if it can't start (no PowerShell, a compile error), :class:`WorkerError` tells the caller
  to use the old one-shot scripts in ``desktop_control`` instead;
* it exits when its stdin closes (this process quit) and is stopped after ``IDLE_S`` idle.

Nothing here reads a password box's text: the worker blanks it before it leaves that process.
"""
from __future__ import annotations

import atexit
import itertools
import json
import logging
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "uia_native.cs"
HOST = HERE / "uia_host.ps1"
START_TIMEOUT = 25.0          # PowerShell + compiling the C# (about 1–2 s; slow disks more)
CALL_TIMEOUT = 15.0           # the worker's own UIA timeouts are 2 s connect / 5 s per call
IDLE_S = 600.0                # stop it after 10 minutes unused
RETRY_AFTER = 60.0            # after a failed start, use the old scripts for this long

_IS_WIN = os.name == "nt"


class WorkerError(RuntimeError):
    """The worker isn't usable: fall back to the one-shot scripts."""


class CallTimeout(RuntimeError):
    """The window took too long to answer (the worker was restarted)."""


def _command() -> list[str]:
    """How the worker is started (tests swap in a fake)."""
    from namma_agent.core.desktop_control import _powershell  # its PowerShell finder
    return [_powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(HOST), str(SOURCE)]


class _Worker:
    def __init__(self) -> None:
        self.proc: Optional[subprocess.Popen] = None
        self.lines: "queue.Queue[Optional[str]]" = queue.Queue()
        self.lock = threading.RLock()
        self.ids = itertools.count(1)
        self.failed_at = 0.0
        self.last_error = ""
        self.started_ms = 0.0
        self.starts = 0
        self.last_used = 0.0

    # ── process ──────────────────────────────────────────────────────────
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _spawn(self) -> None:
        t = time.perf_counter()
        self.lines = queue.Queue()
        self.proc = subprocess.Popen(
            _command(),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        proc, lines = self.proc, self.lines

        def pump() -> None:
            try:
                for line in proc.stdout:          # type: ignore[union-attr]
                    lines.put(line)
            except Exception:  # noqa: BLE001 — closed pipe on kill
                pass
            lines.put(None)

        threading.Thread(target=pump, name="uia-worker-out", daemon=True).start()
        first = self._read(START_TIMEOUT)
        if not first or not first.get("ready"):
            err = (first or {}).get("error") or "it didn't answer"
            self.kill()
            raise WorkerError(f"The UI Automation worker didn't start: {err}")
        self.starts += 1
        self.started_ms = (time.perf_counter() - t) * 1000
        logger.info("[uia] worker %s ready in %.0f ms", first.get("pid"), self.started_ms)

    def ensure(self) -> None:
        if self.alive():
            return
        if not _IS_WIN:
            raise WorkerError("UI Automation is Windows only.")
        if time.time() - self.failed_at < RETRY_AFTER:
            raise WorkerError(self.last_error or "The UI Automation worker failed to start.")
        try:
            self._spawn()
        except (OSError, WorkerError, Exception) as exc:  # noqa: BLE001
            self.failed_at = time.time()
            self.last_error = str(exc)
            logger.warning("[uia] worker failed to start: %s", exc)
            raise WorkerError(str(exc)) from exc

    def kill(self) -> None:
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            p.stdin.close()               # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass
        try:
            p.wait(timeout=1.5)
        except Exception:  # noqa: BLE001
            p.kill()

    # ── lines ────────────────────────────────────────────────────────────
    def _read(self, timeout: float) -> Optional[dict]:
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            try:
                line = self.lines.get(timeout=left)
            except queue.Empty:
                return None
            if line is None:              # the process ended
                return {"ok": False, "dead": True, "error": "The UI Automation worker stopped."}
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue

    def call(self, op: str, timeout: float = CALL_TIMEOUT, **req) -> dict:
        with self.lock:
            self.ensure()
            rid = next(self.ids)
            try:
                self.proc.stdin.write(json.dumps({"op": op, "id": rid, **req}) + "\n")   # type: ignore[union-attr]
                self.proc.stdin.flush()   # type: ignore[union-attr]
            except (OSError, ValueError) as exc:
                self.kill()
                raise WorkerError("The UI Automation worker stopped.") from exc
            deadline = time.monotonic() + timeout
            while True:
                out = self._read(max(0.05, deadline - time.monotonic()))
                if out is None:
                    self.kill()           # a hung window: start clean next time
                    raise CallTimeout("The window took too long to answer.")
                if out.get("dead"):
                    self.kill()
                    raise WorkerError(out["error"])
                if out.get("id") == rid:
                    self.last_used = time.time()
                    return out


_worker = _Worker()


def available() -> bool:
    """True when the worker can be used here (it may still fail to start: WorkerError)."""
    return _IS_WIN and SOURCE.exists() and HOST.exists() and time.time() - _worker.failed_at >= RETRY_AFTER


def call(op: str, timeout: float = CALL_TIMEOUT, **req) -> dict:
    """One request. Raises WorkerError (use the fallback) or CallTimeout (tell the model)."""
    if not available():
        raise WorkerError(_worker.last_error or "The UI Automation worker isn't available here.")
    return _worker.call(op, timeout=timeout, **req)


def prewarm() -> None:
    """Start the worker in the background (about 1–2 s) so the first read is fast."""
    if not available() or _worker.alive():
        return

    def go() -> None:
        try:
            with _worker.lock:
                _worker.ensure()
        except WorkerError:
            pass

    threading.Thread(target=go, name="uia-prewarm", daemon=True).start()


def stats() -> dict:
    return {"alive": _worker.alive(), "starts": _worker.starts, "start_ms": round(_worker.started_ms),
            "last_error": _worker.last_error}


def stop() -> None:
    with _worker.lock:
        _worker.kill()


def _idle_reaper() -> None:
    while True:
        time.sleep(30)
        if _worker.alive() and _worker.last_used and time.time() - _worker.last_used > IDLE_S:
            if _worker.lock.acquire(timeout=1):
                try:
                    _worker.kill()
                    logger.info("[uia] worker stopped after %d s idle", IDLE_S)
                finally:
                    _worker.lock.release()


if _IS_WIN:
    atexit.register(stop)
    threading.Thread(target=_idle_reaper, name="uia-idle", daemon=True).start()
