"""Phase 18.9 / 18.10: one-time codes without the model, and the agent identifying
itself. The code a site emails is read server-side and filled straight into the
page; it must never appear in anything the model or the transcript sees."""
from __future__ import annotations

import json
import time

import pytest

from namma_agent.core import otp
from namma_agent.core.tools import ToolRegistry
from namma_agent.tools import browser

CODE = "482913"


def mail(sender, subject, body="", ago_min=1):
    return {"from": sender, "subject": subject, "body": body, "ts": time.time() - ago_min * 60}


# ── extracting the code ───────────────────────────────────────────────────────


@pytest.mark.parametrize("subject,body,want", [
    ("Your Amazon OTP", f"Use {CODE} to sign in. Do not share it.", CODE),
    (f"{CODE} is your verification code", "", CODE),
    ("Sign-in attempt", "Your one-time code: 482 913 (valid 10 minutes)", CODE),
    ("Security code", "Enter G7XK2P on the sign-in page", "G7XK2P"),
    ("Welcome to 2026", "Your order total is 2026 rupees. Thanks!", None),
    ("Newsletter", "Read our LOGIN tips and CODE of conduct", None),
    ("Verify your email", "Code: 1999? no — the code is 7731", "7731"),
])
def test_extract_code(subject, body, want):
    assert otp.extract_code(subject, body) == want


def test_site_binding_same_domain_or_brand():
    assert otp.matches_site("Amazon <no-reply@amazon.in>", "https://www.amazon.in/ap/cvf")
    assert otp.matches_site("account-update@amazon.com", "https://www.amazon.in/ap/cvf")
    assert otp.matches_site("x@mail.bbc.co.uk", "https://account.bbc.co.uk/signin")
    assert not otp.matches_site("alerts@hdfcbank.com", "https://www.amazon.in/ap/cvf")
    assert not otp.matches_site("", "https://www.amazon.in/")


def test_pick_code_refuses_other_senders_and_old_mail():
    page = "https://www.amazon.in/ap/cvf"
    bank = [mail("alerts@hdfcbank.com", f"{CODE} is your OTP")]
    with pytest.raises(otp.OtpError) as e:
        otp.pick_code(bank, page)
    assert "hdfcbank.com" in str(e.value) and CODE not in str(e.value)
    code, m = otp.pick_code(bank, page, allow_sender="hdfcbank.com")
    assert code == CODE
    with pytest.raises(otp.OtpError, match="last 10 minutes"):
        otp.pick_code([mail("no-reply@amazon.in", f"OTP {CODE}", ago_min=40)], page)
    newest = otp.pick_code([mail("no-reply@amazon.in", "OTP 111111", ago_min=5),
                            mail("no-reply@amazon.in", f"OTP {CODE}", ago_min=1)], page)
    assert newest[0] == CODE


# ── the tool: the code goes to the page, never to the model ─────────────────────


class FakeController:
    def __init__(self, url="https://www.amazon.in/ap/cvf", fail=None):
        self.url, self.fail, self.filled = url, fail, []

    def current_url(self):
        return self.url

    def fill(self, selector, value):
        if self.fail:
            raise RuntimeError(self.fail.format(value=value))
        self.filled.append((selector, value))
        return {"filled": selector, "url": self.url}


@pytest.fixture
def tool(monkeypatch):
    ctrl = FakeController()
    monkeypatch.setattr(browser, "_controller", ctrl)
    monkeypatch.setattr(browser, "_engine", lambda: "playwright")
    inbox = [mail("Amazon <no-reply@amazon.in>", "Your OTP", f"Use {CODE} to verify.")]
    monkeypatch.setattr(otp, "fetch_recent", lambda **kw: list(inbox))
    reg = ToolRegistry()
    browser.register(reg)
    return {"reg": reg, "ctrl": ctrl, "inbox": inbox}


def test_email_code_is_filled_and_never_in_the_result(tool):
    res = tool["reg"].execute("browser_fill_email_code", {"selector": "#otp"})
    assert res.ok, res.error
    assert tool["ctrl"].filled == [("#otp", CODE)]
    transcript = res.as_message_content() + json.dumps(res.data) + (res.error or "")
    assert CODE not in transcript and "amazon.in" in transcript


def test_fill_error_that_echoes_the_value_is_scrubbed(tool):
    tool["ctrl"].fail = "locator.fill: element not editable, value={value}"
    res = tool["reg"].execute("browser_fill_email_code", {"selector": "#otp"})
    assert not res.ok and CODE not in (res.error or "") and "not editable" in res.error


