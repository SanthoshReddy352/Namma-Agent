"""Images the user attached, sent to the model as real pictures.

The chat, the Quick Ask overlay, the phone apps and Telegram save attachments under
``<data dir>/uploads`` and name them in the user's message. A picture can't be read as
text, so the user message carries the image itself in the neutral ``images`` field:

    {"role": "user", "content": str,
     "images": [{"media_type": "image/png", "data": <base64>, "path": str}]}

Each provider turns that into its own image part. Only files inside the uploads folder
are attached: a message that names some other picture on the computer doesn't send it.
Images from earlier user turns in the history window are attached again (newest first,
capped), so a follow-up can still look at them.

A model that refuses images gets the request again without them, plus a note saying
so (:func:`strip_images`), instead of failing the turn.
"""
from __future__ import annotations

import base64
import io
import logging
import re
from pathlib import Path
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".webp": "image/webp", ".gif": "image/gif"}
MAX_IMAGES = 4                 # per request, current turn first
MAX_BYTES = 3_500_000          # sent size after any downscale (providers cap at ~5 MB)
MAX_EDGE = 1568                # long edge; larger pictures are scaled down
_PATH_RE = re.compile(r"(?:[A-Za-z]:)?[^\s\"'<>|*?\n]*?[^\s\"'<>|*?\n]+\.(?:png|jpe?g|webp|gif)\b",
                      re.IGNORECASE)
# A whole line or a quoted span that is one path: may hold spaces and brackets, as
# browser/OS names do ("screenshot (3).png"), which the inline pattern above splits.
_EXT = r"\.(?:png|jpe?g|webp|gif)"
_LINE_RE = re.compile(r"^[ \t]*(?:[-*][ \t]+)?[`\"']?(?P<p>[^\n`\"'<>|*?]+?" + _EXT + r")[`\"']?[ \t]*$",
                      re.IGNORECASE | re.MULTILINE)
_QUOTED_RE = re.compile(r"[`\"'](?P<p>[^\n`\"'<>|*?]+?" + _EXT + r")[`\"']", re.IGNORECASE)

ATTACHED_NOTE = ("[The image(s) above are attached to this message: look at them directly. "
                 "Don't open them with read_file or read_document.]")
NO_VISION_NOTE = ("[The user attached image(s), but the current model can't take images, so you "
                  "can't see them. Say so plainly and suggest picking a model that can see "
                  "images in Settings. Don't guess what they show and don't open them as files.]")


def is_image_path(path: str | Path) -> bool:
    return Path(str(path)).suffix.lower() in MEDIA_TYPES


def _inside(path: Path, roots: Iterable[Path]) -> bool:
    for root in roots:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def find_attached(text: str, roots: Iterable[Path]) -> list[Path]:
    """Image files named in ``text`` that exist inside one of ``roots``, in order."""
    roots = [Path(r).resolve() for r in roots]
    found: list[Path] = []
    text = text or ""
    candidates = [m.group("p") for m in _LINE_RE.finditer(text)]
    candidates += [m.group("p") for m in _QUOTED_RE.finditer(text)]
    candidates += [m.group(0) for m in _PATH_RE.finditer(text)]
    for cand in candidates:
        raw = cand.strip().lstrip("-").strip()
        try:
            p = Path(raw).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if p in found or not p.is_file() or not _inside(p, roots):
            continue
        found.append(p)
    return found


def load(path: Path) -> Optional[dict]:
    """``{"media_type", "data", "path"}`` for one image, scaled down when large;
    None when it can't be read."""
    media = MEDIA_TYPES.get(path.suffix.lower())
    if not media:
        return None
    try:
        raw = path.read_bytes()
    except OSError as exc:
        logger.warning("[images] can't read %s: %s", path, exc)
        return None
    raw, media = _fit(raw, media)
    if raw is None:
        return None
    return {"media_type": media, "data": base64.b64encode(raw).decode("ascii"), "path": str(path)}


def _fit(raw: bytes, media: str) -> tuple[Optional[bytes], str]:
    """Scale an image so its long edge is at most MAX_EDGE and it fits MAX_BYTES.
    Without Pillow, an image that is already small enough is sent as it is."""
    try:
        from PIL import Image
    except ImportError:
        return (raw, media) if len(raw) <= MAX_BYTES else (None, media)
    try:
        img = Image.open(io.BytesIO(raw))
        if getattr(img, "is_animated", False):
            img.seek(0)
        w, h = img.size
        if max(w, h) <= MAX_EDGE and len(raw) <= MAX_BYTES and media != "image/gif":
            return raw, media
        scale = min(1.0, MAX_EDGE / max(w, h))
        if scale < 1.0:
            img = img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
        out = io.BytesIO()
        if img.mode in ("RGBA", "LA", "P"):
            img.convert("RGBA").save(out, "PNG", optimize=True)
            media = "image/png"
        else:
            img.convert("RGB").save(out, "JPEG", quality=88)
            media = "image/jpeg"
        if out.tell() > MAX_BYTES:
            out = io.BytesIO()
            img.convert("RGB").save(out, "JPEG", quality=75)
            media = "image/jpeg"
        data = out.getvalue()
        return (data, media) if len(data) <= MAX_BYTES else (None, media)
    except Exception as exc:  # noqa: BLE001 — a broken picture is skipped, not fatal
        logger.warning("[images] can't decode image: %s", exc)
        return None, media


