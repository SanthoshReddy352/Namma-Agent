"""Phase 17.5: the typed vault — handles, domain binding, the top-frame rule,
no CVC, masking, and the browser fill that resolves a handle after the gate."""
from __future__ import annotations

import json

import pytest

from namma_agent.core.secrets import SecretStore, redact, set_store
from namma_agent.core.vault import (
    Vault,
    VaultError,
    VaultRefusal,
    check_binding,
    parse_handle,
    secure_fill,
    set_vault,
    totp_code,
)

CARD = "4242 4242 4242 4242"
SEED = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"   # RFC 6238's "12345678901234567890"


@pytest.fixture
def vault(tmp_path):
    store = SecretStore(str(tmp_path))
    set_store(store)
    v = Vault(store, tmp_path / "vault.index.json")
    set_vault(v)
    yield v
    set_vault(None)
    set_store(None)


def test_a_login_is_stored_behind_a_handle(vault, tmp_path):
    e = vault.add("login", {"domain": "https://www.amazon.in/ap/signin", "username": "sam@example.com",
                            "password": "hunter2-correct-horse"})
    assert e["handle"] == "vault://amazon.in/login"
    assert e["username"] == "s•••@example.com"
    index = (tmp_path / "vault.index.json").read_text(encoding="utf-8")
    assert "hunter2" not in index and "sam@example.com" not in index
    assert vault.add("login", {"domain": "amazon.in", "password": "p2"})["handle"] == "vault://amazon.in/login-2"
    assert [h["handle"] for h in vault.handles()] == ["vault://amazon.in/login", "vault://amazon.in/login-2"]
    assert vault.handles()[0]["fields"] == ["username", "password"]


def test_resolve_on_the_right_site(vault):
    vault.add("login", {"domain": "amazon.in", "username": "sam", "password": "hunter2-correct-horse"})
    assert vault.resolve("vault://amazon.in/login#password", "https://www.amazon.in/ap/signin") == "hunter2-correct-horse"
    assert vault.resolve("vault://amazon.in/login#username", "https://amazon.in/") == "sam"
    fills = vault.list()[0]["fills"]
    assert fills[0]["ok"] and fills[0]["domain"] == "amazon.in"


@pytest.mark.parametrize("url,why", [
    ("https://amazon.in.evil.com/login", "evil.com"),
    ("https://amaz0n.in/login", "amaz0n.in"),
    ("http://www.amazon.in/login", "HTTPS"),
    ("file:///C:/phish.html", "HTTPS"),
])
def test_domain_mismatch_is_refused_and_recorded(vault, url, why):
    vault.add("login", {"domain": "amazon.in", "password": "hunter2-correct-horse"})
    with pytest.raises(VaultRefusal) as exc:
        vault.resolve("vault://amazon.in/login#password", url)
    assert why in str(exc.value)
    last = vault.list()[0]["fills"][0]
    assert last["ok"] is False and why in last["reason"]


def test_an_iframe_is_refused(vault):
    vault.add("login", {"domain": "amazon.in", "password": "hunter2-correct-horse"})
    with pytest.raises(VaultRefusal, match="embedded frame"):
        vault.resolve("vault://amazon.in/login#password", "https://www.amazon.in/", top_frame=False)


def test_check_binding_reasons():
    assert check_binding(["bank.co.uk"], "https://secure.bank.co.uk/x", True) == ""
    assert "other.co.uk" in check_binding(["bank.co.uk"], "https://other.co.uk/", True)


