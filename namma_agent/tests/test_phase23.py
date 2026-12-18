"""Phase 23 on the server: money rules, UPI links and outcomes, the capability check
in the executor, fingerprint-signed approvals, the sealed OTP reader, guarded card
checkout (fake page, test card numbers only) and undo."""
from __future__ import annotations

import base64
import json
import re
import socket
import time

import pytest

from namma_agent.core import capabilities as caps
from namma_agent.core.approval_signing import ApprovalSigner, needs_signature, set_signer
from namma_agent.core.capabilities import CapabilityGate, Request, set_gate
from namma_agent.core.checkout import Approved, CheckoutError, preconditions, run
from namma_agent.core.money import (
    Caps,
    Money,
    MoneyError,
    parse_bank_message,
    parse_upi_link,
    parse_upi_response,
    payee_address,
    set_money,
    upi_uri,
)
from namma_agent.core.sealed_otp import Payment, SealedOtpError, read_otp
from namma_agent.core.secrets import SecretStore, set_store
from namma_agent.core.signed_gate import signed_approval
from namma_agent.core.tools import ToolRegistry
from namma_agent.core.undo import UndoStore, set_undo
from namma_agent.core.vault import Vault, set_vault

CARD = "4242 4242 4242 4242"          # a payment provider's published test number


@pytest.fixture
def money():
    m = Money()
    set_money(m)
    yield m
    set_money(None)


@pytest.fixture
def gate():
    g = CapabilityGate()
    set_gate(g)
    yield g
    set_gate(None)


@pytest.fixture
def signer():
    s = ApprovalSigner()
    set_signer(s)
    yield s
    set_signer(None)


@pytest.fixture
def undo():
    u = UndoStore()
    set_undo(u)
    yield u
    u.close()
    set_undo(None)


@pytest.fixture
def vault(tmp_path):
    store = SecretStore(str(tmp_path))
    set_store(store)
    v = Vault(store, tmp_path / "vault.index.json")
    set_vault(v)
    yield v
    set_vault(None)
    set_store(None)


