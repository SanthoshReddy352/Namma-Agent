"""Phase 8 round 4 (owner report 2026-11-29).

- The composer showed "big-pickle" — the shipped `provider:` placeholder —
  as the default model, although the user never set it up. /api/config now
  reports the model a default turn actually runs on.
- A phone linked through one route (the desktop's relay at home) must still
  reach the same agent on another network: the pairing reply carries the
  agent's other addresses.
"""
from namma_agent.core.memory import Database
from namma_agent.core.providers.base import LLMResponse
from namma_agent.core.tools import ToolRegistry
from namma_agent.service import NammaAgentService
from namma_agent.tests.test_gateway import REMOTE, _client, store  # noqa: F401,F811 — fixture
from namma_agent.tests.test_server import ScriptedProvider


def _svc(cfg: dict) -> NammaAgentService:
    base = {"persona": "core", "conversation": {}}
    return NammaAgentService(config={**base, **cfg}, provider=ScriptedProvider([LLMResponse(content="hi")]),
                             registry=ToolRegistry(), db=Database(":memory:"))


def test_config_reports_the_active_model_not_the_shipped_placeholder(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    svc = _svc({"provider": {"type": "opencode", "model": "big-pickle"},
                "providers": [{"id": "anthropic", "label": "Anthropic", "type": "anthropic", "api_key_env": "ANTHROPIC_API_KEY"}],
                "models": [{"id": "m1", "label": "Claude Sonnet", "provider": "anthropic", "model": "claude-sonnet-5-5"},
                           {"id": "m2", "label": "Claude Opus", "provider": "anthropic", "model": "claude-opus-5-5"}],
                "active_model": "m2"})
    info = svc.info()
    assert info["model"] == "Claude Opus" and info["model_id"] == "m2" and info["model_name"] == "claude-opus-5-5"
    assert "big-pickle" not in (info["model"], info["model_name"])


def test_config_falls_back_to_the_first_model_when_no_active_choice():
    svc = _svc({"provider": {"type": "opencode", "model": "big-pickle"},
                "models": [{"id": "a", "label": "Groq Llama", "provider": "groq", "model": "llama-3.3-70b-versatile"}]})
    assert svc.info()["model_id"] == "a"
    assert svc.info()["model"] == "Groq Llama"


def test_nothing_configured_advertises_no_model(monkeypatch):
    # The shipped default only counts when the user set it (setup_service._user_set_provider).
    monkeypatch.setattr(NammaAgentService, "provider_ready", lambda self: False)
    svc = _svc({"provider": {"type": "opencode", "model": "big-pickle"}})
    assert svc.info()["model"] == "" and svc.info()["model_id"] == ""


def test_a_user_set_legacy_provider_still_shows(monkeypatch):
    monkeypatch.setattr(NammaAgentService, "provider_ready", lambda self: True)
    svc = _svc({"provider": {"type": "anthropic", "model": "claude-x"}})
    svc.provider.model = "claude-x"
    assert svc.info()["model"] == "claude-x"


def test_pairing_reply_carries_the_agents_other_addresses(store, monkeypatch):  # noqa: F811
    client, _ = _client(store, monkeypatch, {"server": {"public_url": "https://namma.example"}})
    made = client.post("/api/devices/pairing", json={"label": "Phone"}).json()
    r = client.post("/api/devices/pair", headers=REMOTE,
                    json={"code": made["display"], "name": "Pixel", "platform": "android"}).json()
    assert r["ok"] and r["urls"]["public"] == "https://namma.example"
    assert "lan" in r["urls"]


def test_session_started_says_what_kind_of_chat_it_is():
    # A turn started on the phone in a Learning-Room chat must not land in the
    # desktop's Recent list as a plain chat: every client learns its kind.
    from fastapi.testclient import TestClient

    from namma_agent.server.api import create_app
    from namma_agent.tests.test_event_protocol import _Streaming, _svc, _until

    svc = _svc(_Streaming("ok"))
    topic = svc.db.create_learning_topic("Personal finance", "curious")
    plain = svc.db.create_session()
    client = TestClient(create_app(svc))
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_input", "text": "teach me", "session_id": topic["session_id"],
                      "client_ref": "phone-1", "turn_ref": "t1"})
        learning = [e for e in _until(ws, "turn_result") if e["type"] == "session_started"]
        ws.send_json({"type": "user_input", "text": "hi", "session_id": plain, "turn_ref": "t2"})
        chat = [e for e in _until(ws, "turn_result") if e["type"] == "session_started"]
    assert learning and learning[0]["kind"] == "learning"
    assert chat and chat[0]["kind"] == "chat" and chat[0]["project_id"] is None
    # …and the desktop's list (the server's) never shows the learning chat.
    ids = {s["id"] for s in client.get("/api/sessions").json()["sessions"]}
    assert topic["session_id"] not in ids