def test_no_cvc_is_ever_accepted(vault):
    for key in ("cvc", "CVV", "security_code", "csc"):
        with pytest.raises(VaultError, match="never stored"):
            vault.add("card", {"number": CARD, "expiry": "12/29", key: "123", "domains": "amazon.in"})
    with pytest.raises(VaultError, match="isn't valid"):
        vault.add("card", {"number": "4242 4242 4242 4241", "expiry": "12/29", "domains": "amazon.in"})
    with pytest.raises(VaultError, match="which sites"):
        vault.add("card", {"number": CARD, "expiry": "12/29"})
    e = vault.add("card", {"number": CARD, "expiry": "3/2029", "name": "Sam", "domains": "amazon.in, flipkart.com"})
    assert e["handle"] == "vault://card/4242" and e["expiry"] == "03/29" and e["last4"] == "4242"
    assert vault.resolve("vault://card/4242#number", "https://www.flipkart.com/checkout") == "4242424242424242"
    assert vault.resolve("vault://card/4242#exp_year", "https://www.amazon.in/pay") == "29"


def test_totp_codes(vault):
    assert totp_code(SEED, at=59, digits=8) == "94287082"          # RFC 6238 vector
    vault.add("totp", {"domain": "github.com", "seed": SEED.lower()})
    code = vault.resolve("vault://github.com/totp#code", "https://github.com/sessions/two-factor")
    assert code == totp_code(SEED) and len(code) == 6
    with pytest.raises(VaultError, match="base32"):
        vault.add("totp", {"domain": "github.com", "seed": "not base32!!"})


def test_cookies_are_bound_to_their_site(vault):
    with pytest.raises(VaultError, match="not example.com"):
        vault.add("cookies", {"domain": "example.com", "cookies": [{"name": "sid", "value": "x", "domain": "evil.com"}]})
    vault.add("cookies", {"domain": "example.com", "identity": "work",
                          "cookies": json.dumps([{"name": "sid", "value": "s3ss10n-value-long"}])})
    got = vault.cookies_for("vault://example.com/cookies")
    assert got[0]["secure"] and got[0]["domain"] == "example.com"


def test_values_are_masked_everywhere(vault):
    vault.add("login", {"domain": "amazon.in", "password": "hunter2-correct-horse"})
    vault.add("card", {"number": CARD, "expiry": "12/29", "domains": "amazon.in"})
    page = "Your password hunter2-correct-horse was saved. Card 4242 4242 4242 4242 / 4242424242424242"
    out = redact(page)
    assert "hunter2" not in out and "4242 4242 4242 4242" not in out and "4242424242424242" not in out
    assert "***vault://amazon.in/login#password***" in out
    # Tool results go through the same masking.
    from namma_agent.core.tools import ToolRegistry, ToolResult
    reg = ToolRegistry()
    reg.register("ocr", "o", {"type": "object", "properties": {}}, lambda _a: ToolResult(ok=True, content=page))
    assert "hunter2" not in reg.execute("ocr", {}).content


def test_vault_entries_never_reach_the_environment_or_the_secret_list(vault, monkeypatch):
    import os

    from namma_agent.core.secrets import bridge_env, get_store, is_vault_entry
    vault.add("login", {"domain": "amazon.in", "password": "hunter2-correct-horse"})
    names = [n for n in get_store().names() if is_vault_entry(n)]
    assert names
    bridge_env()
    assert not any(is_vault_entry(k) for k in os.environ)


def test_handles_parse():
    assert parse_handle("vault://amazon.in/login#password") == ("vault://amazon.in/login", "password")
    assert parse_handle("vault://card/4242") == ("vault://card/4242", "")
    with pytest.raises(VaultError):
        parse_handle("https://amazon.in")


# ── the browser side, with a fake page ────────────────────────────────────────

class _Loc:
    def __init__(self, frame, sel):
        self.frame, self.sel = frame, sel

    def count(self):
        return 1 if self.sel in self.frame.fields else 0

    @property
    def first(self):
        return self

    def fill(self, value):
        self.frame.filled[self.sel] = value


class _Frame:
    def __init__(self, fields):
        self.fields, self.filled = set(fields), {}

    def locator(self, sel):
        return _Loc(self, sel)


class _Page:
    def __init__(self, url, top=(), framed=()):
        self.url = url
        self.main_frame = _Frame(top)
        self.child = _Frame(framed)
        self.frames = [self.main_frame, self.child]


