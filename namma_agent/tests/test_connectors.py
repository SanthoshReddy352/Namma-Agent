"""Phase 18: the Connector Hub — OAuth broker, device flow, sealed tokens, accounts,
read/write tools, custom connectors, discovery, MCP sign-in. All offline: a fake
provider stands in for every HTTP call."""
from __future__ import annotations

import base64
import json
import os
import urllib.parse

import pytest

from namma_agent.core.connectors import discovery
from namma_agent.core.connectors.broker import OAuthBroker, OAuthError, pkce_challenge
from namma_agent.core.connectors.hub import ConnectorError, ConnectorHub
from namma_agent.core.connectors.spec import AuthSpec, SpecError
from namma_agent.core.connectors.tokens import TokenStore, set_tokens
from namma_agent.core.connectors.toolkit import ConnectorTools, operations_from_openapi
from namma_agent.core.secrets import SecretStore, bridge_env, is_vault_entry, redact, set_store
from namma_agent.core.tools import ToolRegistry


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeProvider:
    """One fake OAuth provider + API at https://acme.test. It checks PKCE, client
    auth and the refresh token, and counts calls."""

    def __init__(self, clock, *, client_secret="cs-acme-secret", rotate=True):
        self.clock = clock
        self.secret = client_secret
        self.codes = {}           # code -> challenge
        self.calls = []
        self.access = "at-acme-0001-xyz"
        self.refresh_token = "rt-acme-0001-xyz"
        self.n = 1
        self.rotate = rotate
        self.revoked = []
        self.device_state = "pending"
        self.api_status = None    # force a status on the next API call
        self.routes = {}

    def issue_code(self, authorize_url):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(authorize_url).query))
        code = f"code-{len(self.codes)}"
        self.codes[code] = q.get("code_challenge", "")
        return code, q

    def _client(self, form, headers):
        auth = headers.get("Authorization", "")
        if auth.startswith("Basic "):
            cid, _, sec = base64.b64decode(auth[6:]).decode().partition(":")
            return urllib.parse.unquote(cid), urllib.parse.unquote(sec), "basic"
        if "client_secret" in form:
            return form.get("client_id"), form["client_secret"], "post"
        return form.get("client_id"), "", "none"

    def __call__(self, method, url, form=None, headers=None, json_body=None, timeout=20.0):
        headers = headers or {}
        self.calls.append((method, url, dict(form or {}), dict(headers), json_body))
        if url in self.routes:
            status, body = self.routes[url]
            return status, {}, json.dumps(body).encode()
        if url == "https://acme.test/oauth/token":
            form = form or {}
            cid, sec, how = self._client(form, headers)
            self.last_auth = how
            if self.secret and sec != self.secret and how != "none":
                return 401, {}, b'{"error":"invalid_client"}'
            gt = form.get("grant_type")
            if gt == "authorization_code":
                chal = self.codes.pop(form.get("code"), None)
                if chal is None:
                    return 400, {}, b'{"error":"invalid_grant"}'
                if chal and pkce_challenge(form.get("code_verifier", "")) != chal:
                    return 400, {}, b'{"error":"invalid_grant","error_description":"bad verifier"}'
                return 200, {}, self._tokens()
            if gt == "refresh_token":
                if form.get("refresh_token") != self.refresh_token:
                    return 400, {}, b'{"error":"invalid_grant"}'
                self.n += 1
                self.access = f"at-acme-000{self.n}-xyz"
                if self.rotate:
                    self.refresh_token = f"rt-acme-000{self.n}-xyz"
                    return 200, {}, self._tokens()
                return 200, {}, json.dumps({"access_token": self.access, "expires_in": 3600}).encode()
            if gt == "urn:ietf:params:oauth:grant-type:device_code":
                if self.device_state in ("authorization_pending", "slow_down", "expired_token",
                                         "access_denied"):
                    return 400, {}, json.dumps({"error": self.device_state}).encode()
                return 200, {}, self._tokens()
        if url == "https://acme.test/oauth/device":
            return 200, {}, json.dumps({"device_code": "dc-1", "user_code": "ABCD-EFGH",
                                        "verification_uri": "https://acme.test/device",
                                        "interval": 5, "expires_in": 600}).encode()
        if url == "https://acme.test/oauth/revoke":
            self.revoked.append((form or {}).get("token"))
            return 200, {}, b""
        if url.startswith("https://api.acme.test/v1/"):
            if self.api_status:
                s, self.api_status = self.api_status, None
                return s, {}, b'{"error":"nope"}'
            tok = headers.get("Authorization", "").replace("Bearer ", "")
            if tok != self.access:
                return 401, {}, b'{"error":"expired"}'
            if url.startswith("https://api.acme.test/v1/me"):
                return 200, {}, json.dumps({"email": f"user{self.n}@acme.test", "id": 7}).encode()
            return 200, {}, json.dumps({"url": url, "method": method, "body": json_body}).encode()
        return 404, {}, b'{"error":"not found"}'

    def _tokens(self):
        return json.dumps({"access_token": self.access, "refresh_token": self.refresh_token,
                           "expires_in": 3600, "scope": "read write", "token_type": "Bearer"}).encode()


