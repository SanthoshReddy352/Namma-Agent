"""Phase 18.4c: Google through the Connector Hub — the Gmail/Calendar tools and the
email/calendar watchers use the signed-in Google connector, fall back to the `gws`
CLI when it isn't signed in, and respect the read/write toggles. Offline: a fake
Google API answers the hub's requests."""
from __future__ import annotations

import base64
import json
import urllib.parse
from datetime import datetime, timedelta, timezone

import pytest

from namma_agent.core.connectors import google
from namma_agent.core.connectors.broker import OAuthBroker, TokenSet
from namma_agent.core.connectors.hub import ConnectorHub, set_hub
from namma_agent.core.connectors.tokens import TokenStore, set_tokens
from namma_agent.core.secrets import SecretStore, set_store
from namma_agent.core.tools import ToolRegistry
from namma_agent.tools import gws as gws_tools

TOKEN = "ya29.fake-google-access"


def _b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


class FakeGoogle:
    def __init__(self):
        self.calls = []
        self.status = None
        self.soon = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()

    def __call__(self, method, url, form=None, headers=None, json_body=None, timeout=20.0):
        headers = headers or {}
        self.calls.append((method, url, json_body))
        if self.status:
            return self.status, {}, b'{"error":{"message":"quota"}}'
        if headers.get("Authorization") != f"Bearer {TOKEN}":
            return 401, {}, b'{"error":{"message":"bad token"}}'
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path == "/gmail/v1/users/me/messages" and method == "GET":
            return 200, {}, json.dumps({"messages": [{"id": "m1"}, {"id": "m2"}]}).encode()
        if u.path.startswith("/gmail/v1/users/me/messages/m"):
            mid = u.path.rsplit("/", 1)[1]
            payload = {"headers": [{"name": "From", "value": f"ravi{mid}@example.com"},
                                   {"name": "Subject", "value": f"Hello {mid}"},
                                   {"name": "Date", "value": "Sun, 13 Dec 2026 10:00:00 +0530"}]}
            if q.get("format") == "full":
                payload["mimeType"] = "multipart/alternative"
                payload["parts"] = [{"mimeType": "text/html", "body": {"data": _b64("<b>html</b>")}},
                                    {"mimeType": "text/plain", "body": {"data": _b64("plain body")}}]
            return 200, {}, json.dumps({"id": mid, "snippet": "snip", "payload": payload}).encode()
        if u.path == "/gmail/v1/users/me/messages/send":
            return 200, {}, json.dumps({"id": "sent-1"}).encode()
        if u.path == "/calendar/v3/calendars/primary/events" and method == "GET":
            self.last_query = q
            soon = self.soon
            return 200, {}, json.dumps({"items": [
                {"id": "e1", "summary": "Standup", "start": {"dateTime": soon}, "location": "Room 2"},
                {"id": "e2", "summary": "Gone", "status": "cancelled", "start": {"dateTime": soon}},
                {"id": "e3", "summary": "Holiday", "start": {"date": "2026-12-14"}},
            ]}).encode()
        if u.path == "/calendar/v3/calendars/primary/events" and method == "POST":
            return 200, {}, json.dumps({"id": "new-1", **(json_body or {})}).encode()
        return 404, {}, b'{"error":{"message":"not found"}}'


@pytest.fixture
def g(tmp_path):
    store = SecretStore(str(tmp_path))
    set_store(store)
    tokens = TokenStore(store, tmp_path / "connectors.index.json")
    set_tokens(tokens)
    fake = FakeGoogle()
    env = {"GOOGLE_OAUTH_CLIENT_ID": "x.apps.googleusercontent.com",
           "GOOGLE_OAUTH_CLIENT_SECRET": "GOCSPX-x"}
    hub = ConnectorHub(tokens=tokens, broker=OAuthBroker(http=fake), http=fake,
                       config=lambda: {}, env=lambda n: env.get(n, ""))
    set_hub(hub)
    yield {"hub": hub, "fake": fake, "tokens": tokens}
    set_hub(None)
    set_tokens(None)
    set_store(None)


def _connect(g, account="me@example.com"):
    g["tokens"].save("google", account, TokenSet(TOKEN, "1//refresh", 0, "openid"),
                     identity=account)


def _no_gws(monkeypatch):
    monkeypatch.setattr(gws_tools, "_gws_path", lambda: None)


def _tools():
    reg = ToolRegistry()
    gws_tools.register(reg)
    return reg


