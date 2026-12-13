"""Phase 18.5: Microsoft 365 through the Connector Hub, against Graph-shaped
responses (OData ``value`` lists, ``@odata.nextLink``, 202 from sendMail, Graph's
error object, a public client refreshing without a secret). Offline: a fake Graph."""
from __future__ import annotations

import json
import time
import urllib.parse

import pytest

from namma_agent.core.connectors.broker import OAuthBroker, TokenSet
from namma_agent.core.connectors.hub import ConnectorHub, set_hub
from namma_agent.core.connectors.tokens import TokenStore, set_tokens
from namma_agent.core.connectors.toolkit import ConnectorTools
from namma_agent.core.secrets import SecretStore, set_store
from namma_agent.core.tools import ToolRegistry

TOKEN, FRESH = "EwB4A8l6-old", "EwB4A8l6-new"
MSG_ID = "AAMkAGI2TG93AAA="


class FakeGraph:
    def __init__(self):
        self.calls, self.token = [], TOKEN

    def __call__(self, method, url, form=None, headers=None, json_body=None, timeout=20.0):
        headers = headers or {}
        self.calls.append({"method": method, "url": url, "form": form, "body": json_body})
        u = urllib.parse.urlparse(url)
        if u.hostname == "login.microsoftonline.com":
            assert "client_secret" not in (form or {})            # public client
            self.token = FRESH
            return 200, {}, json.dumps({"access_token": FRESH, "refresh_token": "M.R3_new",
                                        "expires_in": 3600, "token_type": "Bearer"}).encode()
        if headers.get("Authorization") != f"Bearer {self.token}":
            return 401, {}, json.dumps({"error": {"code": "InvalidAuthenticationToken",
                                                  "message": "Access token has expired."}}).encode()
        q = dict(urllib.parse.parse_qsl(u.query))
        p = urllib.parse.unquote(u.path).removeprefix("/v1.0")
        if p == "/me":
            return 200, {}, json.dumps({"displayName": "Asha", "mail": "asha@contoso.com",
                                        "userPrincipalName": "asha@contoso.com"}).encode()
        if p == "/me/messages" and method == "GET":
            self.last_query = q
            return 200, {}, json.dumps({
                "@odata.context": "https://graph.microsoft.com/v1.0/$metadata#users('x')/messages",
                "value": [{"id": MSG_ID, "subject": "Quarterly numbers", "isRead": False,
                           "from": {"emailAddress": {"name": "Ravi", "address": "ravi@contoso.com"}},
                           "receivedDateTime": "2026-12-13T09:00:00Z", "bodyPreview": "See attached"}],
                "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/messages?$skip=10"}).encode()
        if p == f"/me/messages/{MSG_ID}":
            return 200, {}, json.dumps({"id": MSG_ID, "subject": "Quarterly numbers",
                                        "body": {"contentType": "html", "content": "<p>Hi</p>"}}).encode()
        if p == "/me/sendMail":
            return 202, {}, b""
        if p == "/me/events" and method == "GET":
            return 200, {}, json.dumps({"value": [{"id": "ev1", "subject": "Standup",
                                                   "start": {"dateTime": "2026-12-14T09:00:00.0000000", "timeZone": "UTC"},
                                                   "end": {"dateTime": "2026-12-14T09:15:00.0000000", "timeZone": "UTC"}}]}).encode()
        if p == "/me/events" and method == "POST":
            return 201, {}, json.dumps({"id": "ev-new", **(json_body or {})}).encode()
        if p == "/me/drive/root/children":
            return 200, {}, json.dumps({"value": [{"id": "01ABC", "name": "Budget.xlsx", "size": 18234,
                                                   "file": {"mimeType": "application/vnd.ms-excel"}},
                                                  {"id": "01DEF", "name": "Photos", "folder": {"childCount": 12}}]}).encode()
        if p == "/me/todo/lists":
            return 200, {}, json.dumps({"value": [{"id": "AQMkADAw", "displayName": "Tasks",
                                                   "wellknownListName": "defaultList"}]}).encode()
        if p == "/me/todo/lists/AQMkADAw/tasks" and method == "GET":
            return 200, {}, json.dumps({"value": [{"id": "t1", "title": "Pay rent", "status": "notStarted"}]}).encode()
        if p == "/me/todo/lists/AQMkADAw/tasks" and method == "POST":
            return 201, {}, json.dumps({"id": "t2", "title": (json_body or {}).get("title"),
                                        "status": "notStarted"}).encode()
        if p == "/me/mailFolders":
            return 429, {"Retry-After": "7"}, json.dumps({"error": {"code": "TooManyRequests",
                                                                    "message": "Please retry after 7 seconds."}}).encode()
        return 404, {}, json.dumps({"error": {"code": "ResourceNotFound", "message": "not found"}}).encode()


@pytest.fixture
def ms(tmp_path):
    store = SecretStore(str(tmp_path))
    set_store(store)
    tokens = TokenStore(store, tmp_path / "connectors.index.json")
    set_tokens(tokens)
    fake = FakeGraph()
    env = {"MICROSOFT_OAUTH_CLIENT_ID": "11111111-2222-3333-4444-555555555555"}
    hub = ConnectorHub(tokens=tokens, broker=OAuthBroker(http=fake), http=fake,
                       config=lambda: {}, env=lambda n: env.get(n, ""))
    set_hub(hub)
    tokens.save("microsoft", "asha@contoso.com", TokenSet(TOKEN, "M.R3_old", time.time() + 3600, "Mail.Read"),
                identity="asha@contoso.com")
    reg = ToolRegistry()
    kit = ConnectorTools(hub, reg)
    kit.refresh()
    yield {"hub": hub, "fake": fake, "tokens": tokens, "reg": reg, "kit": kit}
    set_hub(None)
    set_tokens(None)
    set_store(None)