ACME = {
    "id": "acme", "title": "Acme", "kind": "oauth",
    "authorize_url": "https://acme.test/oauth/authorize", "token_url": "https://acme.test/oauth/token",
    "revoke_url": "https://acme.test/oauth/revoke", "device_url": "https://acme.test/oauth/device",
    "scopes": ["read", "write"], "client_auth": "client_secret_post",
    "client_id_env": "ACME_CLIENT_ID", "client_secret_env": "ACME_CLIENT_SECRET",
    "api_base": "https://api.acme.test/v1", "test_path": "/me", "domain": "acme.test",
    "operations": [
        {"name": "list_things", "method": "GET", "path": "/things", "description": "List things",
         "params": {"q": {"type": "string"}}},
        {"name": "make_thing", "method": "POST", "path": "/things", "description": "Make a thing",
         "params": {"name": {"type": "string"}}, "required": ["name"]},
        {"name": "get_thing", "method": "GET", "path": "/things/{thing_id}", "description": "One thing"},
    ],
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    store = SecretStore(str(tmp_path))
    set_store(store)
    tokens = TokenStore(store, tmp_path / "connectors.index.json")
    set_tokens(tokens)
    clock = Clock()
    prov = FakeProvider(clock)
    events = []
    config = {"connectors": {"custom": [dict(ACME, custom=True)]}}
    saved = {}

    def persist(custom):
        config["connectors"]["custom"] = custom
        saved["custom"] = custom

    secrets_env = {"ACME_CLIENT_ID": "acme-client", "ACME_CLIENT_SECRET": "cs-acme-secret"}
    hub = ConnectorHub(tokens=tokens, broker=OAuthBroker(http=prov, clock=clock), http=prov,
                       config=lambda: config, persist=persist,
                       emit=lambda t, p: events.append((t, p)),
                       env=lambda n: secrets_env.get(n, ""), clock=clock)
    yield {"hub": hub, "prov": prov, "clock": clock, "events": events, "tokens": tokens,
           "config": config, "saved": saved, "store": store, "tmp": tmp_path, "secrets": secrets_env}
    set_tokens(None)
    set_store(None)


def _sign_in(e, label=""):
    hub, prov = e["hub"], e["prov"]
    start = hub.connect("acme", redirect_base="http://127.0.0.1:8000", label=label)
    code, q = prov.issue_code(start["authorize_url"])
    return hub.finish("acme", start["state"], code), q, start


# ── 18.1 the broker ────────────────────────────────────────────────────────────


def test_authorize_url_carries_pkce_state_scopes_and_quirks(env):
    spec = AuthSpec.from_dict({**ACME, "id": "acme2", "scope_sep": ",", "audience": "api://acme",
                               "resource": "https://api.acme.test/",
                               "extra_authorize": {"access_type": "offline", "prompt": "consent"}})
    b = OAuthBroker(clock=env["clock"])
    flow = b.start(spec, "cid", "http://127.0.0.1:8000/api/oauth/acme2/callback")
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(flow["authorize_url"]).query))
    assert q["response_type"] == "code" and q["client_id"] == "cid"
    assert q["scope"] == "read,write" and q["code_challenge_method"] == "S256"
    assert len(q["code_challenge"]) == 43 and q["state"] == flow["state"]
    assert q["access_type"] == "offline" and q["prompt"] == "consent"
    assert q["audience"] == "api://acme" and q["resource"] == "https://api.acme.test/"
    assert q["redirect_uri"].endswith("/api/oauth/acme2/callback")


def test_sign_in_seals_tokens_and_emits_connected(env):
    acct, q, _ = _sign_in(env)
    assert acct["id"] == "user1@acme.test" and acct["identity"] == "user1@acme.test"
    assert acct["test"]["ok"] is True
    assert ("connector_connected", {"connector": "acme", "title": "Acme",
                                    "account": "user1@acme.test", "identity": "user1@acme.test"}) in env["events"]
    index = (env["tmp"] / "connectors.index.json").read_text(encoding="utf-8")
    assert "at-acme" not in index and "rt-acme" not in index
    names = env["store"].names()
    assert any(n.startswith("NAMMA_CONN_") for n in names)
    assert all(is_vault_entry(n) for n in names if n.startswith("NAMMA_CONN_"))
    os.environ.pop("NAMMA_CONN_X", None)
    bridged = bridge_env()
    assert not any(n.startswith("NAMMA_CONN_") for n in bridged)
    assert "at-acme-0001-xyz" not in redact("token at-acme-0001-xyz here")
    assert "connector:acme/user1@acme.test" in redact("token at-acme-0001-xyz here")


def test_nonce_is_single_use_and_expires(env):
    hub, prov, clock = env["hub"], env["prov"], env["clock"]
    start = hub.connect("acme", redirect_base="http://127.0.0.1:8000")
    code, _ = prov.issue_code(start["authorize_url"])
    hub.finish("acme", start["state"], code)
    with pytest.raises(OAuthError, match="expired or was already used"):
        hub.finish("acme", start["state"], code)
    late = hub.connect("acme", redirect_base="http://127.0.0.1:8000")
    clock.t += 601
    with pytest.raises(OAuthError, match="expired"):
        hub.finish("acme", late["state"], "code-x")
    assert env["events"][-1][0] == "connector_failed"


def test_a_code_without_the_verifier_fails(env):
    """An attacker holding the code (e.g. read off the relay) can't redeem it."""
    hub, prov = env["hub"], env["prov"]
    start = hub.connect("acme", redirect_base="http://127.0.0.1:8000")
    code, _ = prov.issue_code(start["authorize_url"])
    status, _h, body = prov("POST", "https://acme.test/oauth/token",
                            {"grant_type": "authorization_code", "code": code,
                             "client_id": "acme-client", "client_secret": "cs-acme-secret",
                             "code_verifier": "x" * 64}, {})
    assert status == 400 and b"bad verifier" in body


@pytest.mark.parametrize("method", ["client_secret_basic", "client_secret_post", "none"])
def test_each_client_auth_method(env, method):
    prov, clock = env["prov"], env["clock"]
    if method == "none":
        prov.secret = ""
    spec = AuthSpec.from_dict({**ACME, "client_auth": method,
                               "client_secret_env": "" if method == "none" else "ACME_CLIENT_SECRET"})
    b = OAuthBroker(http=prov, clock=clock)
    flow = b.start(spec, "acme-client", "http://127.0.0.1/cb")
    code, _ = prov.issue_code(flow["authorize_url"])
    t = b.exchange(spec, b.take(flow["state"]), code, "" if method == "none" else "cs-acme-secret")
    assert t.access_token == "at-acme-0001-xyz" and t.expires_at == clock.t + 3600
    form, headers = prov.calls[-1][2], prov.calls[-1][3]
    if method == "client_secret_basic":
        assert headers["Authorization"].startswith("Basic ") and "client_secret" not in form
        assert "client_id" not in form
    elif method == "client_secret_post":
        assert form["client_secret"] == "cs-acme-secret" and form["client_id"] == "acme-client"
    else:
        assert form["client_id"] == "acme-client" and "client_secret" not in form
        assert "Authorization" not in headers


def test_token_response_shapes(env):
    clock = env["clock"]
    b = OAuthBroker(clock=clock)
    slack = AuthSpec.from_dict({**ACME, "token_path": "authed_user"})
    t = b._tokens_from(slack, {"ok": True, "access_token": "xoxb-bot", "authed_user": {
        "access_token": "xoxp-user-token", "scope": "chat:write"}})
    assert t.access_token == "xoxp-user-token" and t.scope == "chat:write"
    from namma_agent.core.connectors.broker import parse_body
    assert parse_body(b"access_token=gho_abc&scope=repo&token_type=bearer")["access_token"] == "gho_abc"

    def gh_error(*_a, **_k):
        return 200, {}, b'{"error":"bad_verification_code","error_description":"The code is wrong"}'
    gh = OAuthBroker(http=gh_error, clock=clock)
    spec = AuthSpec.from_dict(ACME)
    flow = gh.start(spec, "c", "http://127.0.0.1/cb")
    with pytest.raises(OAuthError, match="bad_verification_code"):
        gh.exchange(spec, gh.take(flow["state"]), "code", "s")