def test_gmail_list_uses_the_connector_and_keeps_the_watcher_shape(g, monkeypatch):
    _connect(g)
    _no_gws(monkeypatch)
    res = _tools().execute("gmail_list", {"query": "is:unread", "max": 5})
    assert res.ok, res.error
    assert [m["id"] for m in res.data] == ["m1", "m2"]
    assert res.data[0]["from"] == "ravim1@example.com" and res.data[0]["subject"] == "Hello m1"
    assert "me@example.com" in res.content
    assert TOKEN not in res.content and TOKEN not in json.dumps(res.data)


def test_gmail_read_prefers_the_plain_text_part(g, monkeypatch):
    _connect(g)
    _no_gws(monkeypatch)
    res = _tools().execute("gmail_read", {"id": "m2"})
    assert res.ok and "Subject: Hello m2" in res.content and "plain body" in res.content
    assert "<b>" not in res.content


def test_gmail_send_needs_the_write_toggle_and_says_so(g, monkeypatch):
    _connect(g)
    _no_gws(monkeypatch)
    monkeypatch.setattr(gws_tools, "_send_delay", lambda: 0)   # the immediate path
    reg = _tools()
    res = reg.execute("gmail_send", {"to": "a@example.com", "subject": "Hi", "body": "x"})
    assert not res.ok and "Write toggle is off" in res.error
    assert not any(c[1].endswith("/send") for c in g["fake"].calls)
    g["tokens"].set_toggles("google", write=True)
    res = reg.execute("gmail_send", {"to": "a@example.com", "subject": "Hi", "body": "hello"})
    assert res.ok and "a@example.com" in res.content
    raw = next(c[2]["raw"] for c in g["fake"].calls if c[1].endswith("/send"))
    mime = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
    assert "To: a@example.com" in mime and "Subject: Hi" in mime and "hello" in mime


def test_read_toggle_off_is_reported_not_bypassed_through_gws(g, monkeypatch):
    _connect(g)
    g["tokens"].set_toggles("google", read=False)
    monkeypatch.setattr(gws_tools, "_run", lambda *a: pytest.fail("gws must not run"))
    res = _tools().execute("gmail_list", {})
    assert not res.ok and "Read toggle is off" in res.error


def test_calendar_agenda_drops_cancelled_and_maps_all_day(g, monkeypatch):
    _connect(g)
    _no_gws(monkeypatch)
    res = _tools().execute("calendar_agenda", {"span": "week"})
    assert res.ok
    assert [e["summary"] for e in res.data] == ["Standup", "Holiday"]
    assert res.data[1]["start"] == "2026-12-14"
    q = g["fake"].last_query
    assert q["singleEvents"] == "true" and q["orderBy"] == "startTime" and q["timeMin"] < q["timeMax"]


def test_calendar_create_posts_the_event(g, monkeypatch):
    _connect(g)
    g["tokens"].set_toggles("google", write=True)
    _no_gws(monkeypatch)
    res = _tools().execute("calendar_create_event", {
        "summary": "Lunch", "start": "2026-12-14T13:00:00", "end": "2026-12-14T14:00:00",
        "timezone": "Asia/Kolkata"})
    assert res.ok and "Lunch" in res.content
    body = next(c[2] for c in g["fake"].calls if c[0] == "POST")
    assert body["start"] == {"dateTime": "2026-12-14T13:00:00", "timeZone": "Asia/Kolkata"}


def test_named_account_is_used(g, monkeypatch):
    _connect(g, "work@example.com")
    _connect(g, "home@example.com")
    _no_gws(monkeypatch)
    res = _tools().execute("gmail_list", {"account": "home@example.com"})
    assert res.ok and "home@example.com" in res.content


def test_provider_error_is_reported(g, monkeypatch):
    _connect(g)
    _no_gws(monkeypatch)
    g["fake"].status = 429
    res = _tools().execute("gmail_list", {})
    assert not res.ok and "429" in res.error and "quota" in res.error


# ── migration: an existing gws login keeps working ──────────────────────────────


def test_without_the_connector_gws_still_runs(g, monkeypatch):
    seen = []

    def fake_run(*args):
        seen.append(args)
        return True, {"messages": [{"id": "g1", "from": "x@example.com", "subject": "From gws"}]}, ""

    monkeypatch.setattr(gws_tools, "_run", fake_run)
    res = _tools().execute("gmail_list", {"query": "is:unread"})
    assert res.ok and res.data[0]["id"] == "g1" and seen[0][:2] == ("gmail", "+triage")
    assert not g["fake"].calls


def test_with_neither_the_message_points_to_settings(g, monkeypatch):
    _no_gws(monkeypatch)
    res = _tools().execute("calendar_agenda", {})
    assert not res.ok and "Settings → Connectors" in res.error


