"""Phase 26.12: Doom's "Check my setup" (Settings → Doom, and ``python -m namma_agent doctor doom``).

Each part answers {id, status: ok | warn | fail | skip, title, detail, fix} (warn: works, with a
caveat):

* ``platform`` — the Windows build (2004+ for leaving windows out of captures) and Windows on ARM;
* ``displays`` — every display can be captured, and the picture isn't black;
* ``hidden`` — Doom's own windows (panel, layer, frames) are left out of screen captures;
* ``uia`` — UI Automation reads a scratch window the check opens (and closes);
* ``input`` — real typing reaches that window (``SendInput``), checked by reading it back. Keys
  go only to the scratch window, checked in front before each one; the window that was in front
  before gets the focus back;
* ``hooks`` — the watch's mouse and keyboard hooks are in and saw that typing;
* ``model`` — Doom's model answers a picture (one short call; its ₹ is shown first, so the
  caller runs it only when asked: :func:`model_cost` then ``run(["model"])``).

The mic level is checked in the browser, where Doom's microphone is (Settings → Doom).
"""
from __future__ import annotations

import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

PARTS = ("platform", "displays", "hidden", "uia", "input", "hooks", "model")
LOCAL_PARTS = PARTS[:-1]
HERE = Path(__file__).resolve().parent
WINDOW_SCRIPT = HERE / "doom_check_window.ps1"
FIELD = "Doom check field"
PROBE = "doom"
#: Doom's own windows, by the end of their titles (desktop/src/main.js).
OWN_TITLES = (" — Doom", " — on-screen layer", " — screen frames")
WDA_EXCLUDEFROMCAPTURE = 0x11
WDA_MONITOR = 0x01
#: A model check: one picture (about 1,400 tokens at 1366×768) + the ask and the tool.
CHECK_USAGE = {"input_tokens": 1800, "output_tokens": 80}
_IS_WIN = os.name == "nt"

TITLES = {"platform": "Windows version", "displays": "Screen capture", "hidden": "Doom's windows hidden from captures",
          "uia": "Reading apps (UI Automation)", "input": "Typing (real keyboard input)",
          "hooks": "Watching for your mouse and keys", "model": "Doom's model sees pictures"}


def _res(part: str, status: str, detail: str, fix: str = "") -> dict:
    return {"id": part, "status": status, "title": TITLES[part], "detail": detail, "fix": fix}


# ── Windows itself (26.13) ──────────────────────────────────────────────────

def check_platform() -> dict:
    from namma_agent.core import doom_safety
    build = doom_safety.windows_build()
    if not build:
        return _res("platform", "fail", "Couldn't read the Windows version.")
    if build < 17763:
        return _res("platform", "fail", f"Windows build {build} is older than Doom supports (Windows 10 1809).",
                    "Update Windows.")
    notes = []
    status = "ok"
    if build < doom_safety.MIN_EXCLUDE_BUILD:
        status = "warn"
        notes.append("Windows can't leave Doom's windows out of screen pictures before Windows 10 2004, "
                     "so they're hidden for a moment at each picture and may flicker")
    if doom_safety.native_arm():
        status = "warn"
        notes.append("Windows on ARM: Doom runs through x64 emulation there and hasn't been tested")
    main = f"Windows build {build}" + (" (Windows 11)" if build >= 22000 else "")
    fix = "Update to Windows 10 2004 or later." if build < doom_safety.MIN_EXCLUDE_BUILD else ""
    return _res("platform", status, main + (". " + "; ".join(notes) + "." if notes else "."), fix)


# ── displays ────────────────────────────────────────────────────────────────

def _grab(box: tuple[int, int, int, int]):
    from PIL import ImageGrab
    return ImageGrab.grab(bbox=box, all_screens=True)


def check_displays() -> dict:
    from namma_agent.core import screen_feed
    try:
        boxes = screen_feed.monitors()
    except Exception as exc:  # noqa: BLE001
        return _res("displays", "fail", f"Windows didn't list the displays: {exc}")
    if not boxes:
        return _res("displays", "fail", "No display found.")
    black, failed = [], []
    for n, box in enumerate(boxes, 1):
        try:
            img = _grab(box).convert("L")
        except Exception as exc:  # noqa: BLE001
            failed.append(f"display {n}: {str(exc)[:80]}")
            continue
        lo, hi = img.getextrema()
        if hi <= 8:                                   # all (nearly) black
            black.append(n)
    if failed:
        return _res("displays", "fail", "Couldn't capture " + "; ".join(failed) + ".",
                    "Make sure the session isn't locked, then try again.")
    if black:
        which = ", ".join(str(b) for b in black)
        return _res("displays", "fail", f"Display {which} came back black.",
                    "A locked screen, a protected video or a remote session can hide the screen. "
                    "Unlock it or close the protected window, then try again.")
    many = f"All {len(boxes)} displays" if len(boxes) > 1 else "The display"
    return _res("displays", "ok", f"{many} captured.")


# ── Doom's windows left out of captures ─────────────────────────────────────