def test_refresh_on_expiry_and_on_401(env):
    hub, prov, clock = env["hub"], env["prov"], env["clock"]
    _sign_in(env)
    clock.t += 3600                                 # expired → refreshed before the call
    res = hub.request("acme", "GET", "/things")
    assert res["ok"] and prov.access == "at-acme-0002-xyz"
    assert env["tokens"].tokens("acme", res["account"]).refresh_token == "rt-acme-0002-xyz"
    prov.access = "at-acme-rotated-elsewhere"       # provider-side revocation of the access token
    prov.rotate = False
    res = hub.request("acme", "GET", "/things")      # 401 → refresh once → retry
    assert res["ok"] and prov.access == "at-acme-0003-xyz"
    assert env["tokens"].tokens("acme", res["account"]).refresh_token == "rt-acme-0002-xyz"


def test_disconnect_revokes_and_forgets(env):
    hub, prov = env["hub"], env["prov"]
    acct, _q, _s = _sign_in(env)
    out = hub.disconnect("acme")
    assert out["removed"] == [acct["id"]] and out["revoked_at_provider"]
    assert set(prov.revoked) == {"rt-acme-0001-xyz", "at-acme-0001-xyz"}
    assert env["tokens"].accounts("acme") == []
    assert not any(n.startswith("NAMMA_CONN_") for n in env["store"].names())


def test_device_flow_polls_slows_down_and_expires(env):
    hub, prov, clock = env["hub"], env["prov"], env["clock"]
    start = hub.connect("acme", redirect_base="http://127.0.0.1:8000", device=True)
    assert start["mode"] == "device" and start["user_code"] == "ABCD-EFGH"
    fid = start["flow_id"]
    prov.device_state = "authorization_pending"
    assert hub.device_poll("acme", fid)["status"] == "pending"
    assert hub.device_poll("acme", fid)["status"] == "pending"      # too soon: not even sent
    clock.t += 5
    prov.device_state = "slow_down"
    assert hub.device_poll("acme", fid)["status"] == "slow_down"
    clock.t += 5
    assert hub.device_poll("acme", fid)["retry_in"] == 5.0          # interval grew to 10
    clock.t += 5
    prov.device_state = "ok"
    done = hub.device_poll("acme", fid)
    assert done["status"] == "ok" and done["account"]["identity"] == "user1@acme.test"
    again = hub.connect("acme", redirect_base="http://127.0.0.1:8000", device=True)
    clock.t += 601
    assert hub.device_poll("acme", again["flow_id"])["status"] == "expired"


def test_relay_state_is_signed_and_tampering_is_refused(env):
    """18.4b: a VPS behind the redirect relay. The return address rides in a signed
    state; a changed address is refused."""
    hub, prov = env["hub"], env["prov"]
    start = hub.connect("acme", redirect_base="https://namma.example.org",
                        relay_url="https://relay.namma.app/oauth")
    assert start["redirect_uri"] == "https://relay.namma.app/oauth"
    nonce, ret = hub.broker.verify_state(start["state"])
    assert ret == "https://namma.example.org/api/oauth/acme/callback"
    n, r, mac = start["state"].split(".")
    evil = base64.urlsafe_b64encode(b"https://evil.example").decode().rstrip("=")
    with pytest.raises(OAuthError, match="altered"):
        hub.finish("acme", f"{n}.{evil}.{mac}", "code")
    code, _ = prov.issue_code(start["authorize_url"])
    assert hub.finish("acme", start["state"], code)["identity"] == "user1@acme.test"
    local = hub.connect("acme", redirect_base="http://127.0.0.1:8000",
                        relay_url="https://relay.namma.app/oauth")
    assert local["redirect_uri"].startswith("http://127.0.0.1:8000/api/oauth/acme/callback")


def test_needs_a_client_first(env):
    env["secrets"].clear()
    hub = env["hub"]
    assert hub.describe(hub.spec("acme"))["needs_client"] is True
    with pytest.raises(ConnectorError, match="redirect URI http://127.0.0.1:8000/api/oauth/acme/callback"):
        hub.connect("acme", redirect_base="http://127.0.0.1:8000")


# ── 18.8 accounts, 18.3 tools and toggles ──────────────────────────────────────


def test_two_accounts_default_and_routing(env):
    hub, prov = env["hub"], env["prov"]
    _sign_in(env, label="Work")
    prov.n = 5
    prov.access = "at-acme-0005-xyz"
    prov.refresh_token = "rt-acme-0005-xyz"
    _sign_in(env, label="Personal")
    accts = {a["id"]: a for a in env["tokens"].accounts("acme")}
    assert set(accts) == {"work", "personal"} and accts["work"]["default"]
    reg = ToolRegistry()
    tools = ConnectorTools(hub, reg)
    tools.register_generic()
    tools.refresh()
    prov.access = "at-acme-0005-xyz"
    out = reg.execute("acme_list_things", {"account": "Personal", "q": "x"})
    assert out.ok and "account: Personal ·" in out.content and "(default)" not in out.content
    assert prov.calls[-1][1] == "https://api.acme.test/v1/things?q=x"
    out = reg.execute("acme_list_things", {})           # default = Work, whose token is stale now
    assert "account: Work (default)" in (out.content or out.error)
    bad = reg.execute("acme_list_things", {"account": "Nope"})
    assert not bad.ok and "no acme account called 'Nope'" in bad.error
    assert hub.set_default("acme", "personal")
    assert env["tokens"].resolve("acme") == "personal"


def test_write_tools_need_the_write_toggle_and_are_destructive(env):
    hub = env["hub"]
    _sign_in(env)
    reg = ToolRegistry()
    tools = ConnectorTools(hub, reg)
    tools.register_generic()
    hub.on_change = tools.refresh
    tools.refresh()
    assert "acme_list_things" in reg and "acme_make_thing" not in reg     # write is off by default
    assert reg.get("connector_call").destructive and not reg.get("connector_get").destructive
    refused = reg.execute("connector_call", {"connector": "acme", "method": "POST", "path": "/things"})
    assert not refused.ok and "writes are turned off" in refused.error
    hub.set_toggles("acme", write=True)
    assert reg.get("acme_make_thing").destructive and not reg.get("acme_list_things").destructive
    out = reg.execute("acme_make_thing", {"name": "box"})
    assert out.ok and '"body":{"name":"box"}' in out.content       # compact JSON (2026-12-13)
    hub.set_toggles("acme", read=False)
    assert "acme_list_things" not in reg and "acme_get_thing" not in reg
    assert not reg.execute("connector_get", {"connector": "acme", "path": "/things"}).ok
    assert reg.get("connector_get").category == "connectors"


