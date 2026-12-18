"""Phase 26.0 spike: time the screen-capture candidates on this PC.

For each method: N frames of the primary display, each timed from "frame wanted" to
"JPEG bytes ready" (grab -> long edge <= 1366 -> JPEG q70), plus the change-gate
thumbnail cost and the process CPU used. A small animated window keeps the screen
changing so methods that only report changed frames (DXGI duplication) always have one.

Run with any Python that has the method's package:
    python scripts/doom_spike/bench_capture.py pillow
    <scratch venv>/python scripts/doom_spike/bench_capture.py dxcam wgc
Prints one JSON line per method. Nothing is written to disk.
"""
from __future__ import annotations

import ctypes
import io
import json
import os
import statistics
import subprocess
import sys
import threading
import time

ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

from PIL import Image  # noqa: E402

N = int(os.environ.get("DOOM_BENCH_N", "200"))
MAX_EDGE = 1366
ANIMATOR = r"""
import tkinter as tk
r = tk.Tk(); r.geometry("220x90+20+20"); r.attributes("-topmost", True); r.title("doom-bench-animator")
l = tk.Label(r, font=("Segoe UI", 36), text="0"); l.pack(fill="both", expand=True)
n = [0]
def tick():
    n[0] += 1; l.config(text=str(n[0]), bg="#%06x" % ((n[0] * 2654435761) & 0xFFFFFF)); r.after(16, tick)
tick(); r.after(int(__import__("sys").argv[1]) * 1000, r.destroy); r.mainloop()
"""


def encode(img: Image.Image) -> bytes:
    w, h = img.size
    s = min(1.0, MAX_EDGE / max(w, h))
    if s < 1.0:
        img = img.resize((round(w * s), round(h * s)), Image.Resampling.BILINEAR)
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=70)
    return buf.getvalue()


def thumb(img: Image.Image) -> Image.Image:
    return img.convert("L").resize((96, 60), Image.Resampling.BILINEAR)


def pct(xs, p):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(len(xs) * p))], 1)


def run(name: str, setup):
    grab, close = setup()
    # warm up
    for _ in range(5):
        grab()
    grab_ms, total_ms, thumb_ms, sizes = [], [], [], []
    cpu0, wall0 = time.process_time(), time.perf_counter()
    for _ in range(N):
        t0 = time.perf_counter()
        img = grab()
        t1 = time.perf_counter()
        data = encode(img)
        t2 = time.perf_counter()
        thumb(img)
        t3 = time.perf_counter()
        grab_ms.append((t1 - t0) * 1000)
        total_ms.append((t2 - t0) * 1000)
        thumb_ms.append((t3 - t2) * 1000)
        sizes.append(len(data))
        time.sleep(0.05)               # ~ the 4 fps budget leaves gaps; measure CPU with them
    cpu = time.process_time() - cpu0
    wall = time.perf_counter() - wall0
    # idle cost: what the method burns while nobody asks for a frame (streams keep running)
    cpu1 = time.process_time()
    time.sleep(3)
    idle_cpu = (time.process_time() - cpu1) / 3 * 100 / os.cpu_count()
    close()
    print(json.dumps({
        "method": name, "frames": N, "size": list(img.size),
        "grab_p50_ms": pct(grab_ms, .5), "grab_p95_ms": pct(grab_ms, .95),
        "to_jpeg_p50_ms": pct(total_ms, .5), "to_jpeg_p95_ms": pct(total_ms, .95),
        "thumb_p50_ms": pct(thumb_ms, .5),
        "jpeg_kb_p50": round(statistics.median(sizes) / 1024, 1),
        "cpu_pct_of_machine": round(cpu / wall * 100 / os.cpu_count(), 2),
        "idle_cpu_pct_of_machine": round(idle_cpu, 2),
    }), flush=True)


def setup_pillow():
    from PIL import ImageGrab
    return (lambda: ImageGrab.grab()), (lambda: None)


def setup_pillow_all():
    from PIL import ImageGrab
    return (lambda: ImageGrab.grab(all_screens=True)), (lambda: None)


def setup_dxcam():
    import dxcam
    cam = dxcam.create(output_color="RGB", processor_backend="numpy")
    last = [None]

    def grab():
        t_end = time.perf_counter() + 1.0
        while time.perf_counter() < t_end:
            f = cam.grab()
            if f is not None:
                last[0] = f
                return Image.fromarray(f)
            time.sleep(0.001)
        return Image.fromarray(last[0])     # nothing changed in 1 s: the last frame is current
    return grab, (lambda: cam.release())


def setup_wgc():
    from windows_capture import WindowsCapture
    latest = {"buf": None}
    ready = threading.Event()
    cap = WindowsCapture(cursor_capture=False, draw_border=False, monitor_index=1)

    @cap.event
    def on_frame_arrived(frame, control):
        latest["buf"] = frame.frame_buffer.copy()     # BGRA
        ready.set()

    @cap.event
    def on_closed():
        pass

    t0 = time.perf_counter()
    control = cap.start_free_threaded()
    ready.wait(5)
    print(json.dumps({"method": "wgc", "first_frame_ms": round((time.perf_counter() - t0) * 1000, 1)}), flush=True)

    def grab():
        buf = latest["buf"]
        return Image.frombuffer("RGBA", (buf.shape[1], buf.shape[0]), buf, "raw", "BGRA", 0, 1)
    return grab, (lambda: control.stop())


METHODS = {"pillow": setup_pillow, "pillow_all": setup_pillow_all, "dxcam": setup_dxcam, "wgc": setup_wgc}

if __name__ == "__main__":
    names = sys.argv[1:] or ["pillow"]
    anim = subprocess.Popen([sys.executable, "-c", ANIMATOR, str(60 * len(names))])
    time.sleep(1.5)
    try:
        for n in names:
            try:
                run(n, METHODS[n])
            except Exception as exc:  # noqa: BLE001
                print(json.dumps({"method": n, "error": f"{type(exc).__name__}: {exc}"}), flush=True)
    finally:
        anim.kill()
