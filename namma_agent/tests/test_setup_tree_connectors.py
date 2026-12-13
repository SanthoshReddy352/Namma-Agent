"""Phase 18.12: the setup planner's connector branch. "Connect Notion" → (an OAuth
client if missing) → the Sign in card → the card reports back → a real test call →
the result read back truthfully, including failed and abandoned sign-ins. Agent mode
gets the same reflex. Driven with a fake registry: nothing connects anywhere."""
from __future__ import annotations

import json

import pytest

from namma_agent.core import setup_tree
from namma_agent.core.tools import ToolResult

CARD = '```signin\n{"connector": "%s", "mode": "redirect"}\n```'


class FakeRegistry:
    def __init__(self, *, connected=(), needs_client=(), test_ok=True, registry_rows=None):
        self.connected = set(connected)
        self.needs_client = set(needs_client)
        self.test_ok = test_ok
        self.calls = []

    def get(self, name):
        return object() if name in {"setup_catalog", "setup_status", "connector_catalog",
                                    "connector_connect", "connector_test"} else None

    def execute(self, name, args):
        self.calls.append((name, dict(args)))
        if name == "setup_catalog":
            return ToolResult(ok=True, content="[]")
        if name == "setup_status":
            return ToolResult(ok=True, content=json.dumps({"mcp_servers": []}))
        if name == "connector_catalog":
            rows = [{"id": i, "title": t, "connected": i in self.connected,
                     "needs_client": i in self.needs_client, "docs_url": f"https://{i}.example/dev"}
                    for i, t in (("google", "Google"), ("notion", "Notion"), ("microsoft", "Microsoft 365"),
                                 ("todoist", "Todoist"))]
            return ToolResult(ok=True, content=json.dumps({"connectors": rows}))
        if name == "connector_connect":
            cid = args["connector"]
            if cid in self.needs_client:
                return ToolResult(ok=False, content="", error=(
                    f"{cid} needs an OAuth client first: create one at https://{cid}.example/dev with "
                    f"redirect URI http://127.0.0.1:8000/api/oauth/{cid}/callback"))
            return ToolResult(ok=True, content="Tell the user to press the button.\n" + CARD % cid)
        if name == "connector_test":
            if self.test_ok:
                return ToolResult(ok=True, content=json.dumps({"ok": True, "detail": "HTTP 200 as me@example.com"}))
            return ToolResult(ok=False, content=json.dumps({"ok": False, "detail": "HTTP 401"}),
                              error="test failed: HTTP 401")
        return ToolResult(ok=False, content="", error="unknown")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for d in (setup_tree._GOALS, setup_tree._CONN_GOALS, setup_tree._PENDING_SIGNIN):
        d.clear()
    monkeypatch.setattr(setup_tree, "REGISTRY_SEARCH", lambda q, n: [])
    yield
    for d in (setup_tree._GOALS, setup_tree._CONN_GOALS, setup_tree._PENDING_SIGNIN):
        d.clear()


def plan(text, reg, mode="setup", sid="s1"):
    return setup_tree.plan_turn(text=text, mode=mode, session_id=sid, registry=reg,
                                emit=lambda *_a: None)


def names(reg):
    return [c[0] for c in reg.calls if c[0] not in ("setup_catalog", "setup_status", "connector_catalog")]


def test_connect_opens_the_signin_card_itself_and_says_not_connected_yet():
    reg = FakeRegistry()
    out = plan("connect my Notion", reg)
    assert out.branch == "connector.signin"
    assert out.fence.startswith("```signin") and '"notion"' in out.fence
    assert names(reg) == ["connector_connect"] and out.tools == set()
    assert "ALREADY shown the Sign in card" in out.note and "NOT connected yet" in out.note
    assert "password or token" in out.note


def test_card_reports_success_then_a_real_test_call_is_read_back():
    reg = FakeRegistry(connected={"notion"})
    plan("connect my Notion", FakeRegistry())
    out = plan("[setup] signed in to Notion as me@example.com.", reg)
    assert out.branch == "connector.connected" and names(reg) == ["connector_test"]
    assert "Checked by the app" in out.fact and "HTTP 200" in out.fact
    assert setup_tree._PENDING_SIGNIN == {}


