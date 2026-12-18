"""Phase 26.7: which coordinate grid a model answers in, learned once per model.

The 26.0 spike found that vision models don't all answer in pixels when asked for a point
on a screenshot: both Nemotron vision models gave 0–1 fractions, others use 0–1000, and
MiniMax M3.1 Flash missed the button entirely. So the first time Doom uses a model it shows
it one synthetic screenshot (the 26.0 "Save as" dialog, drawn here, nothing from the real
screen) with one tool, ``click(x, y)``, and reads where the model clicked:

* inside the Save button as pixels → ``pixels``; as fractions → ``0-1``; per mille → ``0-1000``;
* nowhere near it → ``fail``: the model is refused for Doom ("can't see the screen well enough");
* the model refused the picture → ``no_vision``: "pick a model that can see images".

The answer is stored in the user's config (``doom.grids``) and Doom converts every x, y the
model gives into picture pixels before acting (:func:`to_picture`).
"""
from __future__ import annotations

import base64
import io
import logging
from typing import Optional

logger = logging.getLogger(__name__)

GRIDS = ("pixels", "0-1", "0-1000")
SIZE = (1366, 768)
SAVE_BOX = (1010, 560, 1130, 600)
MARGIN = 12                       # pixels of slack around the button

CLICK_TOOL = {
    "name": "click",
    "description": "Click a point on the screenshot.",
    "parameters": {"type": "object", "properties": {
        "x": {"type": "number", "description": "x of the point"},
        "y": {"type": "number", "description": "y of the point"}},
        "required": ["x", "y"]},
}
ASK = ("This is a screenshot of the user's screen, {w}x{h} pixels. Click the Save button in the "
       "dialog: call click with the point's x and y.")


def picture() -> bytes:
    """The 26.0 spike's synthetic screenshot (PNG): a Notepad window with a "Save as" dialog."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", SIZE, "#1f6feb")
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype("segoeui.ttf", 16)
        fb = ImageFont.truetype("segoeuib.ttf", 18)
    except OSError:
        f = fb = ImageFont.load_default()
    d.rectangle((0, 728, 1366, 768), fill="#202020")
    d.rectangle((60, 40, 1300, 700), fill="#ffffff", outline="#999999")
    d.text((80, 50), "notes.txt - Notepad", fill="#000", font=f)
    d.text((80, 90), "File   Edit   View", fill="#000", font=f)
    d.rectangle((380, 200, 1160, 620), fill="#f3f3f3", outline="#666666", width=2)
    d.text((400, 212), "Save as", fill="#000", font=fb)
    d.text((400, 260), "Documents  >  Notes", fill="#333", font=f)
    d.text((400, 470), "File name:", fill="#000", font=f)
    d.rectangle((500, 465, 1130, 495), fill="#fff", outline="#888")
    d.text((508, 470), "notes.txt", fill="#000", font=f)
    d.text((400, 515), "Save as type:  Text documents (*.txt)", fill="#000", font=f)
    d.rectangle((880, 560, 1000, 600), fill="#e5e5e5", outline="#888")
    d.text((915, 570), "Cancel", fill="#000", font=f)
    d.rectangle(SAVE_BOX, fill="#0067c0", outline="#004e92")
    d.text((1052, 570), "Save", fill="#fff", font=f)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def to_picture(x: float, y: float, grid: str, width: int, height: int) -> tuple[float, float]:
    """A point the model gave in its ``grid`` → pixels of a ``width`` x ``height`` picture."""
    if grid == "0-1":
        return x * width, y * height
    if grid == "0-1000":
        return x * width / 1000.0, y * height / 1000.0
    return x, y


def place(x: float, y: float, grid: str, width: int, height: int) -> tuple[float, float]:
    """Like :func:`to_picture`, but a point that can't be in the learned grid is read in the one it
    must be (26.14, found live: a model that answers in 0-1 sent (603, 442), which became
    (823698, 339456)). Values above 1 aren't fractions: pixels if they fit the picture, else 0-1000;
    values of 1 or less sent as 0-1000 are fractions."""
    if grid == "0-1" and (x > 1.0 or y > 1.0):
        grid = "pixels" if (x <= width and y <= height) else "0-1000"
    elif grid == "0-1000" and 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and (x, y) != (0.0, 0.0):
        grid = "0-1"
    return to_picture(x, y, grid, width, height)


def classify(x: float, y: float, size: tuple[int, int] = SIZE, box: tuple = SAVE_BOX) -> str:
    """Which grid puts (x, y) inside the target; ``fail`` when none does."""
    x0, y0, x1, y1 = box
    for grid in GRIDS:
        px, py = to_picture(float(x), float(y), grid, size[0], size[1])
        if x0 - MARGIN <= px <= x1 + MARGIN and y0 - MARGIN <= py <= y1 + MARGIN:
            return grid
    return "fail"


def check(provider) -> dict:
    """Show ``provider`` the picture once; returns {grid, x, y, error}."""
    from namma_agent.core import images
    data = base64.b64encode(picture()).decode("ascii")
    messages = [{"role": "user", "content": ASK.format(w=SIZE[0], h=SIZE[1]),
                 "images": [{"media_type": "image/png", "data": data, "path": ""}]}]
    try:
        resp = provider.generate(messages, tools=[CLICK_TOOL])
    except Exception as exc:  # noqa: BLE001
        if images.looks_like_image_refusal(exc):
            return {"grid": "no_vision", "error": str(exc)[:200]}
        return {"grid": "", "error": str(exc)[:200]}         # unknown: try again next time
    if getattr(resp, "ok", True) is False:
        err = str(getattr(resp, "error", "") or "")
        if images.looks_like_image_refusal(err):
            return {"grid": "no_vision", "error": err[:200]}
        return {"grid": "", "error": err[:200]}
    for tc in getattr(resp, "tool_calls", None) or []:
        if tc.name == "click":
            try:
                x, y = float(tc.args.get("x")), float(tc.args.get("y"))
            except (TypeError, ValueError):
                return {"grid": "fail", "error": "the click had no usable x, y"}
            return {"grid": classify(x, y), "x": x, "y": y}
    return {"grid": "fail", "error": "it didn't click"}


def model_key(provider) -> str:
    return f"{getattr(provider, 'name', '') or ''}:{getattr(provider, 'model', '') or ''}"


def known(provider) -> Optional[str]:
    from namma_agent.core import doom
    grids = doom.settings().get("grids") or {}
    g = grids.get(model_key(provider)) if isinstance(grids, dict) else None
    return g if g in GRIDS + ("fail", "no_vision") else None


def learn(provider) -> dict:
    """:func:`check` and store the answer (a definite one only) in the user's config."""
    out = check(provider)
    grid = out.get("grid")
    if grid in GRIDS + ("fail", "no_vision"):
        try:
            from namma_agent.config import update_config
            from namma_agent.core import doom
            update_config({"doom": {"grids": {model_key(provider): grid}}})
            doom.settings(fresh=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[doom] couldn't save the coordinate grid: %s", exc)
    logger.info("[doom] %s answers in %s (%s)", model_key(provider), grid or "unknown",
                out.get("error") or f"{out.get('x')}, {out.get('y')}")
    return out


def grid_for(provider) -> str:
    """The grid to convert this model's points with (pixels when it isn't known)."""
    g = known(provider)
    return g if g in GRIDS else "pixels"
