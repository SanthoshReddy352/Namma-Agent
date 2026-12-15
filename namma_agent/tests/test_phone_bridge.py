"""Phase 21.0: the linked phone's tools through the /ws bridge."""

import threading

import pytest

from namma_agent.core.phone_bridge import PhoneBridge
from namma_agent.core.tools import ToolRegistry
from namma_agent.core.trust import reset_message_trust, set_message_trust

HELLO = [
    {"name": "set_timer", "description": "Start a timer.",
     "parameters": {"type": "object", "properties": {"seconds": {"type": "integer"}}}},
    {"name": "do_not_disturb", "description": "Turn DND on or off.", "destructive": True,
     "parameters": {"type": "object", "properties": {"on": {"type": "boolean"}}}},
    {"name": "Bad Name!", "description": "ignored"},
]


def _phone(bridge, answer):
    """A fake phone: answers every call on another thread, like the real socket."""
    sent = []

    def push(msg):
        sent.append(msg)
        threading.Thread(target=lambda: bridge.resolve(answer(msg)), daemon=True).start()
    return push, sent


def test_hello_registers_phone_tools_with_their_flags():
    reg = ToolRegistry()
    bridge = PhoneBridge(reg)
    names = bridge.attach(object(), lambda m: None, "Redmi", HELLO)
    assert names == ["phone_set_timer", "phone_do_not_disturb"]   # bad name dropped
    assert reg.get("phone_do_not_disturb").destructive
    assert not reg.get("phone_set_timer").destructive
    assert reg.get("phone_set_timer").category == "phone"
    assert "On the user's phone (Redmi)" in reg.get("phone_set_timer").description


def test_a_call_goes_to_the_phone_and_returns_its_answer():
    reg = ToolRegistry()
    bridge = PhoneBridge(reg)
    push, sent = _phone(bridge, lambda m: {"id": m["id"], "ok": True, "result": "Timer started for 60 seconds."})
    bridge.attach(object(), push, "Redmi", HELLO)
    res = reg.execute("phone_set_timer", {"seconds": 60})
    assert res.ok and res.content == "Timer started for 60 seconds."
    assert sent[0]["type"] == "phone_tool_call"
    assert sent[0]["name"] == "set_timer" and sent[0]["args"] == {"seconds": 60}


def test_a_phone_error_comes_back_as_a_failed_tool():
    reg = ToolRegistry()
    bridge = PhoneBridge(reg)
    push, _ = _phone(bridge, lambda m: {"id": m["id"], "ok": False, "error": "Allow Do Not Disturb access first."})
    bridge.attach(object(), push, "Redmi", HELLO)
    res = reg.execute("phone_set_timer", {})
    assert not res.ok and "Do Not Disturb access" in res.error


def test_no_answer_times_out_with_a_clear_reason():
    reg = ToolRegistry()
    bridge = PhoneBridge(reg, timeout_s=0.2)
    bridge.attach(object(), lambda m: None, "Redmi", HELLO)
    res = reg.execute("phone_set_timer", {})
    assert not res.ok and "didn't answer" in res.error


def test_disconnect_removes_the_tools_and_frees_a_waiting_call():
    reg = ToolRegistry()
    bridge = PhoneBridge(reg, timeout_s=5)
    conn = object()
    bridge.attach(conn, lambda m: None, "Redmi", HELLO)
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("r", reg.execute("phone_set_timer", {})))
    t.start()
    for _ in range(100):
        if bridge._pending:
            break
        threading.Event().wait(0.01)
    bridge.detach(object())               # another socket closing changes nothing
    assert "phone_set_timer" in reg
    bridge.detach(conn)
    t.join(2)
    assert not out["r"].ok and "disconnected" in out["r"].error
    assert "phone_set_timer" not in reg and not bridge.connected


def test_a_second_hello_replaces_the_first_phones_tools():
    reg = ToolRegistry()
    bridge = PhoneBridge(reg)
    bridge.attach(object(), lambda m: None, "Old phone", HELLO)
    bridge.attach(object(), lambda m: None, "New phone", HELLO[:1])
    assert bridge.tool_names == ["phone_set_timer"]
    assert "phone_do_not_disturb" not in reg
    assert "New phone" in reg.get("phone_set_timer").description