def test_card_reports_success_but_the_test_fails_so_not_connected():
    reg = FakeRegistry(connected={"notion"}, test_ok=False)
    out = plan("[setup] signed in to Notion as me@example.com.", reg)
    assert out.branch == "connector.test_failed" and "Don't call it connected" in out.fact
    assert "HTTP 401" in out.fact


def test_failed_signin_is_reported_truthfully_without_a_test():
    reg = FakeRegistry()
    out = plan("[setup] Notion sign-in failed: access_denied", reg)
    assert out.branch == "connector.failed" and "access_denied" in out.fact
    assert "Nothing was connected" in out.fact and names(reg) == []


def test_abandoned_signin_is_said_and_the_card_reopened():
    reg = FakeRegistry()
    plan("please connect todoist", reg)
    out = plan("done", reg)     # the user says done, but no account was linked
    assert out.branch == "connector.abandoned"
    assert "didn't finish" in out.fact and out.fence.startswith("```signin")
    assert names(reg) == ["connector_connect", "connector_connect"]


def test_follow_up_after_a_real_connection_runs_the_test():
    reg = FakeRegistry()
    plan("connect todoist", reg)
    reg.connected.add("todoist")
    out = plan("done", reg)
    assert out.branch == "connector.already" and "test call just succeeded" in out.fact


def test_already_connected_is_checked_not_assumed():
    reg = FakeRegistry(connected={"google"}, test_ok=False)
    out = plan("connect my gmail", reg)
    assert out.branch == "connector.unhealthy" and "failed just now" in out.fact


def test_missing_oauth_client_gives_the_exact_redirect_uri():
    reg = FakeRegistry(needs_client={"microsoft"})
    out = plan("link my Outlook", reg)
    assert out.branch == "connector.needs_client"
    assert "http://127.0.0.1:8000/api/oauth/microsoft/callback" in out.fact
    assert "connector_set_client" in out.note and "request_secret" in out.note
    assert not out.fence


def test_disconnect_is_left_to_the_model_with_approval():
    reg = FakeRegistry(connected={"notion"})
    out = plan("disconnect notion", reg)
    assert out.branch == "connector.remove" and out.tools == {"connector_disconnect", "connector_accounts"}
    assert names(reg) == []


def test_a_name_without_a_connect_verb_is_not_a_setup_request():
    reg = FakeRegistry()
    assert plan("summarise my latest Notion page", reg, mode="agent") is None
    assert names(reg) == []


def test_agent_mode_reflex_offers_the_card_and_keeps_all_tools():
    reg = FakeRegistry()
    out = plan("can you connect my google calendar?", reg, mode="agent")
    assert out.branch == "connector.signin" and out.tools is None
    assert out.fence.startswith("```signin") and '"google"' in out.fence
    assert out.note.startswith("For your information")


def test_agent_mode_reads_back_the_cards_report():
    reg = FakeRegistry(connected={"google"})
    out = plan("[setup] signed in to Google as me@example.com.", reg, mode="agent")
    assert out.branch == "connector.connected" and out.tools is None


def test_unknown_service_gets_the_resolve_procedure_with_registry_hints(monkeypatch):
    monkeypatch.setattr(setup_tree, "REGISTRY_SEARCH", lambda q, n: [
        {"name": "io.strava/mcp", "server": {"url": "https://mcp.strava.com/mcp"}},
        {"name": "someone/strava-local", "server": {"command": ["npx", "strava"]}}])
    reg = FakeRegistry()
    out = plan("connect my Strava account", reg)
    assert out.branch == "connector.other"
    assert "https://mcp.strava.com/mcp" in out.note and "strava-local" not in out.note
    assert "connector_discover" in out.note and 'auth "oauth"' in out.note
    assert "connector_test" in out.note and names(reg) == []