def _graph_calls(fake):
    return [c for c in fake.calls if "graph.microsoft.com" in c["url"]]


def test_read_tools_are_registered_and_writes_wait_for_the_toggle(ms):
    names = set(ms["kit"].names())
    assert {"microsoft_mail_list", "microsoft_calendar_events", "microsoft_onedrive_files",
            "microsoft_todo_lists", "microsoft_todo_tasks"} <= names
    assert "microsoft_mail_send" not in names and "microsoft_todo_add" not in names
    ms["tokens"].set_toggles("microsoft", write=True)
    ms["kit"].refresh()
    assert ms["reg"].get("microsoft_mail_send").destructive
    assert not ms["reg"].get("microsoft_mail_list").destructive


def test_mail_list_sends_odata_params_and_reads_the_value_list(ms):
    res = ms["reg"].execute("microsoft_mail_list", {"$search": '"quarterly"', "$top": 5})
    assert res.ok, res.error
    assert ms["fake"].last_query == {"$search": '"quarterly"', "$top": "5"}
    assert "Quarterly numbers" in res.content and "ravi@contoso.com" in res.content
    assert TOKEN not in res.content and "asha@contoso.com" in res.content    # which account


def test_message_ids_with_padding_reach_graph_intact(ms):
    res = ms["reg"].execute("microsoft_mail_get", {"id": MSG_ID})
    assert res.ok, res.error
    assert _graph_calls(ms["fake"])[-1]["url"].endswith("/me/messages/AAMkAGI2TG93AAA%3D")
    assert not ms["reg"].execute("microsoft_mail_get", {"id": "../../users/boss/messages"}).ok


def test_send_mail_accepts_graphs_empty_202(ms):
    ms["tokens"].set_toggles("microsoft", write=True)
    ms["kit"].refresh()
    msg = {"subject": "Hi", "body": {"contentType": "Text", "content": "Lunch?"},
           "toRecipients": [{"emailAddress": {"address": "ravi@contoso.com"}}]}
    res = ms["reg"].execute("microsoft_mail_send", {"message": msg})
    assert res.ok, res.error
    call = _graph_calls(ms["fake"])[-1]
    assert call["method"] == "POST" and call["body"] == {"message": msg}


def test_calendar_onedrive_and_todo(ms):
    reg = ms["reg"]
    assert "Standup" in reg.execute("microsoft_calendar_events", {"$top": 3}).content
    files = reg.execute("microsoft_onedrive_files", {})
    assert files.ok and "Budget.xlsx" in files.content and "Photos" in files.content
    assert "defaultList" in reg.execute("microsoft_todo_lists", {}).content
    assert "Pay rent" in reg.execute("microsoft_todo_tasks", {"list_id": "AQMkADAw"}).content
    assert not reg.execute("microsoft_todo_tasks", {"list_id": "a/b"}).ok
    ms["tokens"].set_toggles("microsoft", write=True)
    ms["kit"].refresh()
    added = reg.execute("microsoft_todo_add", {"list_id": "AQMkADAw", "title": "Call bank"})
    assert added.ok and "Call bank" in added.content
    ev = reg.execute("microsoft_calendar_create_event", {
        "subject": "1:1", "start": {"dateTime": "2026-12-15T10:00:00", "timeZone": "India Standard Time"},
        "end": {"dateTime": "2026-12-15T10:30:00", "timeZone": "India Standard Time"}})
    assert ev.ok and "ev-new" in ev.content


def test_an_expired_token_is_refreshed_as_a_public_client(ms):
    ms["tokens"].save("microsoft", "asha@contoso.com", TokenSet(TOKEN, "M.R3_old", time.time() - 60, "Mail.Read"),
                      identity="asha@contoso.com")
    ms["fake"].token = "something-else"          # the old token no longer works
    res = ms["reg"].execute("microsoft_todo_lists", {})
    assert res.ok, res.error
    refresh = [c for c in ms["fake"].calls if "login.microsoftonline.com" in c["url"]]
    assert refresh and refresh[0]["form"]["grant_type"] == "refresh_token"
    assert refresh[0]["form"]["client_id"] == "11111111-2222-3333-4444-555555555555"
    assert FRESH not in res.content and "M.R3_new" not in res.content


def test_graph_errors_come_back_readable(ms):
    ms["kit"].register_generic()
    res = ms["reg"].execute("connector_get", {"connector": "microsoft", "path": "/me/mailFolders"})
    assert not res.ok and "429" in res.error and "TooManyRequests" in res.error
    missing = ms["reg"].execute("connector_get", {"connector": "microsoft", "path": "/me/nothing"})
    assert not missing.ok and "ResourceNotFound" in missing.error


def test_connector_test_reads_the_identity(ms):
    r = ms["hub"].test("microsoft")
    assert r["ok"] and r.get("identity") == "asha@contoso.com"