def test_a_running_turn_is_visible_to_a_client_that_opens_the_chat_mid_turn():
    # Owner report 2026-11-29: switch chats on the phone (or reload the desktop)
    # while a reply runs, come back — the thinking and steps were gone.
    from namma_agent.server.live_turns import LiveTurns

    lt = LiveTurns()
    sid = "s1"
    for e in [
        {"type": "session_started", "session_id": sid, "turn_ref": "t1"},
        {"type": "thinking", "session_id": sid, "text": "The user wants "},
        {"type": "thinking", "session_id": sid, "text": "esports news."},
        {"type": "tool_started", "session_id": sid, "tool": "web_search", "args": {"query": "BGMI"}, "call_id": "c1"},
        {"type": "approval_request", "session_id": sid, "id": "7", "tool": "run_shell", "args": {"command": "ls"}},
        {"type": "token", "session_id": sid, "text": "Here's "},
    ]:
        lt.feed(e)
    live = lt.get(sid)
    assert live["running"] and live["turn_ref"] == "t1" and live["text"] == "Here's "
    assert live["steps"][0] == {"kind": "thinking", "text": "The user wants esports news."}   # deltas folded
    assert live["steps"][1]["tool"] == "web_search" and live["steps"][1]["state"] == "running"
    assert live["approvals"] == [{"id": "7", "tool": "run_shell", "args": {"command": "ls"}}]
    lt.feed({"type": "approval_resolved", "id": "7"})
    lt.feed({"type": "tool_finished", "session_id": sid, "tool": "web_search", "call_id": "c1", "ok": True, "summary": "6 results"})
    live = lt.get(sid)
    assert live["approvals"] == [] and live["steps"][1]["state"] == "ok"
    lt.feed({"type": "turn_result", "session_id": sid, "content": "done"})
    assert lt.get(sid) is None                                    # finished turns live in history


def test_the_chat_endpoint_returns_the_live_turn():
    from fastapi.testclient import TestClient

    from namma_agent.server.api import create_app
    from namma_agent.tests.test_event_protocol import _Streaming, _svc

    svc = _svc(_Streaming("ok"))
    sid = svc.db.create_session()
    app = create_app(svc)
    client = TestClient(app)
    assert client.get(f"/api/sessions/{sid}").json()["live"] is None
    app.state.live_turns.feed({"type": "session_started", "session_id": sid, "turn_ref": "t9"})
    app.state.live_turns.feed({"type": "thinking", "session_id": sid, "text": "planning"})
    live = client.get(f"/api/sessions/{sid}").json()["live"]
    assert live["running"] and live["steps"] == [{"kind": "thinking", "text": "planning"}]


def test_live_turn_keeps_the_running_question():
    """Quick Ask's "Open in full chat" can load the chat before the agent saves the
    question; the live snapshot carries it so the window still shows it."""
    from namma_agent.server.live_turns import LiveTurns

    lt = LiveTurns()
    lt.set_prompt("s1", "ignored: no turn yet")
    lt.feed({"type": "session_started", "session_id": "s1", "turn_ref": "t1"})
    lt.set_prompt("s1", "History of Mysuru Palace?")
    assert lt.get("s1")["prompt"] == "History of Mysuru Palace?"
    lt.feed({"type": "turn_result", "session_id": "s1"})
    assert lt.get("s1") is None