def test_secure_fill_resolves_after_the_gate_and_never_returns_the_secret(vault):
    vault.add("login", {"domain": "amazon.in", "password": "hunter2-correct-horse"})
    page = _Page("https://www.amazon.in/ap/signin", top=["#ap_password"])
    info = secure_fill(page, "#ap_password", "vault://amazon.in/login#password", vault)
    assert page.main_frame.filled["#ap_password"] == "hunter2-correct-horse"
    assert "hunter2" not in json.dumps(info)


def test_secure_fill_refuses_a_vault_value_in_an_iframe(vault):
    vault.add("login", {"domain": "amazon.in", "password": "hunter2-correct-horse"})
    page = _Page("https://www.amazon.in/", framed=["#pw"])
    with pytest.raises(VaultRefusal, match="embedded frame"):
        secure_fill(page, "#pw", "vault://amazon.in/login#password", vault)
    assert page.child.filled == {}


def test_secure_fill_refuses_the_wrong_site(vault):
    vault.add("login", {"domain": "amazon.in", "password": "hunter2-correct-horse"})
    page = _Page("https://amazon-in.login-verify.com/", top=["#pw"])
    with pytest.raises(VaultRefusal):
        secure_fill(page, "#pw", "vault://amazon.in/login#password", vault)
    assert page.main_frame.filled == {}


def test_plain_text_may_go_into_an_embedded_editor(vault):
    page = _Page("https://docs.example.com/", framed=["#body"])
    secure_fill(page, "#body", "hello", vault)
    assert page.child.filled["#body"] == "hello"


def test_browser_fill_is_gated_and_sees_the_page_domain():
    from namma_agent.core.policy import PolicyEngine, extract_facts
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.tools import browser
    reg = ToolRegistry()
    browser.register(reg)
    fill = reg.get("browser_fill")
    assert fill.destructive and reg.get("browser_click").destructive
    assert not reg.get("browser_read").destructive and fill.gate_context is not None
    e = PolicyEngine({"policy": {"rules": [{"id": "amazon-fill", "level": "auto", "tool": "browser_fill",
                                            "domain": "amazon.in"}]}})
    on_amazon = extract_facts("browser_fill", {"selector": "#q", "value": "x"}, destructive=True,
                              context_url="https://www.amazon.in/s")
    elsewhere = extract_facts("browser_fill", {"selector": "#q", "value": "x"}, destructive=True,
                              context_url="https://evil.example/")
    assert e.decide(on_amazon).outcome == "allow"
    assert e.decide(elsewhere).outcome == "ask"
    click_buy = extract_facts("browser_click", {"text": "Buy"}, destructive=True,
                              context_url="https://kite.zerodha.com/orders")
    assert e.decide(click_buy).hard_block == "trade"


def test_vault_list_tool_shows_handles_only(vault):
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.tools import vault as vault_tool
    vault.add("login", {"domain": "amazon.in", "username": "sam@example.com", "password": "hunter2-correct-horse"})
    reg = ToolRegistry()
    vault_tool.register(reg)
    out = reg.execute("vault_list", {"site": "amazon.in"}).content
    assert "vault://amazon.in/login" in out and "hunter2" not in out and "sam@example.com" not in out


def test_vault_api_never_echoes_values(vault):
    from fastapi.testclient import TestClient

    from namma_agent.core.memory import Database
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.server.api import create_app
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_server import ScriptedProvider
    svc = NammaAgentService(config={"persona": "core", "conversation": {}},
                            provider=ScriptedProvider([]), registry=ToolRegistry(), db=Database(":memory:"))
    set_vault(vault)          # the service built its own over the test store; use ours
    client = TestClient(create_app(svc))
    r = client.post("/api/vault", json={"type": "login", "domain": "github.com",
                                        "username": "sam", "password": "s3cret-pass-word"}).json()
    assert r["ok"] and r["added"] == "vault://github.com/login"
    assert "s3cret" not in json.dumps(r)
    bad = client.post("/api/vault", json={"type": "card", "number": CARD, "expiry": "12/29",
                                          "cvv": "123", "domains": "x.com"}).json()
    assert bad["ok"] is False and "never stored" in bad["error"]
    assert "s3cret" not in json.dumps(client.get("/api/vault").json())
    assert not any(n.startswith("NAMMA_VAULT_") for n in client.get("/api/secrets").json()["names"])
    gone = client.delete("/api/vault", params={"handle": "vault://github.com/login"}).json()
    assert gone["ok"] and gone["entries"] == []