def _own_windows() -> list[tuple[int, str, int]]:
    """(handle, title, display affinity) of the desktop app's Doom windows."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    parent = int(os.environ.get("NAMMA_DESKTOP_PARENT_PID") or 0)
    out: list[tuple[int, str, int]] = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(h, _l):
        n = user32.GetWindowTextLengthW(h)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(h, buf, n + 1)
        title = buf.value
        if not title.endswith(OWN_TITLES):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if parent and pid.value != parent:
            return True
        aff = wintypes.DWORD()
        user32.GetWindowDisplayAffinity(h, ctypes.byref(aff))
        out.append((int(h), title, int(aff.value)))
        return True

    user32.EnumWindows(proc(each), 0)
    return out


def check_hidden() -> dict:
    try:
        wins = _own_windows()
    except Exception as exc:  # noqa: BLE001
        return _res("hidden", "fail", f"Couldn't read the windows: {exc}")
    if not wins:
        return _res("hidden", "skip", "Doom's windows aren't open. Open the desktop app with Doom on, "
                                      "press the shortcut once, then check again.")
    shown = [t.split(" — ")[-1] for _h, t, a in wins if a not in (WDA_EXCLUDEFROMCAPTURE, WDA_MONITOR)]
    if shown:
        return _res("hidden", "fail", f"These show up in screen pictures: {', '.join(shown)}.",
                    "Update Windows 10 to version 2004 or later (needed to hide a window from captures).")
    return _res("hidden", "ok", f"{len(wins)} of Doom's windows are left out of screen pictures.")


# ── the scratch window: UIA, typing, hooks ──────────────────────────────────

class _Scratch:
    """The check's own window: opened, found, closed (never left behind: it also closes itself)."""

    def __init__(self) -> None:
        from namma_agent.config import assistant_name
        self.title = f"{assistant_name()} — Doom setup check"
        self.proc: Optional[subprocess.Popen] = None
        self.handle = 0

    def open(self, timeout: float = 15.0) -> int:
        import ctypes

        from namma_agent.core.desktop_control import _powershell
        self.proc = subprocess.Popen(
            [_powershell(), "-NoProfile", "-NonInteractive", "-STA", "-ExecutionPolicy", "Bypass",
             "-File", str(WINDOW_SCRIPT), self.title],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            h = ctypes.windll.user32.FindWindowW(None, self.title)
            if h:
                self.handle = int(h)
                time.sleep(0.4)                       # let it draw and focus its field
                return self.handle
            if self.proc.poll() is not None:
                break
            time.sleep(0.1)
        return 0

    def field(self) -> Optional[dict]:
        from namma_agent.core import desktop_control as dc
        nodes = dc.read_tree(self.handle, max_nodes=60).get("nodes") or []
        return next((n for n in nodes if n.get("name") == FIELD), None)

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(5)
            except Exception:  # noqa: BLE001
                pass


def _type_probe(scratch: _Scratch) -> str:
    """Type :data:`PROBE` into the scratch window only. Returns "" or why not."""
    from namma_agent.core import win_input
    prev = win_input.foreground()
    try:
        try:
            win_input.bring_to_front(scratch.handle)
        except win_input.InputError as exc:
            return f"Couldn't bring the check's window to the front ({exc})."
        if win_input.root_of(win_input.foreground()) != scratch.handle:
            return "Another window stayed in front, so nothing was typed."
        win_input.type_text(PROBE, target_root=scratch.handle)
        return ""
    except win_input.Interrupted as exc:
        return f"Stopped: {exc}"
    except win_input.InputError as exc:
        return str(exc)
    finally:
        if prev and prev != scratch.handle:
            # Give the focus back gently: a plain request, never a minimise or a click on their window.
            try:
                import ctypes
                ctypes.windll.user32.SetForegroundWindow(prev)
            except Exception:  # noqa: BLE001
                pass


def check_window(parts: tuple[str, ...]) -> list[dict]:
    """The UIA, input and hooks parts, around one scratch window."""
    from namma_agent.core import user_watch
    out: dict[str, dict] = {}
    want_hooks = "hooks" in parts
    if want_hooks:
        user_watch.prewarm()
    scratch = _Scratch()
    try:
        if not scratch.open():
            why = "The check's window didn't open (PowerShell may be blocked)."
            for p in ("uia", "input"):
                if p in parts:
                    out[p] = _res(p, "fail", why, "Allow Windows PowerShell to run, then try again.")
        else:
            field = None
            try:
                field = scratch.field()
            except Exception as exc:  # noqa: BLE001
                if "uia" in parts:
                    out["uia"] = _res("uia", "fail", f"UI Automation failed: {str(exc)[:160]}")
            if "uia" in parts and "uia" not in out:
                out["uia"] = (_res("uia", "ok", "Read the check's window and found its text box.") if field else
                              _res("uia", "fail", "UI Automation read the window but not its text box.",
                                   "Restart the PC; if it keeps failing, UI Automation is broken on it."))
            if "input" in parts:
                why = _type_probe(scratch)
                time.sleep(0.3)
                got = ""
                try:
                    got = str((scratch.field() or {}).get("value") or "")
                except Exception:  # noqa: BLE001
                    pass
                if why:
                    out["input"] = _res("input", "fail", why, "Leave the mouse and keyboard alone during the check.")
                elif PROBE in got:
                    out["input"] = _res("input", "ok", f"Typed “{PROBE}” into the check's window and read it back.")
                else:
                    out["input"] = _res("input", "fail", f"Typed “{PROBE}” but the window shows “{got}”.",
                                        "Another program may be blocking simulated keys (some games, "
                                        "anti-cheat or remote tools do).")
        if want_hooks:
            out["hooks"] = _hooks_result(user_watch)
    finally:
        scratch.close()
    return [out[p] for p in parts if p in out]


def _hooks_result(user_watch) -> dict:
    end = time.monotonic() + 25
    while not user_watch.running() and time.monotonic() < end:
        time.sleep(0.2)
    if not user_watch.running():
        st = user_watch.stats()
        return _res("hooks", "fail", f"The watch didn't start{': ' + st['last_error'] if st.get('last_error') else ''}.",
                    "Without it, Doom can't tell when you take over. Restart the app and try again.")
    time.sleep(0.7)                                   # the next tick (every 0.5 s)
    tick = user_watch.stats().get("tick") or {}
    hook_ms = tick.get("hook_ms")
    if tick.get("hooked") is False:
        return _res("hooks", "fail", "Windows removed the hooks.", "Restart the app and try again.")
    if isinstance(hook_ms, int) and hook_ms < 3000:
        return _res("hooks", "ok", f"The hooks are in and saw input {hook_ms} ms ago.")
    return _res("hooks", "fail", "The hooks are in but saw no input.",
                "Another program may be catching keys first. Restart the app and try again.")


# ── the model ───────────────────────────────────────────────────────────────

def model_cost(provider) -> dict:
    """What the model part would cost, shown before it runs: {label, model, inr (None: unknown)}."""
    from namma_agent.core import doom, pricing
    p = doom.only_one(provider)
    model = str(getattr(p, "model", "") or "")
    usd = pricing.cost_usd(model, CHECK_USAGE)
    rate = float(doom.settings().get("_inr_per_usd") or 0) or doom.FALLBACK_INR_PER_USD
    dest = doom.screen_dest(p)
    return {"label": dest["label"], "model": model, "local": dest["local"],
            "inr": None if usd is None else round(usd * rate, 2)}


def check_model(provider) -> dict:
    """One short call: the 26.7 coordinate check (a synthetic picture, never the user's screen).
    Its answer is remembered, as on a first run."""
    from namma_agent.core import doom, doom_grid
    p = doom.only_one(provider)
    if p is None or not getattr(p, "model", ""):
        return _res("model", "fail", "No model is set up.", "Add one in Settings → Model.")
    out = doom_grid.learn(p)
    grid, name = out.get("grid"), getattr(p, "model", "")
    if grid in doom_grid.GRIDS:
        return _res("model", "ok", f"{name} saw the test picture and clicked the right place.")
    if grid == "no_vision":
        return _res("model", "fail", f"{name} can't see pictures.", "Pick a vision model for Doom.")
    if grid == "fail":
        return _res("model", "fail", f"{name} saw the picture but clicked the wrong place.",
                    "Pick another model for Doom: this one misses on-screen targets.")
    return _res("model", "fail", f"The call failed: {out.get('error') or 'no answer'}.",
                "Check the model's key and connection, then try again.")


# ── all of it ───────────────────────────────────────────────────────────────

def run(parts=None, provider=None, on_result: Optional[Callable[[dict], None]] = None) -> list[dict]:
    """Run the asked parts (default: every local part; ``model`` only when named)."""
    want = tuple(p for p in (parts or LOCAL_PARTS) if p in PARTS)
    results: list[dict] = []

    def add(r: dict) -> None:
        results.append(r)
        if on_result:
            on_result(r)

    local = [p for p in want if p != "model"]
    if local and not _IS_WIN:
        for p in local:
            add(_res(p, "skip", "Doom acts on Windows only; this part runs on the PC with the desktop app."))
        local = []
    for p in local:
        if p not in ("platform", "displays", "hidden"):
            continue
        try:
            add({"platform": check_platform, "displays": check_displays, "hidden": check_hidden}[p]())
        except Exception as exc:  # noqa: BLE001 — a check reports, never raises
            add(_res(p, "fail", f"The check itself failed: {str(exc)[:160]}"))
    win = tuple(p for p in local if p in ("uia", "input", "hooks"))
    if win:
        try:
            for r in check_window(win):
                add(r)
        except Exception as exc:  # noqa: BLE001
            for p in win:
                add(_res(p, "fail", f"The check itself failed: {str(exc)[:160]}"))
    if "model" in want:
        try:
            add(check_model(provider))
        except Exception as exc:  # noqa: BLE001
            add(_res("model", "fail", f"The check itself failed: {str(exc)[:160]}"))
    logger.info("[doom] setup check: %s", ", ".join(f"{r['id']}={r['status']}" for r in results))
    return results