@pytest.mark.parametrize("path", ["/../admin", "//evil.example/x", "https://evil.example/",
                                  "/a/..%2f/../b", "/x@evil.example", "/@evil.example/x","/\\evil"])
def test_requests_stay_under_the_api_base(env, path):
    _sign_in(env)
    with pytest.raises(ConnectorError, match="isn't under"):
        env["hub"].request("acme", "GET", path)


def test_path_params_are_one_segment(env):
    _sign_in(env)
    reg = ToolRegistry()
    tools = ConnectorTools(env["hub"], reg)
    tools.refresh()
    assert reg.execute("acme_get_thing", {"thing_id": "42"}).ok
    assert env["prov"].calls[-1][1] == "https://api.acme.test/v1/things/42"
    assert not reg.execute("acme_get_thing", {"thing_id": "../../users"}).ok


def test_no_token_in_any_tool_result_or_overview(env):
    _sign_in(env)
    hub = env["hub"]
    reg = ToolRegistry()
    ConnectorTools(hub, reg).refresh()
    blob = json.dumps([hub.catalog("http://127.0.0.1:8000"), hub.status(),
                       reg.execute("acme_list_things", {}).content])
    for secret in ("at-acme", "rt-acme", "cs-acme-secret"):
        assert secret not in blob


# ── 18.13 custom connectors ─────────────────────────────────────────────────────


def test_custom_definition_never_holds_secrets(env):
    hub = env["hub"]
    bad = hub.save_custom({**ACME, "id": "acme3", "client_secret": "oops"})
    assert not bad["ok"] and "never hold secrets" in bad["error"]
    ok = hub.save_custom({**ACME, "id": "acme3"})
    assert ok["ok"]
    saved = json.dumps(env["saved"]["custom"])
    assert "cs-acme-secret" not in saved and "ACME_CLIENT_SECRET" in saved


@pytest.mark.parametrize("field,url,msg", [
    ("token_url", "https://acme-login.evil.example/token", "not acme.test"),
    ("authorize_url", "http://acme.test/oauth/authorize", "https"),
    ("api_base", "https://api.evil.example/v1", "not acme.test"),
])
def test_off_domain_or_http_endpoints_are_refused(env, field, url, msg):
    out = env["hub"].save_custom({**ACME, "id": "acme4", field: url}, service="acme.test")
    assert not out["ok"] and msg in out["error"].lower() or msg in out["error"]


def test_endpoints_from_docs_need_the_users_confirmation(env):
    hub = env["hub"]
    first = hub.save_custom({**ACME, "id": "acme5"}, from_docs=True)
    assert not first["ok"] and first["needs_confirmation"]
    assert first["show"]["token_url"] == "https://acme.test/oauth/token"
    assert hub.save_custom({**ACME, "id": "acme5"}, from_docs=True, confirmed=True)["ok"]


def test_a_preset_id_cant_be_shadowed(env):
    out = env["hub"].save_custom({**ACME, "id": "google"})
    assert not out["ok"] and "built-in" in out["error"]


def test_export_import_round_trip(env):
    hub = env["hub"]
    bundle = hub.export("acme")
    assert bundle["format"] == "namma-connector/1" and "custom" not in bundle["connector"]
    assert "secret" not in json.dumps(bundle).replace("client_secret_env", "").replace(
        "client_secret_post", "")
    bundle["connector"]["id"] = "acme-copy"
    first = hub.import_bundle(bundle)
    assert first["needs_confirmation"]
    assert hub.import_bundle(bundle, confirmed=True)["ok"]
    assert hub.spec("acme-copy").title == "Acme"
    assert hub.delete_custom("acme-copy")["ok"]
    with pytest.raises(ConnectorError):
        hub.spec("acme-copy")


def test_api_key_connectors_use_the_same_path(env):
    hub, prov = env["hub"], env["prov"]
    keyed = {**ACME, "id": "keyed", "kind": "api_key", "header": "X-Api-Key",
             "header_format": "{token}", "client_auth": "none", "client_secret_env": "",
             "authorize_url": "", "token_url": "", "device_url": "", "revoke_url": ""}
    assert hub.save_custom(keyed)["ok"]
    assert hub.connect("keyed", redirect_base="http://x")["mode"] == "secret"
    prov.routes["https://api.acme.test/v1/me"] = (200, {"email": "k@acme.test"})
    acct = hub.set_credential("keyed", "key-1234567890", "main")
    assert acct["identity"] == "k@acme.test"
    assert prov.calls[-1][3]["X-Api-Key"] == "key-1234567890"
    with pytest.raises(ConnectorError):
        hub.set_credential("acme", "x")


def test_bad_definitions_are_refused():
    with pytest.raises(SpecError):
        AuthSpec.from_dict({"id": "Bad Id", "title": "x"})
    with pytest.raises(SpecError, match="start with /"):
        AuthSpec.from_dict({**ACME, "operations": [{"name": "xx", "path": "https://evil/"}]})
    with pytest.raises(SpecError, match="client_secret_env"):
        AuthSpec.from_dict({**ACME, "client_secret_env": ""})


def test_discovery_from_well_known_and_off_domain_metadata(env):
    prov = env["prov"]
    meta = {"issuer": "https://auth.acme.test",
            "authorization_endpoint": "https://auth.acme.test/authorize",
            "token_endpoint": "https://auth.acme.test/token",
            "registration_endpoint": "https://auth.acme.test/register",
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "client_secret_basic"]}
    prov.routes["https://auth.acme.test/.well-known/oauth-authorization-server"] = (200, meta)
    out = discovery.discover("acme.test", prov)
    assert out["ok"] and out["token_url"] == "https://auth.acme.test/token"
    assert out["pkce"] and out["client_auth"] == "none"
    assert out["source"].endswith("/.well-known/oauth-authorization-server")
    poisoned = {**meta, "token_endpoint": "https://acme-auth.evil.example/token"}
    prov.routes["https://auth.acme.test/.well-known/oauth-authorization-server"] = (200, poisoned)
    bad = discovery.discover("acme.test", prov)
    assert not bad["ok"] and "evil.example" in bad["error"]


def test_dynamic_client_registration(env):
    prov, hub = env["prov"], env["hub"]
    prov.routes["https://acme.test/oauth/register"] = (201, {"client_id": "dyn-123"})
    env["secrets"].clear()
    prov.secret = ""
    assert hub.save_custom({**ACME, "id": "dyn", "client_auth": "none", "client_secret_env": "",
                            "client_id_env": "", "registration_url": "https://acme.test/oauth/register"})["ok"]
    start = hub.connect("dyn", redirect_base="http://127.0.0.1:8000")
    assert "client_id=dyn-123" in start["authorize_url"]
    body = next(c[4] for c in prov.calls if c[1] == "https://acme.test/oauth/register")
    assert body["redirect_uris"] == ["http://127.0.0.1:8000/api/oauth/dyn/callback"]
    assert body["token_endpoint_auth_method"] == "none"