def _phone_key():
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    pub = base64.b64encode(key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()

    def sign(msg: str) -> str:
        return base64.b64encode(key.sign(msg.encode(), ec.ECDSA(hashes.SHA256()))).decode()
    return pub, sign


# ── UPI links and outcomes (23.3) ───────────────────────────────────────────

def test_payee_types_build_the_right_upi_address():
    assert payee_address("ravi@okaxis") == "ravi@okaxis"
    assert payee_address(account="1234 5678 9012", ifsc="hdfc0001234") == "123456789012@HDFC0001234.ifsc.npci"
    with pytest.raises(MoneyError):
        payee_address("not-a-upi-id")
    with pytest.raises(MoneyError):
        payee_address(account="12", ifsc="HDFC0001234")
    with pytest.raises(MoneyError):
        payee_address(account="123456789012", ifsc="HDFC1234")
    uri = upi_uri("ravi@okaxis", "Ravi K", 250.5, "Dinner split", "NAREF1")
    # No tr for a person: some UPI apps decline a P2P intent that carries one.
    assert uri == "upi://pay?pa=ravi@okaxis&pn=Ravi%20K&am=250.50&cu=INR&tn=Dinner%20split"
    with pytest.raises(MoneyError):
        upi_uri("ravi@okaxis", "", 0, "", "r")


def test_a_upi_result_saying_null_has_no_transaction_id():
    from namma_agent.core.money import parse_upi_response
    # What the owner's UPI app returned on 2026-12-15 (shown as "Txn null" before).
    assert parse_upi_response("txnId=null&responseCode=02&Status=SUBMITTED") == {
        "status": "submitted", "response_code": "02"}


def test_a_bills_upi_link_is_parsed_and_its_reference_replaced():
    link = parse_upi_link("upi://pay?pa=bescom@sbi&pn=BESCOM&am=1432.00&tn=Bill%20123&mc=4900&tr=BILLREF&cu=INR")
    assert link == {"pa": "bescom@sbi", "pn": "BESCOM", "tn": "Bill 123", "mc": "4900", "cu": "INR", "am": 1432.0}
    merchant = upi_uri(link["pa"], link["pn"], link["am"], link["tn"], "NAOURS", link["mc"])
    assert "mc=4900" in merchant and merchant.endswith("tr=NAOURS")
    with pytest.raises(MoneyError):
        parse_upi_link("https://evil.example/pay")
    with pytest.raises(MoneyError):
        parse_upi_link("upi://pay?pa=x@y&cu=USD")


def test_upi_app_results_and_bank_messages_are_parsed():
    r = parse_upi_response("txnId=AXI123&responseCode=00&Status=SUCCESS&txnRef=NAREF1")
    assert r == {"status": "success", "txn_id": "AXI123", "response_code": "00", "txn_ref": "NAREF1"}
    assert parse_upi_response("Status=FAILURE")["status"] == "failure"
    assert parse_upi_response("")["status"] == "unknown"
    a = parse_bank_message("Rs.1.00 debited from A/c XX1234 on 15-12-26 to VPA testshop@ybl. UPI Ref No 512345678901")
    assert a["direction"] == "debit" and a["amount"] == 1.0 and a["ref"] == "512345678901"
    assert a["payee"] == "testshop@ybl" and a["status"] == "success"
    b = parse_bank_message("Sent Rs.2,500.00 From HDFC Bank A/C *1234 To Ravi Kumar On 15/12/26 Ref 512345678902")
    assert b["amount"] == 2500.0 and b["payee"] == "Ravi Kumar" and b["ref"] == "512345678902"
    c = parse_bank_message("INR 499.00 spent on ICICI Bank Card XX9876 on 15-Dec-26 at AMAZON. Avl Lmt INR 50,000")
    assert c["amount"] == 499.0 and c["last4"] == "9876" and c["payee"] == "AMAZON"
    d = parse_bank_message("Your UPI transaction of Rs 100 to x@ybl has failed")
    assert d["status"] == "failure"
    assert parse_bank_message("Rs.50.00 credited to your account by x@ybl")["direction"] == "credit"
    assert parse_bank_message("Your OTP is 123456") is None


# ── caps and the ledger (23.5) ──────────────────────────────────────────────

def test_caps_are_checked_in_code(money):
    money.save_caps({"monthly": 1000, "per_payment": 600, "per_merchant": {"shop@ybl": 300}})
    assert money.refuse(700, "a@ybl").startswith("₹700.00 is over the per-payment cap")
    assert money.refuse(400, "shop@ybl").startswith("That would pass this month's cap for shop@ybl")
    assert money.refuse(500, "a@ybl") == ""
    money.add("upi", "a@ybl", 500, status="pending")              # an unpaid card holds no budget
    assert money.refuse(600, "b@ybl") == ""
    money.add("upi", "a@ybl", 500, status="paid")
    assert "budget" in money.refuse(600, "b@ybl")
    assert "card checkout is switched off" in money.refuse(10, "amazon.in", kind="card").lower()
    money.save_caps({"payments_on": False})
    assert "switched off" in money.refuse(1, "a@ybl")


def test_caps_validate_their_fields():
    c = Caps.from_dict({"monthly": "-5", "card_merchants": "https://www.Amazon.in/cart, flipkart.com",
                        "cards": ["vault://amazon.in/card", "nope"], "otp_senders": "HDFCBK\nalerts@icici"})
    assert c.monthly == 0 and c.card_merchants == ["amazon.in", "flipkart.com"]
    assert c.cards == ["vault://amazon.in/card"] and c.otp_senders == ["alerts@icici", "hdfcbk"]


def test_a_bank_message_settles_the_waiting_payment(money):
    row = money.add("upi", "testshop@ybl", 1.0, vpa="testshop@ybl", payee_name="Testshop")
    other = money.add("upi", "ravi@okaxis", 1.0)
    out = money.reconcile(parse_bank_message("Rs.1.00 debited from A/c XX1 to VPA testshop@ybl UPI Ref No 5123456789"))
    assert out["id"] == row["id"] and out["status"] == "paid" and out["bank_ref"] == "5123456789"
    assert money.get(other["id"])["status"] == "pending"


def test_prepare_payment_makes_a_card_and_asks_above_the_threshold(money):
    from namma_agent.tools import payments
    reg = ToolRegistry()
    payments.register(reg)
    res = reg.execute("prepare_payment", {"upi_id": "testshop@ybl", "amount": 1, "name": "Testshop"})
    assert res.ok, res.error
    card = json.loads(res.data["inline"].split("\n", 1)[1].rsplit("```", 1)[0])
    assert card["uri"].startswith("upi://pay?pa=testshop@ybl&pn=Testshop&am=1.00&cu=INR")
    assert money.get(card["id"])["status"] == "pending"
    assert "Nothing is paid yet" in res.content
    tool = reg.get("prepare_payment")
    assert tool.ask_if({"amount": 1500}) == "" and "always ask above" in tool.ask_if({"amount": 2500})
    money.save_caps({"per_payment": 100})
    assert "spending caps" in reg.execute("prepare_payment", {"upi_id": "asha@ybl", "amount": 101}).error
    bill = reg.execute("prepare_payment", {"upi_link": "upi://pay?pa=bescom@sbi&pn=BESCOM&am=99&mc=4900"})
    assert bill.ok and "BESCOM" in bill.content


# ── the capability check in the executor (23.2) ────────────────────────────

def _money_registry(calls):
    reg = ToolRegistry()
    t = reg.register("pay_merchant", "pay", {"type": "object", "properties": {}},
                     lambda a: calls.append(a) or "paid", destructive=True)
    t.money = lambda a: Request(tool="pay_merchant", merchant=a["merchant"], amount=a["amount"], currency="INR")
    return reg


def test_no_token_means_no_payment_and_a_token_works_once(money, gate):
    calls = []
    reg = _money_registry(calls)
    args = {"merchant": "amazon.in", "amount": 499.0}
    res = reg.execute("pay_merchant", args)
    assert not res.ok and "no capability" in res.error and calls == []
    caps.grant("pay_merchant", args, caps.payment_token(gate, tool="pay_merchant", merchant="amazon.in",
                                                         amount=499.0, currency="INR"))
    assert reg.execute("pay_merchant", dict(args)).ok and len(calls) == 1
    assert not reg.execute("pay_merchant", dict(args)).ok        # single use
    # a grant is bound to the exact call: a bigger amount finds no token
    caps.grant("pay_merchant", args, caps.payment_token(gate, tool="pay_merchant", merchant="amazon.in",
                                                         amount=499.0, currency="INR"))
    assert not reg.execute("pay_merchant", {"merchant": "amazon.in", "amount": 999.0}).ok
    money.save_caps({"per_payment": 100})
    assert "spending caps" in reg.execute("pay_merchant", args).error


def test_held_tokens_reach_a_sub_agent_only_attenuated(money, gate):
    calls = []
    reg = _money_registry(calls)
    parent = gate.mint(caps.caveat("tool", "pay_merchant"), caps.caveat("merchant", "amazon.in"),
                       caps.caveat("max_amount", 500), caps.caveat("currency", "INR"))
    h = caps.hold([parent])
    try:
        children = caps.for_child(ttl_s=60)
    finally:
        caps.release(h)
    child = children[0]
    assert child.id == parent.id and "uses <= 1" in child.caveats and any(c.startswith("expires") for c in child.caveats)
    with pytest.raises(caps.CapabilityError):
        caps.attenuate(child, caps.caveat("max_amount", 900))          # can't widen
    h = caps.hold(children)
    try:
        assert reg.execute("pay_merchant", {"merchant": "amazon.in", "amount": 100.0}).ok
        assert not reg.execute("pay_merchant", {"merchant": "amazon.in", "amount": 100.0}).ok
    finally:
        caps.release(h)
    assert not reg.execute("pay_merchant", {"merchant": "amazon.in", "amount": 50.0}).ok  # routine: none held


# ── signed approvals on the server (23.1) ──────────────────────────────────

def test_signed_approval_needs_the_phone_and_mints_the_token(money, gate, signer):
    calls = []
    reg = _money_registry(calls)
    tool = reg.get("pay_merchant")
    args = {"merchant": "amazon.in", "amount": 499.0}
    notes = []
    # no phone paired: a payment is refused (a tap can't stand in for the fingerprint)
    assert signed_approval("pay_merchant", args, tool, lambda extra: {"approved": True},
                           notice=notes.append) is False and "paired phone" in notes[0]
    pub, sign = _phone_key()
    assert signer.register("phone-1", pub, "Redmi")["ok"]
    seen = {}

    def phone(extra):
        seen.update(extra)
        return {"approved": True, "nonce": extra["challenge"]["nonce"], "signature": sign(extra["challenge"]["message"])}
    assert signed_approval("pay_merchant", args, tool, phone) is True
    assert seen["signed"] and len(seen["challenge"]["hash"]) == 64
    assert reg.execute("pay_merchant", dict(args)).ok                 # the token was granted
    # a desktop click without a signature, a wrong key, or a changed action: refused
    assert signed_approval("pay_merchant", args, tool, lambda e: {"approved": True}) is False
    other_pub, other_sign = _phone_key()
    assert signed_approval("pay_merchant", args, tool, lambda e: {
        "approved": True, "nonce": e["challenge"]["nonce"], "signature": other_sign(e["challenge"]["message"])}) is False
    assert len(calls) == 1


def test_which_steps_must_be_signed(signer):
    class T:
        money = None
        risky = False
    assert needs_signature("gmail_send", T(), "risky") and needs_signature("telegram_send", T(), "risky")
    assert not needs_signature("write_file", T(), "risky") and needs_signature("write_file", T(), "all")
    assert not needs_signature("gmail_send", T(), "off")
    m = T()
    m.money = lambda a: None
    assert needs_signature("anything", m, "off")
    # a send with no phone paired falls back to the ordinary card
    assert signed_approval("gmail_send", {"to": "a@b.c"}, T(), lambda e: {"approved": True}) is None


def test_money_tools_always_ask_and_never_join_allow_for_this_chat():
    from namma_agent.core.agent import Agent
    from namma_agent.core.policy import Decision

    class Policy:
        def decide(self, *a, **k):
            return Decision("allow", "auto", reason="ok")

    class Tool:
        name = "pay"
        category = ""
        destructive = False
        money = staticmethod(lambda a: None)
        ask_if = None
    agent = Agent.__new__(Agent)
    agent.policy = Policy()
    d = Agent._decide(agent, "pay", Tool(), {}, {"kind": "auto"})
    assert d.outcome == "ask" and "always needs your approval" in d.reason


# ── the sealed OTP reader (23.4) ───────────────────────────────────────────

@pytest.fixture
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the sealed OTP reader must not touch the network")
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def test_the_sealed_reader_returns_only_the_digits(no_network):
    now = 1_765_800_000.0
    pay = Payment(merchant="amazon.in", amount=499.0, last4="4242", opened_at=now)
    msgs = [
        {"from": "HDFCBK", "ts": now - 600, "text": "OTP 111111 for INR 499.00 at AMAZON on card XX4242"},  # too old
        {"from": "HDFCBK", "ts": now + 20, "text": "382910 is your OTP for txn of INR 499.00 at AMAZON on card ending 4242. Valid 5 min."},
        {"from": "friend", "ts": now + 30, "text": "my otp is 999999"},                                       # not the bank
    ]
    code = read_otp(msgs, pay)
    assert code == "382910" and code.isdigit()
    with pytest.raises(SealedOtpError):
        read_otp(msgs[:1], pay)


def test_the_sealed_reader_stops_on_another_payments_otp(no_network):
    now = 1_765_800_000.0
    pay = Payment(merchant="amazon.in", amount=499.0, last4="4242", opened_at=now)
    with pytest.raises(SealedOtpError, match="different amount"):
        read_otp([{"from": "b", "ts": now + 5, "text": "OTP 445566 for INR 9,999.00 at AMAZON card XX4242"}], pay)
    with pytest.raises(SealedOtpError, match="different merchant"):
        read_otp([{"from": "b", "ts": now + 5, "text": "OTP 445566 for INR 499.00 at FLIPKART card XX4242"}], pay)
    senders = Payment(merchant="amazon.in", amount=499.0, last4="", opened_at=now, senders=("hdfcbk",))
    assert read_otp([{"from": "VM-HDFCBK", "ts": now + 5, "text": "Your OTP is 7788 for Rs 499.00"}], senders) == "7788"


# ── guarded card checkout (23.4), against a fake page ──────────────────────

class FakePage:
    def __init__(self, url="https://www.amazon.in/checkout", amount=499.0, currency="INR",
                 text="Order total ₹499.00", otp=False, change_after_fill=None):
        self._url, self.amount, self.currency, self._text, self.otp = url, amount, currency, text, otp
        self.fields, self.submitted, self.unsaved, self.change_after_fill = {}, 0, 0, change_after_fill
        self.otp_code = None

    def url(self):
        return self._url

    def total(self):
        if self.change_after_fill and "cvc" in self.fields:
            return self.change_after_fill, self.currency
        return self.amount, self.currency

    def text(self):
        return self._text

    def fill_card(self, part, value, frames):
        if part == "probe_number_filled":
            return bool(self.fields.get("number"))
        self.fields[part] = value
        return True

    def unsave_card(self):
        self.unsaved += 1
        return 1

    def submit(self, button):
        self.submitted += 1

    def otp_needed(self):
        return self.otp

    def fill_otp(self, code):
        self.otp_code = code

    def order(self):
        return {"success": True, "order_id": "404-1234567", "cancel_url": "https://www.amazon.in/cancel/404"}


def _ready(money, vault):
    e = vault.add("card", {"number": CARD, "expiry": "12/29", "name": "Sam", "domains": "amazon.in"})
    money.save_caps({"card_checkout_on": True, "cards": [e["handle"]], "card_merchants": ["amazon.in"]})
    return Approved(merchant="amazon.in", amount=499.0, currency="INR", card=e["handle"])


def test_a_guarded_checkout_pays_records_and_registers_the_cancel_link(money, vault, undo, caplog):
    ap = _ready(money, vault)
    page = FakePage(otp=True)
    now = time.time()
    msgs = [{"from": "HDFCBK", "ts": now + 1, "text": "OTP 382910 for INR 499.00 at AMAZON on card XX4242"}]
    row = run(page, ap, money=money, vault=vault, ask_cvc=lambda prompt: "123",
              bank_messages=lambda since: msgs, clock=lambda: now, sleep=lambda s: None)
    assert row["status"] == "paid" and row["order_id"] == "404-1234567" and row["last4"] == "4242"
    assert page.fields["number"] == "4242424242424242" and page.fields["cvc"] == "123"
    assert page.unsaved == 1 and page.submitted == 1 and page.otp_code == "382910"
    blob = json.dumps(money.list()) + caplog.text + json.dumps(undo.open())
    # The CVC as a number on its own: "123" also turns up inside today's Unix time (1,800,123,xxx).
    assert not re.search(r"(?<!\d)123(?!\d)", blob) and "382910" not in blob and "4242424242424242" not in blob
    assert [u["label"] for u in undo.open()] == ["Cancel order 404-1234567 at amazon.in"]


@pytest.mark.parametrize("page,match", [
    (FakePage(amount=599.0), "not the approved 499.00"),
    (FakePage(currency="USD"), "currency is USD"),
    (FakePage(url="https://www.amaz0n-pay.in/checkout"), "isn't amazon.in"),
    (FakePage(url="http://www.amazon.in/checkout"), "HTTPS"),
    (FakePage(text="Prime: ₹499.00 per month, auto-renews"), "recurring"),
    (FakePage(change_after_fill=999.0), "just before paying"),
])
def test_a_checkout_stops_when_anything_changed(money, vault, undo, page, match):
    ap = _ready(money, vault)
    with pytest.raises(CheckoutError, match=match):
        run(page, ap, money=money, vault=vault, ask_cvc=lambda p: "123", bank_messages=lambda s: [])
    if match != "just before paying":
        assert page.submitted == 0


def test_checkout_preconditions(money, vault):
    ap = _ready(money, vault)
    url = "https://www.amazon.in/checkout"
    preconditions(ap, url, money=money, vault=vault)
    money.save_caps({"card_merchants": []})
    with pytest.raises(CheckoutError, match="merchant list"):
        preconditions(ap, url, money=money, vault=vault)
    money.save_caps({"card_merchants": ["amazon.in"], "cards": []})
    with pytest.raises(CheckoutError, match="isn't turned on"):
        preconditions(ap, url, money=money, vault=vault)
    with pytest.raises(CheckoutError, match="banking, wallet"):
        preconditions(Approved("icicibank.com", 10, "INR", ap.card), "https://icicibank.com", money=money, vault=vault)
    money.save_caps({"cards": [ap.card], "card_checkout_on": False})
    with pytest.raises(CheckoutError, match="switched off"):
        preconditions(ap, url, money=money, vault=vault)


def test_no_cvc_or_a_wrong_otp_stops_before_money_moves(money, vault, undo):
    ap = _ready(money, vault)
    page = FakePage()
    with pytest.raises(CheckoutError, match="security code"):
        run(page, ap, money=money, vault=vault, ask_cvc=lambda p: None, bank_messages=lambda s: [])
    assert page.submitted == 0
    page = FakePage(otp=True)
    now = time.time()
    with pytest.raises(CheckoutError, match="different merchant"):
        run(page, ap, money=money, vault=vault, ask_cvc=lambda p: "123",
            bank_messages=lambda s: [{"from": "b", "ts": now + 1, "text": "OTP 112233 for INR 499.00 at FLIPKART card XX4242"}],
            clock=lambda: now, sleep=lambda s: None)
    assert page.otp_code is None and money.list()[0]["status"] == "failure"


def test_a_test_shop_on_this_computer_keeps_its_address_in_the_vault():
    from namma_agent.core.vault import _norm_domain
    assert _norm_domain("http://127.0.0.1:8767/checkout") == "127.0.0.1"
    assert _norm_domain("http://localhost:8767/") == "localhost"
    assert _norm_domain("https://www.amazon.in/cart") == "amazon.in"


def test_the_cvc_typed_in_the_approval_card_waits_once_and_not_for_long():
    from namma_agent.core.checkout import stash_cvc, take_cvc
    assert not stash_cvc("k", "12a") and not stash_cvc("k", "12345") and not stash_cvc("", "123")
    assert stash_cvc("k", "123", now=1000.0)
    assert take_cvc("k", now=1001.0) == "123" and take_cvc("k", now=1001.0) is None     # once
    stash_cvc("k", "4321", now=1000.0)
    assert take_cvc("k", now=1000.0 + 601) is None                                       # 10 min at most


class TakeoverPage(FakePage):
    """The bank's code box shows; the user types the code on the page, and it goes."""
    def __init__(self, looks_before_done=2, **kw):
        super().__init__(otp=True, **kw)
        self.looks, self.left, self.handed = 0, looks_before_done, 0

    def otp_shown(self):
        self.looks += 1
        return self.looks <= self.left

    def hand_over(self):
        self.handed += 1


def test_the_user_can_finish_the_banks_step_on_the_page_like_nods_takeover(money, vault, undo):
    ap = _ready(money, vault)
    page, steps, now = TakeoverPage(), [], [1_765_800_000.0]

    def clock():
        now[0] += 1
        return now[0]
    row = run(page, ap, money=money, vault=vault, ask_cvc=lambda p: "123", bank_messages=lambda s: [],
              clock=clock, sleep=lambda s: None, step=lambda n, t: steps.append((n, t)))
    assert row["status"] == "paid" and page.otp_code is None and page.handed == 1 and page.looks == 3
    names = [n for n, _ in steps]
    assert names == ["fill", "cvc", "pay", "bank", "confirm", "done"]
    assert "You have control" in dict(steps)["bank"]
    assert not re.search(r"(?<!\d)123(?!\d)", json.dumps(steps)) and "4242424242424242" not in json.dumps(steps)
    # nobody typed it and no message came: stopped as before, the row is "unknown"
    page = TakeoverPage(looks_before_done=10**6)
    with pytest.raises(CheckoutError, match="OTP page"):
        run(page, ap, money=money, vault=vault, ask_cvc=lambda p: "123", bank_messages=lambda s: [],
            clock=clock, sleep=lambda s: None, otp_wait_s=5)


def test_the_checkout_card_takes_the_cvc_and_only_a_signed_approval_hands_it_over(money, gate, signer):
    """Nod-style: the code is typed in the approval card (desktop: a separate message
    while the card waits; phone: with its signed answer). It reaches the checkout only
    after the fingerprint, once, and is never sent back to any client."""
    from fastapi.testclient import TestClient

    from namma_agent.core.checkout import take_cvc
    from namma_agent.core.interactive import get_current_session
    from namma_agent.core.providers.base import LLMResponse, ToolCall
    from namma_agent.server.api import create_app
    from namma_agent.tests.test_server import _service
    from namma_agent.tools.checkout import _approved, cvc_key
    pub, sign = _phone_key()
    signer.register("phone-1", pub, "Redmi")
    args = {"merchant": "amazon.in", "amount": 499.0, "currency": "INR", "card": "vault://amazon.in/card"}
    money.save_caps({"card_checkout_on": True, "cards": [args["card"]], "card_merchants": ["amazon.in"]})
    for how in ("desktop", "phone", "unsigned"):
        got = []
        reg = ToolRegistry()
        t = reg.register("card_checkout", "pay", {"type": "object", "properties": {}},
                         lambda a: got.append(take_cvc(cvc_key(get_current_session() or "", _approved(a)))) or "ok",
                         destructive=True)
        t.money = lambda a: Request(tool="card_checkout", merchant=a["merchant"], amount=a["amount"], currency="INR")
        app = create_app(_service([LLMResponse(tool_calls=[ToolCall(id="t1", name="card_checkout", args=args)]),
                                   LLMResponse(content="Done.")], registry=reg))
        seen = []
        with TestClient(app).websocket_connect("/ws") as ws:
            ws.send_json({"type": "user_input", "text": "buy it"})
            while True:
                msg = ws.receive_json()
                seen.append(msg)
                if msg["type"] == "approval_request":
                    assert msg["needs_cvc"] is True
                    ch = msg["challenge"]
                    extra = {"nonce": ch["nonce"], "signature": sign(ch["message"])} if how != "unsigned" else {}
                    if how == "phone":
                        extra["cvc"] = "4321"
                    else:
                        ws.send_json({"type": "approval_secret", "id": msg["id"], "cvc": "123"})
                    ws.send_json({"type": "approval_response", "id": msg["id"], "approved": True, **extra})
                if msg["type"] == "turn_result":
                    break
        assert got == {"desktop": ["123"], "phone": ["4321"], "unsigned": []}[how]
        blob = json.dumps(seen)
        assert '"123"' not in blob and "4321" not in blob


def test_the_card_checkout_tool_refuses_without_a_token(money, vault, gate):
    from namma_agent.tools import checkout
    ap = _ready(money, vault)
    reg = ToolRegistry()
    checkout.register(reg)
    t = reg.get("card_checkout")
    assert t.money is not None and t.risky and t.destructive
    res = reg.execute("card_checkout", {"merchant": "amazon.in", "card": ap.card, "amount": 499, "currency": "INR"})
    assert not res.ok and "no capability" in res.error


# ── undo (23.6) ─────────────────────────────────────────────────────────────

def test_a_calendar_event_can_be_undone(undo, monkeypatch):
    from namma_agent.core.connectors import google
    from namma_agent.tools import gws
    gws.register(ToolRegistry())
    deleted = []
    monkeypatch.setattr(google, "calendar_delete", lambda eid, account="": deleted.append(eid))
    item = undo.record("s1", "calendar_create_event", {"summary": "Dentist"}, {"id": "ev42"})
    assert item["label"] == "Delete event 'Dentist'" and undo.open("s1")[0]["id"] == item["id"]
    out = undo.run(item["id"])
    assert out["ok"] and deleted == ["ev42"] and undo.open("s1") == []
    assert not undo.run(item["id"])["ok"]                      # only once


def test_a_sent_mail_waits_in_its_window_and_undo_keeps_it_unsent(undo, monkeypatch):
    from namma_agent.core.connectors import google
    from namma_agent.tools import gws
    sent, deleted = [], []
    monkeypatch.setattr(google, "gmail_draft_create", lambda *a, **k: ({"id": "d1"}, "me@x"))
    monkeypatch.setattr(google, "gmail_draft_send", lambda did, account="": sent.append(did))
    monkeypatch.setattr(google, "gmail_draft_delete", lambda did, account="": deleted.append(did))
    monkeypatch.setattr(gws, "_send_delay", lambda: 0.3)
    reg = ToolRegistry()
    gws.register(reg)
    res = reg.execute("gmail_send", {"to": "a@b.c", "subject": "Hi", "body": "x"})
    assert res.ok and "goes out in 0 s" in res.content and res.data["undo_id"]
    assert undo.run(res.data["undo_id"])["ok"] and deleted == ["d1"]
    time.sleep(0.6)
    assert sent == []
    res2 = reg.execute("gmail_send", {"to": "a@b.c", "subject": "Hi", "body": "x"})
    time.sleep(0.8)
    assert sent == ["d1"] and not undo.run(res2.data["undo_id"])["ok"]


def test_reminders_and_tasks_can_be_undone_and_windows_close(undo):
    from namma_agent.tools import scheduler
    reg = ToolRegistry()
    scheduler.register(reg)
    res = reg.execute("add_reminder", {"text": "call mom"})
    item = undo.record("s1", "add_reminder", {"text": "call mom"}, res.data)
    assert item["label"].startswith("Remove reminder #")
    assert undo.run(item["id"])["ok"]
    assert "call mom" not in reg.execute("list_reminders", {}).content
    late = UndoStore(clock=lambda: 0.0)
    gone = late.add("s1", "x", "old", "reminder_remove", {"id": 1}, window_s=10)
    late._clock = lambda: 100.0
    assert late.open() == [] and late.run(gone["id"])["error"] == "The undo window has closed."
    late.close()


def test_the_agent_attaches_undo_to_the_finished_step(undo):
    from namma_agent.core.agent import Agent
    from namma_agent.core.tools import ToolResult
    from namma_agent.tools import scheduler
    scheduler.register(ToolRegistry())
    out = Agent._record_undo("s9", "add_reminder", {"text": "x"},
                             ToolResult(ok=True, content="", data={"id": 7, "text": "x"}))
    assert out["label"] == "Remove reminder #7: x" and out["expires"] > time.time()
    assert Agent._record_undo("s9", "add_reminder", {}, ToolResult(ok=False, content="", error="e")) is None


# ── the HTTP API ────────────────────────────────────────────────────────────

def test_spending_keys_and_undo_endpoints(money, signer, undo, vault):
    from fastapi.testclient import TestClient

    from namma_agent.core.memory import Database
    from namma_agent.server.api import create_app
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_server import ScriptedProvider
    svc = NammaAgentService(config={"persona": "core", "conversation": {}},
                            provider=ScriptedProvider([]), registry=ToolRegistry(), db=Database(":memory:"))
    set_vault(vault)
    client = TestClient(create_app(svc))
    r = client.post("/api/spending", json={"caps": {"monthly": 5000, "card_checkout_on": True}}).json()
    assert r["caps"]["monthly"] == 5000 and r["caps"]["card_checkout_on"] and r["approvals"]["has_key"] is False
    pub, _ = _phone_key()
    k = client.post("/api/approvals/keys", json={"device_id": "p1", "public_key": pub, "label": "Redmi"}).json()
    assert k["ok"] and k["has_key"] and k["keys"][0]["label"] == "Redmi"
    assert client.post("/api/approvals/keys", json={"device_id": "p2", "public_key": "junk"}).json()["ok"] is False
    assert client.post("/api/approvals/mode", json={"mode": "all"}).json()["mode"] == "all"
    assert client.delete("/api/approvals/keys/p1").json()["has_key"] is False
    row = money.add("upi", "a@ybl", 10)
    paid = client.post(f"/api/payments/{row['id']}/result", json={"response": "Status=SUCCESS&txnRef=x"}).json()
    assert paid["payment"]["status"] == "success"
    item = undo.add("s1", "add_reminder", "Remove reminder #1", "reminder_remove", {"id": 999}, 60)
    assert client.get("/api/undo?session_id=s1").json()["actions"][0]["id"] == item["id"]
    assert client.post(f"/api/undo/{item['id']}").json()["ok"] is False      # no such reminder


def test_a_payment_over_the_socket_runs_only_with_the_phones_signature(money, gate, signer):
    """Desktop asks, the phone signs ("approve on phone"): the card carries the
    challenge, an unsigned Allow is refused, the signed one runs the payment once."""
    from fastapi.testclient import TestClient

    from namma_agent.core.providers.base import LLMResponse, ToolCall
    from namma_agent.server.api import create_app
    from namma_agent.tests.test_server import _service
    pub, sign = _phone_key()
    signer.register("phone-1", pub, "Redmi")
    for signed in (False, True):
        calls = []
        reg = _money_registry(calls)
        app = create_app(_service([LLMResponse(tool_calls=[ToolCall(id="t1", name="pay_merchant",
                                                                     args={"merchant": "amazon.in", "amount": 1.0})]),
                                   LLMResponse(content="Done.")], registry=reg))
        seen = []
        with TestClient(app).websocket_connect("/ws") as ws:
            ws.send_json({"type": "user_input", "text": "pay amazon one rupee"})
            while True:
                msg = ws.receive_json()
                if msg["type"] == "approval_request":
                    seen.append(msg)
                    ch = msg["challenge"]
                    ws.send_json({"type": "approval_response", "id": msg["id"], "approved": True,
                                  **({"nonce": ch["nonce"], "signature": sign(ch["message"])} if signed else {})})
                if msg["type"] == "turn_result":
                    break
        assert seen and seen[0]["signed"] is True and seen[0]["challenge"]["nonce"]
        assert calls == ([{"merchant": "amazon.in", "amount": 1.0}] if signed else [])


def test_the_otp_before_its_keyword_is_read_not_the_masked_card_digits():
    """Found live (2026-12-15): "<code> is your OTP … on card XX4242" read 4242."""
    from namma_agent.core.sealed_otp import Payment, read_otp
    now = time.time()
    pay = Payment(merchant="amazon.in", amount=499.0, last4="4242", opened_at=now)
    msg = [{"from": "HDFCBK", "ts": now + 1, "text": "382910 is your OTP for INR 499.00 at AMAZON on card XX4242"}]
    assert read_otp(msg, pay) == "382910"
    msg = [{"from": "HDFCBK", "ts": now + 1, "text": "OTP for txn of Rs 499.00 on card ending 4242 is 771204. Do not share."}]
    assert read_otp(msg, pay) == "771204"


def test_an_open_approval_reaches_a_phone_that_connects_later(money, gate, signer):
    """Found on the owner's phone (2026-12-15): the phone was asleep when a payment
    asked; a socket that connects while the card waits now gets it too."""
    from fastapi.testclient import TestClient

    from namma_agent.core.providers.base import LLMResponse, ToolCall
    from namma_agent.server.api import create_app
    from namma_agent.tests.test_server import _service
    pub, _sign = _phone_key()
    signer.register("phone-1", pub, "Redmi")
    calls = []
    app = create_app(_service([LLMResponse(tool_calls=[ToolCall(id="t1", name="pay_merchant",
                                                                 args={"merchant": "amazon.in", "amount": 1.0})]),
                               LLMResponse(content="Done.")], registry=_money_registry(calls)))
    client = TestClient(app)
    with client.websocket_connect("/ws") as desk:
        desk.send_json({"type": "user_input", "text": "pay amazon one rupee"})
        while desk.receive_json()["type"] != "approval_request":
            pass
        with client.websocket_connect("/ws") as phone:
            phone.send_json({"type": "resume"})
            got = None
            while got is None:
                m = phone.receive_json()
                if m["type"] == "approval_request":
                    got = m
            assert got["signed"] is True and got["challenge"]["nonce"]
            phone.send_json({"type": "approval_response", "id": got["id"], "approved": False})
        while desk.receive_json()["type"] != "turn_result":
            pass
    assert calls == []