def test_no_hub_at_all_falls_back(monkeypatch):
    set_hub(None)
    monkeypatch.setattr(gws_tools, "_run", lambda *a: (True, {"events": []}, ""))
    res = _tools().execute("calendar_agenda", {})
    assert res.ok and "No events" in res.content


# ── the watchers follow the tools ────────────────────────────────────────────


def test_email_watcher_runs_on_the_connector(g, monkeypatch):
    from namma_agent.core.watchers import check_trigger
    _connect(g)
    _no_gws(monkeypatch)
    reg = _tools()
    w = {"trigger": {"type": "email", "query": "is:unread"}}
    fired, _, note = check_trigger(w, reg.execute, 0)
    assert not fired and note == "baseline recorded"
    assert w["state"]["seen_ids"] == ["m1", "m2"]
    w["state"]["seen_ids"] = ["m1"]
    fired, text, _ = check_trigger(w, reg.execute, 0)
    assert fired and "ravim2@example.com" in text and "Hello m2" in text


def test_calendar_watcher_runs_on_the_connector(g, monkeypatch):
    from namma_agent.core.watchers import check_trigger
    _connect(g)
    _no_gws(monkeypatch)
    reg = _tools()
    w = {"trigger": {"type": "calendar", "within_minutes": 30}}
    now = datetime.now(timezone.utc).timestamp()
    fired, text, _ = check_trigger(w, reg.execute, now)
    assert fired and "Standup" in text and "Room 2" in text
    fired, _, _ = check_trigger(w, reg.execute, now)
    assert not fired   # alerted once


def test_adapter_refuses_slashes_in_message_ids(g):
    _connect(g)
    with pytest.raises(Exception):
        google.gmail_read("../../drive/v3/files")


# ── Docs, Sheets and Contacts on their own hosts ────────────────────────────────


def test_docs_sheets_contacts_tools_go_to_their_own_hosts(g):
    from namma_agent.core.connectors.toolkit import ConnectorTools
    _connect(g)
    g["tokens"].set_toggles("google", write=True)
    reg = ToolRegistry()
    ct = ConnectorTools(g["hub"], reg)
    names = ct.refresh()
    for n in ("google_docs_get", "google_docs_create", "google_sheets_values",
              "google_sheets_append", "google_contacts_list", "google_contacts_search"):
        assert n in names
    reg.execute("google_docs_get", {"documentId": "doc1"})
    reg.execute("google_sheets_values", {"spreadsheetId": "s1", "range": "Sheet1!A1:B2"})
    reg.execute("google_sheets_append", {"spreadsheetId": "s1", "range": "Sheet1!A1",
                                         "values": [["a", 1]], "valueInputOption": "USER_ENTERED"})
    reg.execute("google_contacts_search", {"query": "ravi", "readMask": "names"})
    urls = [c[1] for c in g["fake"].calls]
    assert urls[0] == "https://docs.googleapis.com/v1/documents/doc1"
    assert urls[1].startswith("https://sheets.googleapis.com/v4/spreadsheets/s1/values/Sheet1%21A1:B2")
    assert urls[2].startswith("https://sheets.googleapis.com/v4/spreadsheets/s1/values/Sheet1%21A1:append?")
    assert "valueInputOption=USER_ENTERED" in urls[2]
    assert g["fake"].calls[2][2] == {"values": [["a", 1]]}
    assert urls[3].startswith("https://people.googleapis.com/v1/people:searchContacts?")
    assert reg.get("google_sheets_append").destructive and not reg.get("google_sheets_values").destructive


def test_extra_api_hosts_must_share_the_api_domain():
    from namma_agent.core.connectors.spec import AuthSpec, SpecError
    base = {"id": "acme", "title": "Acme", "kind": "bearer", "api_base": "https://api.acme.test",
            "operations": [{"name": "get_x", "path": "/x", "base": "files"}]}
    AuthSpec.from_dict({**base, "api_bases": {"files": "https://files.acme.test"}})
    with pytest.raises(SpecError, match="must be on acme.test"):
        AuthSpec.from_dict({**base, "api_bases": {"files": "https://files.evil.example"}})
    with pytest.raises(SpecError, match="https"):
        AuthSpec.from_dict({**base, "api_bases": {"files": "http://files.acme.test"}})
    with pytest.raises(SpecError, match="isn't in api_bases"):
        AuthSpec.from_dict({**base, "api_bases": {}})


def test_unknown_base_name_is_refused(g):
    from namma_agent.core.connectors.hub import ConnectorError
    spec = g["hub"].spec("google")
    with pytest.raises(ConnectorError, match="no API named"):
        g["hub"].url_for(spec, "/x", base_name="evil")