def test_openapi_operations_reads_by_default_writes_when_picked():
    doc = {"paths": {
        "/athlete": {"get": {"operationId": "getLoggedInAthlete", "summary": "Me"}},
        "/activities/{id}": {"get": {"operationId": "getActivityById",
                                     "parameters": [{"name": "id", "in": "path", "required": True,
                                                     "schema": {"type": "integer"}}]},
                             "put": {"operationId": "updateActivityById",
                                     "requestBody": {"content": {"application/json": {"schema": {
                                         "$ref": "#/components/schemas/Upd"}}}}}}},
        "components": {"schemas": {"Upd": {"type": "object", "properties": {"name": {"type": "string"}},
                                           "required": ["name"]}}}}
    reads = operations_from_openapi(doc)
    assert [o["name"] for o in reads] == ["getloggedinathlete", "getactivitybyid"]
    picked = operations_from_openapi(doc, ["updateActivityById", "getLoggedInAthlete"])
    upd = next(o for o in picked if o["method"] == "PUT")
    assert upd["required"] == ["name"] and upd["params"]["name"]["type"] == "string"
    spec = AuthSpec.from_dict({**ACME, "id": "strava", "operations": picked})
    assert [o.name for o in spec.operations if o.writes] == ["updateactivitybyid"]


# ── 18.2 MCP sign-in ─────────────────────────────────────────────────────────────


def test_mcp_sign_in_spec_from_protected_resource_metadata(env):
    from namma_agent.mcp.oauth import connector_id, sign_in_spec
    prov = env["prov"]
    prov.routes["https://mcp.acme.test/.well-known/oauth-protected-resource/mcp"] = (
        200, {"resource": "https://mcp.acme.test/mcp", "authorization_servers": ["https://auth.acme.test"],
              "scopes_supported": ["mcp:tools"]})
    prov.routes["https://auth.acme.test/.well-known/oauth-authorization-server"] = (200, {
        "authorization_endpoint": "https://auth.acme.test/authorize",
        "token_endpoint": "https://auth.acme.test/token",
        "registration_endpoint": "https://auth.acme.test/register"})
    spec = sign_in_spec("Acme Tracker", "https://mcp.acme.test/mcp",
                        www_authenticate='Bearer realm="x"', http=prov)
    assert spec.id == connector_id("Acme Tracker") == "mcp-acme-tracker"
    assert spec.resource == "https://mcp.acme.test/mcp" and spec.scopes == ["mcp:tools"]
    assert spec.registration_url.endswith("/register") and spec.pkce and spec.client_auth == "none"
    prov.routes["https://auth.acme.test/.well-known/oauth-authorization-server"] = (200, {
        "authorization_endpoint": "http://auth.acme.test/authorize",
        "token_endpoint": "https://auth.acme.test/token"})
    with pytest.raises(OAuthError, match="HTTPS"):
        sign_in_spec("x", "https://mcp.acme.test/mcp", http=prov)


def test_mcp_http_client_reports_needs_sign_in_and_retries_after_refresh(monkeypatch):
    import io
    import urllib.error

    from namma_agent.mcp import http_client as hc

    calls = []

    class Resp(io.BytesIO):
        def __init__(self, body):
            super().__init__(body)
            self.headers = {"Content-Type": "application/json"}
            self.status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

    def fake_urlopen(req, timeout=0):
        auth = req.headers.get("Authorization", "")
        calls.append(auth)
        if auth != "Bearer good":
            raise urllib.error.HTTPError(req.full_url, 401, "no", {"WWW-Authenticate":
                                         'Bearer resource_metadata="https://x/.well-known/oauth-protected-resource"'}, None)
        msg = json.loads(req.data)
        if "id" not in msg:
            return Resp(b"")
        result = {"tools": [{"name": "t"}]} if msg["method"] == "tools/list" else {}
        return Resp(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}).encode())

    monkeypatch.setattr(hc.urllib.request, "urlopen", fake_urlopen)
    bare = hc.HttpMCPClient("s", "https://x/mcp")
    assert bare.connect() is False and bare.auth_required
    assert "resource_metadata" in bare.www_authenticate
    tokens = {"t": "stale"}

    def provider(force):
        if force:
            tokens["t"] = "good"
        return tokens["t"]
    client = hc.HttpMCPClient("s", "https://x/mcp", token_provider=provider)
    assert client.connect() is True and client.list_tools() == [{"name": "t"}]
    assert calls[-4:] == ["Bearer stale", "Bearer good", "Bearer good", "Bearer good"]


def test_oauth_mcp_presets_are_marked():
    from namma_agent.mcp.catalog import build_from_preset, catalog
    oauth = [p["id"] for p in catalog() if p.get("auth") == "oauth"]
    assert {"linear", "notion-remote", "atlassian"} <= set(oauth)
    entry = build_from_preset("linear")["servers"][0]
    assert entry["auth"] == "oauth" and entry["transport"] == "http" and "headers" not in entry


# ── API ─────────────────────────────────────────────────────────────────────────