def test_phishing_page_gets_no_code(tool):
    tool["ctrl"].url = "https://amaz0n-verify.example/login"
    res = tool["reg"].execute("browser_fill_email_code", {"selector": "#otp"})
    assert not res.ok and tool["ctrl"].filled == [] and CODE not in res.error
    assert "amazon.in" in res.error


def test_email_code_tool_is_gated_and_page_bound(tool):
    t = tool["reg"].get("browser_fill_email_code")
    assert t.destructive and t.gate_context is not None


def test_no_mailbox_is_said_plainly(monkeypatch):
    from namma_agent.core.connectors.hub import set_hub
    set_hub(None)
    monkeypatch.setattr("namma_agent.tools.mail._accounts", lambda: [])
    with pytest.raises(otp.OtpError, match="no mailbox is linked"):
        otp.fetch_recent()


def test_google_mailbox_is_read_through_the_connector(monkeypatch):
    from namma_agent.core.connectors import google
    monkeypatch.setattr(google, "route", lambda **kw: object())
    monkeypatch.setattr(google, "gmail_list", lambda q, n, a: (
        [{"id": "m1"}], "me@example.com") if q.startswith("after:") else pytest.fail(q))
    monkeypatch.setattr(google, "gmail_read", lambda mid, a: ({
        "from": "no-reply@amazon.in", "subject": "OTP", "body_text": f"code {CODE}",
        "date": "Sun, 13 Dec 2026 10:00:00 +0000"}, "me@example.com"))
    msgs = otp.fetch_recent(within_minutes=5)
    assert msgs[0]["from"] == "no-reply@amazon.in" and msgs[0]["ts"] > 0


# ── 18.10 the agent identifies itself ───────────────────────────────────────────


def test_agent_user_agent_marks_the_agent_once():
    from namma_agent.core.browser_controller import agent_user_agent
    ua = agent_user_agent("Mozilla/5.0 Chrome/131")
    assert ua.startswith("Mozilla/5.0 Chrome/131 NammaAgent/") and "AI agent acting for its user" in ua
    assert agent_user_agent(ua) == ua


def test_identify_setting_sets_the_header_and_skips_masking():
    from namma_agent.core.browser_controller import BrowserController

    class Page:
        def evaluate(self, js):
            return "Mozilla/5.0 Chrome/131"

    class Ctx:
        def __init__(self):
            self.pages, self.headers, self.scripts = [Page()], None, []

        def set_extra_http_headers(self, h):
            self.headers = h

        def add_init_script(self, s):
            self.scripts.append(s)

    on, off = Ctx(), Ctx()
    BrowserController(identify_as_agent=True)._finish_context(on)
    BrowserController(identify_as_agent=False)._finish_context(off)
    assert "NammaAgent/" in on.headers["User-Agent"] and on.scripts == []
    assert off.headers is None and off.scripts


# ── TOTP from the vault (17.5) never reaches the model either ───────────────────


def test_totp_fill_keeps_the_code_out_of_the_result(tmp_path, monkeypatch):
    from namma_agent.core.secrets import SecretStore, set_store
    from namma_agent.core.vault import Vault, secure_fill, set_vault, totp_code
    seed = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    store = SecretStore(str(tmp_path))
    set_store(store)
    v = Vault(store, tmp_path / "vault.index.json")
    set_vault(v)
    try:
        v.add("totp", {"domain": "github.com", "seed": seed})
        typed = []

        class Loc:
            first = property(lambda self: self)

            def count(self):
                return 1

            def fill(self, value):
                typed.append(value)

        class Frame:
            def locator(self, sel):
                return Loc()

        class Page:
            url = "https://github.com/sessions/two-factor"
            main_frame = Frame()
            frames = [main_frame]

        class Ctrl:
            def current_url(self):
                return Page.url

            def fill(self, selector, value):
                return secure_fill(Page(), selector, value, v)

        monkeypatch.setattr(browser, "_controller", Ctrl())
        monkeypatch.setattr(browser, "_engine", lambda: "playwright")
        reg = ToolRegistry()
        browser.register(reg)
        res = reg.execute("browser_fill", {"selector": "#otp", "value": "vault://github.com/totp#code"})
        assert res.ok, res.error
        code = totp_code(seed)
        assert typed and typed[0] in (code, totp_code(seed, at=time.time() - 30))
        transcript = res.as_message_content() + json.dumps(res.data) + (res.error or "")
        assert typed[0] not in transcript and "vault://github.com/totp" in transcript
    finally:
        set_vault(None)
        set_store(None)