def attach(messages: list[dict], roots: Iterable[Path]) -> int:
    """Attach images named in user messages to those messages (newest turn first,
    at most MAX_IMAGES in all). The current turn's message also gets ATTACHED_NOTE.
    Returns how many were attached."""
    roots = list(roots)
    left = MAX_IMAGES
    total = 0
    users = [m for m in messages if m.get("role") == "user" and isinstance(m.get("content"), str)]
    for i, m in enumerate(reversed(users)):
        if left <= 0:
            break
        paths = find_attached(m["content"], roots)[:left]
        imgs = [x for x in (load(p) for p in paths) if x]
        if not imgs:
            continue
        m["images"] = imgs
        left -= len(imgs)
        total += len(imgs)
        if i == 0:
            m["content"] = m["content"] + "\n\n" + ATTACHED_NOTE
    return total


# Tools whose result is a picture the model should LOOK at (the path is in
# ``result.data["path"]``). Without this the model got only "Screenshot saved to
# …" and went to OCR and shell commands to guess what was on the screen.
IMAGE_TOOLS = {"take_screenshot", "android_screenshot",  # 21.7: the phone over ADB too
               "phone_screen_shot",                       # 21.5: hands mode's picture of the screen
               "desktop_screenshot", "desktop_point",     # desktop use: a window, and after acting
               "screen_look", "desktop_ui_act",           # 26.4: Doom's look (RAM, by reference)
               "doom_look", "doom_do"}                     # 26.7: the Doom loop's tools
TOOL_IMAGES_KEPT = 2           # newest tool pictures sent; older ones become text only
TOOL_IMAGE_NOTE = ("[The screenshot is attached: look at it directly to answer. "
                   "Don't run OCR or shell commands to read it.]")
TOOL_NO_VISION_NOTE = ("[The current model can't take images, so you can't see this "
                       "screenshot. Say so and suggest a model that can see images.]")


def tool_image(name: str, ok: bool, data) -> Optional[dict]:
    """The picture a screenshot tool just saved, ready to show the model; None
    for any other tool, a failed call, or an unreadable file."""
    if not ok or name not in IMAGE_TOOLS or not isinstance(data, dict):
        return None
    if data.get("look"):            # Doom's look: the picture is in RAM, never in a file
        from namma_agent.core import screen_feed
        pic = screen_feed.image_for(str(data["look"]))
        return {"media_type": pic["media_type"], "data": pic["data"], "path": ""} if pic else None
    path = str(data.get("path") or "")
    if not path or not is_image_path(path):
        return None
    p = Path(path).expanduser()
    return load(p) if p.is_file() else None


def keep_newest_tool_images(messages: list[dict], keep: int = TOOL_IMAGES_KEPT) -> None:
    """Send only the newest ``keep`` tool pictures; older ones stay as their text."""
    seen = 0
    for m in reversed(messages):
        if m.get("role") == "tool" and m.get("images"):
            seen += 1
            if seen > keep:
                m.pop("images", None)
                m["content"] = str(m.get("content") or "").replace(TOOL_IMAGE_NOTE, "").rstrip()


def has_images(messages: list[dict]) -> bool:
    return any(m.get("images") for m in messages)


def strip_images(messages: list[dict]) -> None:
    """Drop every image in place (for a model that refuses them) and tell the model."""
    last_user = None
    for m in messages:
        if m.pop("images", None) is not None and m.get("role") == "user":
            last_user = m
        elif m.get("role") == "tool" and TOOL_IMAGE_NOTE in str(m.get("content") or ""):
            m["content"] = str(m["content"]).replace(TOOL_IMAGE_NOTE, TOOL_NO_VISION_NOTE)
    if last_user is not None:
        content = str(last_user.get("content") or "").replace(ATTACHED_NOTE, "").rstrip()
        last_user["content"] = content + "\n\n" + NO_VISION_NOTE


_REFUSAL_RE = re.compile(r"image|vision|multimodal|modalit|image_url|inline_?data|"
                         r"content.{0,20}(type|part|block)|unsupported", re.IGNORECASE)


def looks_like_image_refusal(error: object) -> bool:
    return bool(_REFUSAL_RE.search(str(error or "")))


def describe_file(path: Path) -> str:
    """A short text stand-in for tools that read files as text."""
    size = ""
    try:
        from PIL import Image
        with Image.open(path) as img:
            size = f", {img.size[0]}x{img.size[1]}"
    except Exception:  # noqa: BLE001
        pass
    return (f"{path.name} is an image ({path.suffix.lstrip('.').upper()}{size}); it can't be "
            "read as text. An image the user attached is already in their message for you "
            "to look at. For text inside another image, use read_text_from_image.")
