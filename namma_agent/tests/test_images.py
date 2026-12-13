"""Attached pictures reach the model as images (core/images.py + every provider)."""
from __future__ import annotations

import base64
import io

import pytest

from namma_agent.core import images
from namma_agent.core.providers.anthropic_provider import AnthropicProvider
from namma_agent.core.providers.base import LLMResponse
from namma_agent.core.providers.bedrock_provider import BedrockProvider
from namma_agent.core.providers.openai_compat import OpenAICompatProvider


def _png(path, size=(40, 20), color=(200, 30, 30)):
    from PIL import Image
    Image.new("RGB", size, color).save(path, "PNG")
    return path


@pytest.fixture
def uploads(tmp_path):
    d = tmp_path / "uploads"
    d.mkdir()
    return d


def test_only_images_inside_uploads_are_found(tmp_path, uploads):
    inside = _png(uploads / "screenshot.png")
    outside = _png(tmp_path / "secret.png")
    text = (f"what is this?\n\n[Attached document(s) — use read_document to read each]:\n"
            f"- {inside}\nalso {outside} and {uploads / 'missing.png'}")
    assert images.find_attached(text, [uploads]) == [inside.resolve()]


def test_attach_sets_images_and_note_on_the_current_turn(uploads):
    old = _png(uploads / "old.png")
    new = _png(uploads / "new.jpg".replace(".jpg", ".png"))
    msgs = [{"role": "system", "content": "s"},
            {"role": "user", "content": f"earlier {old}"},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": f"now {new}"}]
    assert images.attach(msgs, [uploads]) == 2
    assert msgs[3]["images"][0]["media_type"] == "image/png"
    assert images.ATTACHED_NOTE in msgs[3]["content"]
    assert msgs[1]["images"] and images.ATTACHED_NOTE not in msgs[1]["content"]
    base64.b64decode(msgs[3]["images"][0]["data"])          # valid base64


def test_attach_caps_the_number_of_images(uploads):
    paths = [_png(uploads / f"p{i}.png") for i in range(6)]
    msgs = [{"role": "user", "content": " ".join(str(p) for p in paths)}]
    assert images.attach(msgs, [uploads]) == images.MAX_IMAGES


def test_large_images_are_scaled_down(uploads):
    from PIL import Image
    p = _png(uploads / "big.png", size=(3000, 1500))
    img = images.load(p)
    with Image.open(io.BytesIO(base64.b64decode(img["data"]))) as out:
        assert max(out.size) == images.MAX_EDGE


def test_strip_images_tells_the_model(uploads):
    msgs = [{"role": "user", "content": "x\n\n" + images.ATTACHED_NOTE,
             "images": [{"media_type": "image/png", "data": "AA==", "path": "p"}]}]
    images.strip_images(msgs)
    assert "images" not in msgs[0]
    assert images.NO_VISION_NOTE in msgs[0]["content"]
    assert images.ATTACHED_NOTE not in msgs[0]["content"]


IMG = {"media_type": "image/png", "data": base64.b64encode(b"\x89PNG").decode(), "path": "p"}


def test_anthropic_wire_has_an_image_block():
    wire = AnthropicProvider._to_wire_messages([{"role": "user", "content": "what?", "images": [IMG]}])
    blocks = wire[0]["content"]
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["media_type"] == "image/png"
    assert blocks[-1]["type"] == "text" and blocks[-1]["text"] == "what?"


def test_openai_wire_has_a_data_url():
    wire = OpenAICompatProvider._to_wire_messages([{"role": "user", "content": "what?", "images": [IMG]}])
    parts = wire[0]["content"]
    assert parts[0] == {"type": "text", "text": "what?"}
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_bedrock_wire_has_image_bytes():
    wire = BedrockProvider._to_wire_messages([{"role": "user", "content": "what?", "images": [IMG]}])
    blocks = wire[0]["content"]
    assert blocks[0]["image"]["format"] == "png" and blocks[0]["image"]["source"]["bytes"] == b"\x89PNG"
    assert blocks[1] == {"text": "what?"}


def test_plain_messages_are_unchanged():
    assert OpenAICompatProvider._to_wire_messages([{"role": "user", "content": "hi"}]) == [
        {"role": "user", "content": "hi"}]


def test_read_file_describes_an_image(uploads):
    from namma_agent.tools.file_ops import _read_file
    p = _png(uploads / "shot.png")
    res = _read_file({"path": str(p)})
    assert res.ok and "is an image (PNG, 40x20)" in res.content


def test_a_model_that_refuses_images_is_asked_again_without_them():
    from namma_agent.core.agent import _generate_bounded

    class Picky:
        name = "picky"
        def __init__(self):
            self.calls = []
        def generate(self, messages, **kw):
            self.calls.append([dict(m) for m in messages])
            if any(m.get("images") for m in messages):
                raise RuntimeError("400: this model does not support image input")
            return LLMResponse(content="ok")

    p = Picky()
    msgs = [{"role": "user", "content": "look", "images": [IMG]}]
    resp = _generate_bounded(p, 10, messages=msgs)
    assert resp.content == "ok" and len(p.calls) == 2
    assert "images" not in msgs[0] and images.NO_VISION_NOTE in msgs[0]["content"]


def test_other_errors_are_not_retried():
    from namma_agent.core.agent import _generate_bounded

    class Down:
        calls = 0
        def generate(self, messages, **kw):
            Down.calls += 1
            raise RuntimeError("connection reset")

    with pytest.raises(RuntimeError):
        _generate_bounded(Down(), 10, messages=[{"role": "user", "content": "x", "images": [IMG]}])
    assert Down.calls == 1


def test_finds_names_with_spaces_and_brackets(tmp_path):
    """Browsers and the desktop name repeats "screenshot (3).png": the attachment
    list line must still be found (it wasn't, and the model fell back to OCR)."""
    from namma_agent.core import images
    up = tmp_path / "uploads"
    up.mkdir()
    a = up / "screenshot (3).png"
    b = up / "my photo.jpg"
    for p in (a, b):
        p.write_bytes(b"x")
    text = (f"What is the total?\n\n[Attached document(s) — use read_document to read each]:\n"
            f"- {a}\nAnd also look at \"{b}\" please")
    assert images.find_attached(text, [up]) == [a.resolve(), b.resolve()]


# ── Screenshots the agent takes itself (owner report 2026-12-13: "what do you see
# on my screen" ran take_screenshot, then OCR and shell, because the model only got
# "Screenshot saved to …") ─────────────────────────────────────────────────────

def test_tool_image_only_for_screenshot_tools(tmp_path):
    p = _png(tmp_path / "s.png")
    assert images.tool_image("take_screenshot", True, {"path": str(p)})["media_type"] == "image/png"
    assert images.tool_image("read_file", True, {"path": str(p)}) is None
    assert images.tool_image("take_screenshot", False, {"path": str(p)}) is None
    assert images.tool_image("take_screenshot", True, {"path": str(tmp_path / "gone.png")}) is None


def test_only_the_newest_tool_pictures_are_kept():
    msgs = [{"role": "tool", "content": f"shot {i}\n\n{images.TOOL_IMAGE_NOTE}", "images": [IMG]}
            for i in range(3)]
    images.keep_newest_tool_images(msgs, keep=2)
    assert [bool(m.get("images")) for m in msgs] == [False, True, True]
    assert images.TOOL_IMAGE_NOTE not in msgs[0]["content"]


def test_strip_images_rewrites_the_tool_note():
    msgs = [{"role": "tool", "content": "saved\n\n" + images.TOOL_IMAGE_NOTE, "images": [IMG]}]
    images.strip_images(msgs)
    assert "images" not in msgs[0] and images.TOOL_NO_VISION_NOTE in msgs[0]["content"]


def _tool_turn():
    from namma_agent.core.providers.base import ToolCall
    return [{"role": "user", "content": "what's on my screen?"},
            {"role": "assistant", "content": "", "tool_calls": [
                ToolCall(id="a", name="take_screenshot", args={}), ToolCall(id="b", name="clock", args={})]},
            {"role": "tool", "tool_call_id": "a", "name": "take_screenshot", "content": "saved", "images": [IMG]},
            {"role": "tool", "tool_call_id": "b", "name": "clock", "content": "10:00"}]


def test_openai_wire_puts_tool_pictures_after_all_tool_results():
    wire = OpenAICompatProvider._to_wire_messages(_tool_turn())
    assert [m["role"] for m in wire] == ["user", "assistant", "tool", "tool", "user"]
    assert wire[-1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_anthropic_and_bedrock_put_the_picture_in_the_tool_result():
    a = AnthropicProvider._to_wire_messages(_tool_turn())
    result = a[-1]["content"][0]
    assert result["type"] == "tool_result" and result["content"][1]["type"] == "image"
    b = BedrockProvider._to_wire_messages(_tool_turn())
    tr = b[-1]["content"][0]["toolResult"]
    assert tr["content"][1]["image"]["format"] == "png"


def test_agent_shows_its_own_screenshot_to_the_model(tmp_path):
    from namma_agent.core.agent import Agent
    from namma_agent.core.memory import Database
    from namma_agent.core.persona import load_persona
    from namma_agent.core.providers.base import Provider, ToolCall
    from namma_agent.core.tools import ToolRegistry, ToolResult

    shot = _png(tmp_path / "namma_agent_screenshot.png")

    class Seeing(Provider):
        name = "seeing"
        def __init__(self):
            super().__init__(model="m")
            self.seen = []
            self.replies = [LLMResponse(tool_calls=[ToolCall(id="t1", name="take_screenshot", args={})]),
                            LLMResponse(content="A red box.")]
        def is_available(self):
            return True
        def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
            self.seen.append([dict(m) for m in messages])
            return self.replies.pop(0)

    reg = ToolRegistry()
    reg.register("take_screenshot", "Capture the screen", {"type": "object", "properties": {}},
                 lambda a: ToolResult(ok=True, content=f"Screenshot saved to {shot}", data={"path": str(shot)}))
    prov = Seeing()
    db = Database(":memory:")
    res = Agent(prov, reg, db, load_persona()).process_turn("what do you see on my screen?")
    assert res.content == "A red box."
    tool_msg = [m for m in prov.seen[1] if m.get("role") == "tool"][-1]
    assert tool_msg["images"][0]["media_type"] == "image/png"
    assert images.TOOL_IMAGE_NOTE in tool_msg["content"]
    # Nothing heavy is saved: the turn's stored record has no picture data.
    assert "base64" not in str(db.recent_turns(res.session_id))