@pytest.mark.parametrize("level", ["trusted", "untrusted"])
def test_only_the_owner_reaches_the_phone(level):
    reg = ToolRegistry()
    bridge = PhoneBridge(reg)
    push, sent = _phone(bridge, lambda m: {"id": m["id"], "ok": True, "result": "x"})
    bridge.attach(object(), push, "Redmi", HELLO)
    token = set_message_trust(level)
    try:
        res = reg.execute("phone_set_timer", {})
    finally:
        reset_message_trust(token)
    assert not res.ok and "owner" in res.error
    assert sent == []


# -- over the real /ws --------------------------------------------------------

def test_only_a_linked_phone_can_offer_tools(tmp_path, monkeypatch):
    from namma_agent.core.devices import DeviceStore
    from namma_agent.tests.test_gateway import REMOTE, _client

    store = DeviceStore(tmp_path / "devices.sqlite3")
    client, svc = _client(store, monkeypatch)
    hello = {"type": "phone_hello", "label": "Redmi", "tools": HELLO[:1]}
    # The desktop's own local connection: ignored.
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "hello"
        ws.send_json(hello)
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
    assert "phone_set_timer" not in svc.registry
    # A linked phone (its device key): registered, and removed when it goes.
    res, _ = store.redeem(store.create_code()["code"], "P", "android")
    with client.websocket_connect(f"/ws?token={res['token']}", headers=REMOTE) as ws:
        assert ws.receive_json()["type"] == "hello"
        ws.send_json(hello)
        ready = ws.receive_json()
        assert ready == {"type": "phone_ready", "tools": ["phone_set_timer"]}
        assert "phone_set_timer" in svc.registry
    assert "phone_set_timer" not in svc.registry


def test_notifications_from_the_phone_are_a_taint_source():
    """Phase 21.2: what other people wrote (notifications) is untrusted on the server too."""
    from namma_agent.core.policy import PolicyEngine

    reg = ToolRegistry()
    bridge = PhoneBridge(reg)
    bridge.attach(object(), lambda m: None, "Redmi", HELLO + [
        {"name": "read_notifications", "description": "Read notifications.", "untrusted": True,
         "parameters": {"type": "object", "properties": {}}},
        {"name": "reply_to_notification", "description": "Reply in place.", "destructive": True,
         "parameters": {"type": "object", "properties": {"id": {"type": "string"}, "text": {"type": "string"}}}},
    ])
    policy = PolicyEngine()
    read, reply = reg.get("phone_read_notifications"), reg.get("phone_reply_to_notification")
    assert read.category == "phone_untrusted" and not read.destructive
    assert policy.is_untrusted_source(read.name, read.category)
    assert reply.category == "phone" and reply.destructive
    assert not policy.is_untrusted_source(reply.name, reply.category)


def test_a_phone_screenshot_reaches_the_model_as_an_image():
    """21.5: hands mode's screen_shot sends a JPEG; it's saved and shown to the model."""
    import base64
    import io
    from pathlib import Path

    from PIL import Image

    from namma_agent.core.images import tool_image
    buf = io.BytesIO()
    Image.new("RGB", (40, 80), (200, 30, 30)).save(buf, "JPEG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    reg = ToolRegistry()
    bridge = PhoneBridge(reg)
    push, _ = _phone(bridge, lambda m: {"id": m["id"], "ok": True, "result": "Screenshot of Calculator.", "image": b64})
    bridge.attach(object(), push, "Redmi", [
        {"name": "screen_shot", "description": "A picture of the screen", "parameters": {"type": "object", "properties": {}},
         "untrusted": True}])
    res = reg.execute("phone_screen_shot", {})
    assert res.ok and res.content.startswith("Screenshot of Calculator.")
    path = Path(res.data["path"])
    try:
        assert path.read_bytes()[:2] == b"\xff\xd8"
        assert tool_image("phone_screen_shot", True, res.data) is not None
    finally:
        path.unlink(missing_ok=True)


def test_a_bad_picture_is_dropped_with_a_note():
    reg = ToolRegistry()
    bridge = PhoneBridge(reg)
    push, _ = _phone(bridge, lambda m: {"id": m["id"], "ok": True, "result": "Shot.", "image": "bm90IGEganBlZw=="})
    bridge.attach(object(), push, "Redmi", HELLO)
    res = reg.execute("phone_set_timer", {})
    assert res.ok and "couldn't be read" in res.content and not isinstance(res.data, dict)
