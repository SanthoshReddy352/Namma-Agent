"""Phase 26.0 spike: which free model can see a screenshot well enough to click, and how fast.

A synthetic 1366x768 screenshot (a "Save as" dialog drawn with Pillow, nothing from the
real screen) is sent with one tool, click(x, y, what). A run passes when the model calls
click with a point inside the Save button. Timed from request to the complete tool call.
Keys are read from .env into this process only and never printed.
    python scripts/doom_spike/bench_model.py [model ...]
"""
from __future__ import annotations

import base64
import io
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
SAVE_BOX = (1010, 560, 1130, 600)
MODELS = sys.argv[1:] or ["minimaxai/minimax-m3.1-flash", "google/gemma-3-12b-it",
                          "nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"]
RUNS = 3


def env_key(*names):
    env = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return next((env[n] for n in names if env.get(n)), "")


def screenshot() -> str:
    img = Image.new("RGB", (1366, 768), "#1f6feb")
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype("segoeui.ttf", 16)
        fb = ImageFont.truetype("segoeuib.ttf", 18)
    except OSError:
        f = fb = ImageFont.load_default()
    d.rectangle((0, 728, 1366, 768), fill="#202020")                       # taskbar
    d.rectangle((60, 40, 1300, 700), fill="#ffffff", outline="#999999")     # app window
    d.text((80, 50), "notes.txt - Notepad", fill="#000", font=f)
    d.text((80, 90), "File   Edit   View", fill="#000", font=f)
    d.rectangle((380, 200, 1160, 620), fill="#f3f3f3", outline="#666666", width=2)   # dialog
    d.text((400, 212), "Save as", fill="#000", font=fb)
    d.text((400, 260), "Documents  >  Notes", fill="#333", font=f)
    d.text((400, 470), "File name:", fill="#000", font=f)
    d.rectangle((500, 465, 1130, 495), fill="#fff", outline="#888")
    d.text((508, 470), "notes.txt", fill="#000", font=f)
    d.text((400, 515), "Save as type:  Text documents (*.txt)", fill="#000", font=f)
    d.rectangle((880, 560, 1000, 600), fill="#e5e5e5", outline="#888")          # Cancel
    d.text((915, 570), "Cancel", fill="#000", font=f)
    d.rectangle(SAVE_BOX, fill="#0067c0", outline="#004e92")                       # Save
    d.text((1052, 570), "Save", fill="#fff", font=f)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=70)
    return base64.b64encode(buf.getvalue()).decode()


TOOL = {"type": "function", "function": {
    "name": "click", "description": "Click at a point in the screenshot (pixels, origin top-left, image is 1366x768).",
    "parameters": {"type": "object", "properties": {
        "x": {"type": "number"}, "y": {"type": "number"}, "what": {"type": "string"}},
        "required": ["x", "y", "what"]}}}


def ask(model: str, key: str, img_b64: str) -> dict:
    body = {"model": model, "max_tokens": 400, "temperature": 0, "tools": [TOOL], "tool_choice": "auto",
            "messages": [
                {"role": "system", "content": "You operate a Windows computer by calling tools. Be brief."},
                {"role": "user", "content": [
                    {"type": "text", "text": "Save the file: click the Save button in this dialog."},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}}]}]}
    req = urllib.request.Request("https://integrate.api.nvidia.com/v1/chat/completions",
                                 data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    t = time.perf_counter()
    try:
        r = json.load(urllib.request.urlopen(req, timeout=180))
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}: {e.read()[:160].decode(errors='replace')}"}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"[:200]}
    secs = round(time.perf_counter() - t, 2)
    msg = r["choices"][0]["message"]
    calls = msg.get("tool_calls") or []
    if not calls:
        return {"secs": secs, "pass": False, "said": (msg.get("content") or "")[:160]}
    a = json.loads(calls[0]["function"]["arguments"] or "{}")
    x, y = float(a.get("x", -1)), float(a.get("y", -1))
    grid = "pixels"
    if 0 <= x <= 1 and 0 <= y <= 1:            # some models answer in 0..1 fractions of the image
        x, y, grid = x * 1366, y * 768, "0-1"
    elif x <= 1000 and y <= 1000 and (x > 1366 or y > 768):
        x, y, grid = x / 1000 * 1366, y / 1000 * 768, "0-1000"
    inside = SAVE_BOX[0] <= x <= SAVE_BOX[2] and SAVE_BOX[1] <= y <= SAVE_BOX[3]
    return {"secs": secs, "pass": inside, "grid": grid, "x": round(x), "y": round(y), "what": str(a.get("what", ""))[:40],
            "tokens_in": r.get("usage", {}).get("prompt_tokens")}


if __name__ == "__main__":
    key = env_key("NVIDIA_API_KEY", "NVDIA_API_KEY")
    img = screenshot()
    for m in MODELS:
        print(json.dumps({"model": m, "runs": [ask(m, key, img) for _ in range(RUNS)]}), flush=True)