def test_connectors_api_never_echoes_tokens(env, monkeypatch):
    from fastapi.testclient import TestClient

    from namma_agent.core.memory import Database
    from namma_agent.server.api import create_app
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_server import ScriptedProvider
    svc = NammaAgentService(config={"persona": "core", "conversation": {}},
                            provider=ScriptedProvider([]), registry=ToolRegistry(), db=Database(":memory:"))
    svc.hub = env["hub"]
    set_tokens(env["tokens"])
    client = TestClient(create_app(svc))
    cat = client.get("/api/connectors").json()
    acme = next(c for c in cat["connectors"] if c["id"] == "acme")
    assert acme["redirect_uri"] == "http://testserver/api/oauth/acme/callback"
    assert {"google", "microsoft", "notion", "slack", "github", "todoist", "spotify", "zoom",
            "dropbox"} <= {c["id"] for c in cat["connectors"]}
    start = client.post("/api/connectors/acme/connect", json={"label": "Work"}).json()
    assert start["mode"] == "redirect"
    refused = client.post("/api/connectors/acme/connect", json={},
                          headers={"origin": "https://evil.example"})
    assert refused.status_code == 403
    code, _ = env["prov"].issue_code(start["authorize_url"])
    r = client.get(f"/api/oauth/acme/callback?code={code}&state={start['state']}",
                   follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/settings/connectors?connected=acme"
    again = client.get(f"/api/oauth/acme/callback?code={code}&state={start['state']}",
                       follow_redirects=False)
    assert "oauth_error=" in again.headers["location"]
    assert client.patch("/api/connectors/acme", json={"write": True}).json()["connector"]["write"]
    assert client.post("/api/connectors/acme/test", json={}).json()["ok"]
    blob = json.dumps(client.get("/api/connectors").json())
    assert "at-acme" not in blob and "rt-acme" not in blob and "cs-acme" not in blob
    assert client.delete("/api/connectors/acme?account=work").json()["removed"] == ["work"]


# ── 18.12 Setup agent tools ────────────────────────────────────────────────────


def _setup_service(env):
    from namma_agent.core.memory import Database
    from namma_agent.core.setup_tools import register_connector_setup_tools
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_server import ScriptedProvider
    svc = NammaAgentService(config={"persona": "core", "conversation": {}},
                            provider=ScriptedProvider([]), registry=ToolRegistry(), db=Database(":memory:"))
    svc.hub = env["hub"]
    set_tokens(env["tokens"])
    reg = ToolRegistry()
    register_connector_setup_tools(reg, svc)
    return svc, reg


def test_setup_tools_are_listed_and_registered(env):
    from namma_agent.core.setup_tools import SETUP_TOOLS
    _svc, reg = _setup_service(env)
    names = {"connector_catalog", "connector_connect", "connector_status", "connector_accounts",
             "connector_test", "connector_disconnect", "connector_set_client", "connector_discover",
             "connector_save_custom"}
    assert names <= set(SETUP_TOOLS)
    assert all(reg.get(n) for n in names)


def test_connector_connect_puts_a_signin_card_without_secrets(env):
    _svc, reg = _setup_service(env)
    r = reg.get("connector_connect").handler({"connector": "acme", "account_label": "Work"})
    assert r.ok, r.error
    fence = r.content[r.content.index("```signin"):]
    card = json.loads(fence.split("\n", 1)[1].rsplit("```", 1)[0])
    assert card["connector"] == "acme" and card["mode"] == "redirect"
    assert card["authorize_url"].startswith("https://acme.test/oauth/authorize")
    assert card["read"] is True and card["write"] is False
    assert "cs-acme-secret" not in r.content and "client_secret" not in r.content


def test_agent_started_signin_returns_to_the_port_the_server_listens_on(env, monkeypatch):
    # The desktop shell runs the backend on a free port (NAMMA_PORT); the Setup agent's
    # connector_connect has no HTTP request, so a fixed :8000 sent Google's callback to
    # nothing (ERR_CONNECTION_REFUSED).
    from urllib.parse import parse_qs, urlparse
    monkeypatch.setenv("NAMMA_PORT", "47822")
    _svc, reg = _setup_service(env)
    r = reg.get("connector_connect").handler({"connector": "acme"})
    assert r.ok, r.error
    card = json.loads(r.content[r.content.index("```signin"):].split("\n", 1)[1].rsplit("```", 1)[0])
    q = parse_qs(urlparse(card["authorize_url"]).query)
    assert q["redirect_uri"] == ["http://127.0.0.1:47822/api/oauth/acme/callback"]


def test_public_url_and_request_base_still_win_over_the_bound_port(env, monkeypatch):
    monkeypatch.setenv("NAMMA_PORT", "47822")
    svc, _reg = _setup_service(env)
    assert svc._redirect_base("http://testserver/") == "http://testserver"
    svc.config["server"] = {"public_url": "https://agent.example/"}
    assert svc._redirect_base("http://testserver") == "https://agent.example"


def test_save_custom_from_docs_asks_for_confirmation(env):
    _svc, reg = _setup_service(env)
    tool = reg.get("connector_save_custom").handler
    first = tool({"definition": {**ACME, "id": "acme9"}, "from_docs": True})
    assert not first.ok and "confirm" in first.error and "acme.test/oauth/token" in first.error
    assert tool({"definition": {**ACME, "id": "acme9"}, "from_docs": True, "confirmed": True}).ok


def test_setup_context_and_status_list_connectors_without_tokens(env):
    from namma_agent.core.setup_tools import setup_context
    svc, reg = _setup_service(env)
    _sign_in(env, "Work")
    ctx = setup_context(svc)
    assert "Connectors:" in ctx and "acme" in ctx.lower()
    status = reg.get("connector_status").handler({})
    assert status.ok and "work" in status.content.lower()
    for blob in (ctx, status.content):
        assert "at-acme" not in blob and "rt-acme" not in blob


@pytest.mark.parametrize("cid", ["google", "microsoft", "notion", "slack", "github", "todoist",
                                 "spotify", "zoom", "dropbox"])
def test_every_preset_is_valid_and_its_operations_stay_on_its_api(env, cid):
    from namma_agent.core.connectors.presets import PRESETS
    spec = PRESETS[cid]
    spec.validate()
    assert spec.kind == "oauth" and spec.authorize_url.startswith("https://")
    assert spec.client_id_env and spec.operations and spec.test_path
    for op in spec.operations:
        path = op.path
        for p in op.path_params():
            path = path.replace("{" + p + "}", "x1")
        base = spec.api_bases[op.base] if op.base else spec.api_base
        url = env["hub"].url_for(spec, path, base_name=op.base)
        assert url.split("/")[2] == base.split("/")[2], (op.name, url)
        assert op.writes == (op.method != "GET" and not op.safe)


def test_google_offers_no_code_sign_in_and_asking_for_one_is_refused_clearly(env):
    # Google limits the device flow to profile/Drive/YouTube scopes, so its
    # connector must not offer "Sign in with a code".
    from namma_agent.core.connectors.presets import PRESETS
    env["secrets"]["GOOGLE_OAUTH_CLIENT_ID"] = "g.apps.googleusercontent.com"
    env["secrets"]["GOOGLE_OAUTH_CLIENT_SECRET"] = "GOCSPX-x"
    hub = env["hub"]
    assert not PRESETS["google"].device_url
    assert hub.describe(hub.spec("google"), "http://127.0.0.1:8000")["has_device_flow"] is False
    with pytest.raises(ConnectorError, match="doesn't offer sign-in with a code"):
        hub.connect("google", redirect_base="http://127.0.0.1:8000", device=True)
    assert hub.connect("google", redirect_base="http://127.0.0.1:8000")["mode"] == "redirect"


def _relay(search: str) -> dict:
    """Run the static relay page's logic (landing/public/oauth/relay.js) in Node."""
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if not node:
        pytest.skip("node isn't installed")
    js = (Path(__file__).resolve().parents[2] / "landing" / "public" / "oauth" / "relay.js").as_uri()
    code = (f"import({json.dumps(js)}).then(m => "
            f"process.stdout.write(JSON.stringify(m.relayTarget({json.dumps(search)}))))")
    out = subprocess.run([node, "--input-type=module", "-e", code], capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=120)   # a busy Windows CI runner once took over 30 s to start Node
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_relay_page_hands_the_code_to_this_agent_and_it_signs_in(env):
    """18.4b end to end: Google redirects to the static relay page; the page forwards
    code + state to the callback inside the signed state; the agent finishes."""
    hub, prov = env["hub"], env["prov"]
    start = hub.connect("acme", redirect_base="https://namma.example.org",
                        relay_url="https://namma-agent.app/oauth/relay.html")
    code, _ = prov.issue_code(start["authorize_url"])
    q = urllib.parse.urlencode({"code": code, "state": start["state"], "scope": "read"})
    r = _relay("?" + q)
    target = urllib.parse.urlparse(r["url"])
    assert f"{target.scheme}://{target.netloc}{target.path}" == \
        "https://namma.example.org/api/oauth/acme/callback"
    got = dict(urllib.parse.parse_qsl(target.query))
    assert got == {"code": code, "state": start["state"]}     # nothing else passed on
    assert hub.finish("acme", got["state"], got["code"])["identity"] == "user1@acme.test"


def test_relay_page_refuses_bad_states_and_targets(env):
    def state_for(url):
        return "n1." + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=") + ".mac"
    assert "incomplete" in _relay("?code=c&state=plainnonce")["error"]
    assert "altered" in _relay("?code=c&state=n.%%%.m")["error"]
    for bad in ("http://evil.example/api/oauth/acme/callback",        # plain http off loopback
                "https://evil.example/steal",                         # not a callback path
                "https://u:p@evil.example/api/oauth/acme/callback",   # userinfo
                "https://evil.example/api/oauth/acme/callback?x=1",   # smuggled query
                "javascript:alert(1)//api/oauth/a/callback"):
        assert "doesn't point to an assistant" in _relay("?code=c&state=" + state_for(bad))["error"], bad
    assert "didn't send" in _relay("?state=" + state_for("https://a.example/api/oauth/x/callback"))["error"]
    ok = _relay("?error=access_denied&state=" + state_for("http://127.0.0.1:8000/api/oauth/x/callback"))
    assert ok["url"].startswith("http://127.0.0.1:8000/api/oauth/x/callback?") and "error=access_denied" in ok["url"]
    # Phase 25.5: the phone app (on-device mode) takes the code at namma://oauth/<connector>.
    app = _relay("?code=c1&state=" + state_for("namma://oauth/slack"))
    assert app["url"] == "namma://oauth/slack?code=c1&state=" + urllib.parse.quote(state_for("namma://oauth/slack"), safe="")
    for bad in ("namma://pair/slack", "namma://oauth/slack/x", "namma://oauth/slack?x=1", "other://oauth/slack"):
        assert "doesn't point to an assistant" in _relay("?code=c&state=" + state_for(bad))["error"], bad


def test_tampered_relay_state_is_refused_by_the_agent(env):
    """The relay can't check the signature; the agent does."""
    hub, prov = env["hub"], env["prov"]
    start = hub.connect("acme", redirect_base="https://namma.example.org",
                        relay_url="https://namma-agent.app/oauth/relay.html")
    n, _r, mac = start["state"].split(".")
    evil = base64.urlsafe_b64encode(b"https://evil.example/api/oauth/acme/callback").decode().rstrip("=")
    code, _ = prov.issue_code(start["authorize_url"])
    with pytest.raises(OAuthError, match="altered"):
        hub.finish("acme", f"{n}.{evil}.{mac}", code)


def _full_setup(env, monkeypatch):
    from namma_agent.core import setup_tools
    svc, _ = _setup_service(env)
    monkeypatch.setattr(setup_tools.shutil, "which", lambda *_a: None)   # no gws CLI here
    reg = ToolRegistry()
    setup_tools.register_setup_tools(reg, svc)
    return svc, reg


def test_gws_auth_login_alias_opens_the_google_connector_card(env, monkeypatch):
    """18.12: the old tool name keeps working and now signs in through the hub."""
    env["secrets"]["GOOGLE_OAUTH_CLIENT_ID"] = "g.apps.googleusercontent.com"
    env["secrets"]["GOOGLE_OAUTH_CLIENT_SECRET"] = "GOCSPX-x"
    _svc, reg = _full_setup(env, monkeypatch)
    r = reg.get("gws_auth_login").handler({})
    assert r.ok and "```signin" in r.content and '"google"' in r.content
    assert "GOCSPX" not in r.content


def test_gws_auth_login_without_a_google_client_falls_back_to_gws(env, monkeypatch):
    _svc, reg = _full_setup(env, monkeypatch)
    r = reg.get("gws_auth_login").handler({})
    assert not r.ok and "gws isn't installed" in r.error


def test_integration_status_google_reports_the_connector(env, monkeypatch):
    from namma_agent.core.connectors.broker import TokenSet
    _svc, reg = _full_setup(env, monkeypatch)
    row = json.loads(reg.get("integration_status").handler({"id": "google"}).content)[0]
    assert row["id"] == "google" and "connector" in row
    env["tokens"].save("google", "me@example.com", TokenSet("ya29.x", "1//r"), identity="me@example.com")
    row = json.loads(reg.get("integration_status").handler({"id": "google"}).content)[0]
    assert row["ready"] is True and row["via"] == "connector" and "me@example.com" in row["detail"]
    assert "ya29" not in json.dumps(row)


def test_mcp_add_server_passes_oauth_auth_through():
    from namma_agent.core.setup_tools import server_from_args
    srv = server_from_args({"name": "strava", "url": "https://mcp.strava.com/mcp", "auth": "oauth"})
    assert srv["auth"] == "oauth" and srv["transport"] == "http"


# ── 18.12 sign-in from messaging channels ───────────────────────────────────────


def _on_channel():
    from namma_agent.core.interactive import set_channel_approver
    return set_channel_approver(lambda *_a: True)


def test_remote_channel_gets_a_device_code_and_a_background_watch(env):
    from namma_agent.core.interactive import reset_channel_approver
    svc, reg = _setup_service(env)
    watched = []
    svc.connector_device_watch = lambda *a: watched.append(a)
    tok = _on_channel()
    try:
        r = reg.get("connector_connect").handler({"connector": "acme"})
    finally:
        reset_channel_approver(tok)
    assert r.ok and "```" not in r.content
    assert "https://acme.test/device" in r.content and "ABCD-EFGH" in r.content
    assert watched and watched[0][0] == "acme"
    assert "cs-acme-secret" not in r.content


def test_remote_channel_without_device_flow_gets_the_single_use_link(env):
    from namma_agent.core.interactive import reset_channel_approver
    env["config"]["connectors"]["custom"] = [dict(ACME, custom=True, device_url="")]
    svc, reg = _setup_service(env)
    tok = _on_channel()
    try:
        r = reg.get("connector_connect").handler({"connector": "acme"})
    finally:
        reset_channel_approver(tok)
    assert r.ok and "https://acme.test/oauth/authorize?" in r.content
    assert "works once" in r.content and "```" not in r.content
    # the desktop's loopback redirect can't finish on a phone: said plainly
    assert "machine running the assistant" in r.content
    link = r.content.split("**: ", 1)[1].split()[0]
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(link).query))["state"]
    code, _ = env["prov"].issue_code(link)
    assert env["hub"].finish("acme", state, code)["identity"] == "user1@acme.test"
    with pytest.raises(OAuthError):                  # the link's state works once
        env["hub"].finish("acme", state, code)


