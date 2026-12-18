"""Phase 26.0 spike: SendInput timing and whether fast typing arrives intact.

Targets: (1) our own Tk text window, (2) Windows 11 Notepad on a new scratch file (Freefall
reported lost / repeated characters there when typing in bursts). Each typing strategy
types the same text; the received text is compared with what was sent.

  per_char      one SendInput call per character, no pause (Namma's desktop_point today)
  paced_15ms    one call per character, 15 ms apart (Freefall's choice)
  chunk_64      64 characters (128 events) per call, 15 ms between calls (26.5's plan)
  one_array     the whole text in one call

Types into the windows this script opens, checks before each burst that one of them is in
front, and stops if not. Moves the mouse once for the click timing.
    python scripts/doom_spike/bench_input.py
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from namma_agent.core import desktop_screen as ds  # noqa: E402

u = ctypes.windll.user32
u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
TEXT = ("The quick brown fox jumps over the lazy dog 0123456789 !@#$%^&*()_+-=[]{};:'\",./<>?| "
        "नमस्ते ಕನ್ನಡ ₹326 é ü ñ — done.")
RUNS = 3


class Abort(Exception):
    pass


def ev(ch, up=False):
    return ds._key_input(char=ch, up=up)


def type_with(strategy: str, text: str, target_hwnds: set) -> float:
    def guard():
        if u.GetForegroundWindow() not in target_hwnds:
            raise Abort("target window not in front")
    t = time.perf_counter()
    if strategy in ("per_char", "paced_15ms"):
        for i, ch in enumerate(text):
            if i % 10 == 0:
                guard()
            ds._send(ev(ch), ev(ch, True))
            if strategy == "paced_15ms":
                time.sleep(0.015)
    elif strategy == "chunk_64":
        for i in range(0, len(text), 64):
            guard()
            part = text[i:i + 64]
            ds._send(*[e for ch in part for e in (ev(ch), ev(ch, True))])
            time.sleep(0.015)
    else:
        guard()
        ds._send(*[e for ch in text for e in (ev(ch), ev(ch, True))])
    return (time.perf_counter() - t) * 1000


def press(*vks):
    ds._send(*[ds._key_input(v) for v in vks], *[ds._key_input(v, up=True) for v in reversed(vks)])


def click_timing(x, y):
    t = time.perf_counter()
    u.SetCursorPos(x, y)
    down, up = ds._M["left"]
    ds._send(ds._mouse_input(down), ds._mouse_input(up))
    return (time.perf_counter() - t) * 1000


def tk_target(results):
    import tkinter as tk
    root = tk.Tk()
    root.title("doom-input-bench")
    root.geometry("900x300+100+100")
    root.attributes("-topmost", True)
    box = tk.Text(root, font=("Segoe UI", 12))
    box.pack(fill="both", expand=True)

    def work():
        time.sleep(0.8)
        results["click_ms"] = round(click_timing(400, 250), 2)
        time.sleep(0.3)
        hw = {u.GetForegroundWindow()}
        for strat in ("per_char", "paced_15ms", "chunk_64", "one_array"):
            oks, times = 0, []
            for _ in range(RUNS):
                root.after(0, lambda: box.delete("1.0", "end"))
                time.sleep(0.2)
                times.append(type_with(strat, TEXT, hw))
                time.sleep(0.6)
                got = {}
                root.after(0, lambda: got.setdefault("t", box.get("1.0", "end-1c")))
                time.sleep(0.2)
                oks += got.get("t") == TEXT
            results[f"tk_{strat}"] = {"ms_median": round(sorted(times)[1], 1), "intact": f"{oks}/{RUNS}"}
        root.after(0, root.destroy)

    threading.Thread(target=work, daemon=True).start()
    root.mainloop()


def notepad_target(results):
    d = tempfile.mkdtemp(prefix="doom-input-")
    f = Path(d) / "doom-type.txt"
    f.write_text("", encoding="utf-8")
    before = u.GetForegroundWindow()
    subprocess.Popen(["notepad.exe", str(f)])
    deadline = time.time() + 10
    hw = 0
    while time.time() < deadline:
        time.sleep(0.3)
        h = u.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, buf, 256)
        if "doom-type" in buf.value:
            hw = h
            break
    if not hw:
        results["notepad"] = "didn't come to the front; skipped"
        return
    time.sleep(1.0)
    for strat in ("per_char", "paced_15ms", "chunk_64", "one_array"):
        oks, times = 0, []
        for _ in range(RUNS):
            press(0x11, ord("A")); press(0x2E)          # select all, delete
            time.sleep(0.3)
            times.append(type_with(strat, TEXT, {hw}))
            time.sleep(1.0)
            press(0x11, ord("S"))
            time.sleep(1.0)
            got = f.read_text(encoding="utf-8-sig", errors="replace")
            oks += got == TEXT
            if got != TEXT and f"notepad_{strat}_sample" not in results:
                results[f"notepad_{strat}_sample"] = {"len_sent": len(TEXT), "len_got": len(got)}
        results[f"notepad_{strat}"] = {"ms_median": round(sorted(times)[1], 1), "intact": f"{oks}/{RUNS}"}
    press(0x11, ord("A")); press(0x2E); press(0x11, ord("S"))
    time.sleep(0.5)
    u.PostMessageW(ctypes.c_void_p(hw), 0x0010, 0, 0)
    time.sleep(0.5)
    if before:
        u.SetForegroundWindow(before)


if __name__ == "__main__":
    out = {"chars": len(TEXT)}
    try:
        tk_target(out)
        notepad_target(out)
    except Abort as exc:
        out["aborted"] = str(exc)
    print(json.dumps(out, indent=1, ensure_ascii=False))