def test_a_users_own_vault_token_is_still_an_ordinary_secret(vault, monkeypatch):
    """Only NAMMA_VAULT_<hex> names are typed-vault entries: a HashiCorp VAULT_TOKEN
    the user stored is bridged and listed like any other secret."""
    import os

    from namma_agent.core.secrets import bridge_env, get_store, is_vault_entry
    monkeypatch.delenv("VAULT_TOKEN", raising=False)
    get_store().set("VAULT_TOKEN", "hvs.users-own-token-1234")
    assert not is_vault_entry("VAULT_TOKEN") and not is_vault_entry("NAMMA_VAULT_X")
    bridge_env()
    assert os.environ.get("VAULT_TOKEN") == "hvs.users-own-token-1234"
    monkeypatch.delenv("VAULT_TOKEN", raising=False)


def test_edit_keeps_blank_secrets_and_moves_history(vault):
    vault.add("login", {"domain": "amazon.in", "username": "sam", "password": "hunter2-correct-horse"})
    with pytest.raises(VaultRefusal):
        vault.resolve("vault://amazon.in/login#password", "http://amazon.in/")
    e = vault.update("vault://amazon.in/login", {"username": "sam2", "password": ""})
    assert e["handle"] == "vault://amazon.in/login" and e["username"] != "s•••"
    assert vault.resolve("vault://amazon.in/login#password", "https://amazon.in/") == "hunter2-correct-horse"
    assert vault.resolve("vault://amazon.in/login#username", "https://amazon.in/") == "sam2"
    moved = vault.update("vault://amazon.in/login", {"domain": "amazon.com"})
    assert moved["handle"] == "vault://amazon.com/login" and len(moved["fills"]) == 3
    assert [h["handle"] for h in vault.handles()] == ["vault://amazon.com/login"]
    with pytest.raises(VaultRefusal):
        vault.resolve("vault://amazon.com/login#password", "https://amazon.in/")
    with pytest.raises(VaultError, match="never stored"):
        vault.update("vault://amazon.com/login", {"cvv": "123"})
    vault.add("card", {"number": CARD, "expiry": "12/29", "domains": "amazon.in"})
    c = vault.update("vault://card/4242", {"expiry": "01/30", "number": ""})
    assert c["expiry"] == "01/30" and c["last4"] == "4242"


def test_edit_over_the_api(vault):
    from fastapi.testclient import TestClient

    from namma_agent.core.memory import Database
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.server.api import create_app
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_server import ScriptedProvider
    svc = NammaAgentService(config={"persona": "core", "conversation": {}},
                            provider=ScriptedProvider([]), registry=ToolRegistry(), db=Database(":memory:"))
    set_vault(vault)
    client = TestClient(create_app(svc))
    client.post("/api/vault", json={"type": "login", "domain": "github.com", "password": "s3cret-pass-word"})
    r = client.patch("/api/vault", params={"handle": "vault://github.com/login"},
                     json={"username": "octo", "password": ""}).json()
    assert r["ok"] and r["updated"] == "vault://github.com/login" and "s3cret" not in json.dumps(r)
    assert vault.resolve("vault://github.com/login#password", "https://github.com/") == "s3cret-pass-word"
    bad = client.patch("/api/vault", params={"handle": "vault://nope/login"}, json={}).json()
    assert bad["ok"] is False