def test_signin_card_in_a_reply_becomes_text_on_messengers():
    from namma_agent.comms.rich import split_rich
    card = {"connector": "notion", "title": "Notion", "mode": "redirect",
            "authorize_url": "https://api.notion.com/v1/oauth/authorize?state=abc"}
    out = split_rich("Press the button:\n```signin\n" + json.dumps(card) + "\n```")
    assert "```" not in out.text and "https://api.notion.com/v1/oauth/authorize?state=abc" in out.text
    dev = split_rich("```signin\n" + json.dumps({"connector": "m", "title": "Microsoft 365", "mode": "device",
                                                 "user_code": "XY-12", "verification_uri": "https://microsoft.com/devicelogin"}) + "\n```")
    assert "XY-12" in dev.text and "https://microsoft.com/devicelogin" in dev.text
    key = split_rich("```signin\n" + json.dumps({"connector": "k", "title": "Key svc", "mode": "secret"}) + "\n```")
    assert "Settings → Connectors" in key.text


def test_device_watch_polls_until_approved(env, monkeypatch):
    import time as _time
    svc, _reg = _setup_service(env)
    polls = []

    def poll(cid, fid):
        polls.append(fid)
        return {"ok": True, "status": "ok"} if len(polls) == 3 else {"ok": True, "status": "pending"}

    svc.connector_device_poll = poll
    monkeypatch.setattr(_time, "sleep", lambda s: None)
    svc.connector_device_watch("acme", "f1", 0.01, 60)
    for _ in range(200):
        if len(polls) >= 3:
            break
        _time.perf_counter()
    import threading
    for t in threading.enumerate():
        if t.name == "connector-device-acme":
            t.join(2)
    assert polls == ["f1", "f1", "f1"]


def _api(env, monkeypatch, token=""):
    from fastapi.testclient import TestClient

    from namma_agent.core.memory import Database
    from namma_agent.server.api import create_app
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_server import ScriptedProvider
    if token:
        monkeypatch.setenv("NAMMA_AUTH_TOKEN", token)
    else:
        monkeypatch.delenv("NAMMA_AUTH_TOKEN", raising=False)
    svc = NammaAgentService(config={"persona": "core", "conversation": {}},
                            provider=ScriptedProvider([]), registry=ToolRegistry(), db=Database(":memory:"))
    svc.hub = env["hub"]
    set_tokens(env["tokens"])
    hdr = {"Authorization": f"Bearer {token}"} if token else {}
    return TestClient(create_app(svc), headers=hdr), svc


def test_on_a_protected_server_the_callback_shows_a_page_not_the_app(env, monkeypatch):
    """The browser that finishes the sign-in has no access key: opening the app there
    would show the token screen, so it gets a plain result page instead."""
    client, _svc = _api(env, monkeypatch, token="master-secret")
    start = client.post("/api/connectors/acme/connect", json={"label": "Work"}).json()
    code, _ = env["prov"].issue_code(start["authorize_url"])
    bare = client.__class__(client.app)                     # no token, like the system browser
    r = bare.get(f"/api/oauth/acme/callback?code={code}&state={start['state']}", follow_redirects=False)
    assert r.status_code == 200 and "Signed in" in r.text and "close this tab" in r.text
    again = bare.get(f"/api/oauth/acme/callback?code={code}&state={start['state']}", follow_redirects=False)
    assert again.status_code == 400 and "Sign-in failed" in again.text and "expired or was already used" in again.text


def test_a_crash_while_saving_is_a_readable_failure_not_a_500(env, monkeypatch):
    client, svc = _api(env, monkeypatch)
    start = client.post("/api/connectors/acme/connect", json={"label": "Work"}).json()
    code, _ = env["prov"].issue_code(start["authorize_url"])

    def boom(*a, **k):
        raise RuntimeError("the secret store refused the token")
    monkeypatch.setattr(env["tokens"], "save", boom)
    r = client.get(f"/api/oauth/acme/callback?code={code}&state={start['state']}", follow_redirects=False)
    assert r.status_code == 303 and "oauth_error=" in r.headers["location"]
    assert "secret%20store%20refused" in r.headers["location"]


def test_cli_signs_in_on_a_running_agent(env, monkeypatch, capsys):
    """`namma connectors connect acme`: drives the running agent's API; the browser's
    return to the callback (here: the tunnel case) completes it."""
    import threading
    from urllib.parse import parse_qs, urlparse

    from namma_agent.tui import cli
    client, _svc = _api(env, monkeypatch, token="master-secret")

    def call(self, method, path, body=None):
        r = client.request(method, path, json=body) if body is not None else client.request(method, path)
        return r.json()
    monkeypatch.setattr(cli._AgentApi, "call", call)

    def browser():
        import time
        for _ in range(100):
            out = capsys.readouterr().out
            browser.seen += out
            m = [ln.strip() for ln in browser.seen.splitlines() if ln.strip().startswith("http")]
            if m:
                code, _ = env["prov"].issue_code(m[0])
                state = parse_qs(urlparse(m[0]).query)["state"][0]
                client.__class__(client.app).get(f"/api/oauth/acme/callback?code={code}&state={state}")
                return
            time.sleep(0.05)
    browser.seen = ""
    t = threading.Thread(target=browser, daemon=True)
    t.start()
    args = cli.build_parser().parse_args(["connectors", "connect", "acme", "--label", "Work"])
    assert cli.cmd_connectors(args) == 0
    t.join(5)
    assert [a["label"] for a in env["tokens"].accounts("acme")] == ["Work"]
