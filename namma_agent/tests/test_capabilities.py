"""Phase 23.1 / 23.2: capability tokens and fingerprint-signed approvals (server side)."""
from __future__ import annotations

import base64

import pytest

from namma_agent.core.approval_signing import ApprovalSigner, action_hash, canonical
from namma_agent.core.capabilities import (
    CapabilityError,
    CapabilityGate,
    Request,
    Token,
    attenuate,
    caveat,
    payment_token,
)


class Clock:
    def __init__(self, t: float = 1_765_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


# ── capability tokens (23.2) ────────────────────────────────────────────────

def _gate(clock=None, path=None):
    return CapabilityGate(path, key=b"k" * 32, clock=clock or Clock())


def test_a_minted_token_allows_exactly_what_it_names():
    gate = _gate()
    tok = gate.mint(caveat("tool", "card_checkout"), caveat("merchant", "Shop.example"), caveat("max_amount", 1500),
                    caveat("currency", "inr"))
    raw = tok.serialize()
    assert raw.startswith("cap1.")
    ok = gate.check(raw, Request("card_checkout", merchant="pay.shop.example", amount=1499.995, currency="INR"))
    assert ok.ok, ok.reason
    for req, why in [
        (Request("upi_pay", merchant="shop.example", amount=10, currency="INR"), "not upi_pay"),
        (Request("card_checkout", merchant="evilshop.example", amount=10, currency="INR"), "not evilshop"),
        (Request("card_checkout", merchant="shop.example.evil.com", amount=10, currency="INR"), "not shop.example.evil"),
        (Request("card_checkout", merchant="shop.example", amount=1500.01, currency="INR"), "over the approved"),
        (Request("card_checkout", merchant="shop.example", amount=None, currency="INR"), "over the approved"),
        (Request("card_checkout", merchant="shop.example", amount=10, currency="USD"), "not USD"),
    ]:
        d = gate.check(raw, req)
        assert not d.ok and why in d.reason, (req, d.reason)


def test_no_token_means_no_side_effect():
    d = _gate().check(None, Request("card_checkout"))
    assert not d.ok and "approval" in d.reason
    assert not _gate().check("cap1.garbage", Request("x")).ok
    assert not _gate().check("not-a-token", Request("x")).ok


def test_attenuation_narrows_and_the_holder_needs_no_root_key():
    gate = _gate()
    tok = gate.mint(caveat("tool", "gmail_send"), caveat("recipients", ["a@x.com", "b@x.com", "c@x.com"]))
    sub = attenuate(tok.serialize(), caveat("recipients", ["A@x.com"]), caveat("uses", 2))
    assert gate.check(sub, Request("gmail_send", recipients=["a@x.com"])).ok
    d = gate.check(sub, Request("gmail_send", recipients=["a@x.com", "b@x.com"]))
    assert not d.ok and "b@x.com" in d.reason
    # the parent still allows what it allowed
    assert gate.check(tok, Request("gmail_send", recipients=["b@x.com", "c@x.com"])).ok


def test_widening_is_refused_and_tampering_breaks_the_chain():
    gate = _gate()
    tok = gate.mint(caveat("tool", "upi_pay"), caveat("max_amount", 500), caveat("merchant", "shop.example"))
    for loose in (caveat("max_amount", 5000), caveat("merchant", "example"), caveat("tool", "gmail_send")):
        with pytest.raises(CapabilityError, match="widen"):
            attenuate(tok, loose)
    # dropping a caveat, or editing one, invalidates the signature
    dropped = Token(tok.id, tuple(c for c in tok.caveats if not c.startswith("max_amount")), tok.sig)
    edited = Token(tok.id, tuple(c.replace("500.00", "50000.00") for c in tok.caveats), tok.sig)
    for t in (dropped, edited):
        d = gate.check(t, Request("upi_pay", merchant="shop.example", amount=4000))
        assert not d.ok and "altered" in d.reason
    # a token from another gate (another root key) is refused
    other = CapabilityGate(key=b"z" * 32).mint(caveat("tool", "upi_pay"))
    assert not gate.check(other, Request("upi_pay")).ok


def test_expiry_and_use_count():
    clock = Clock()
    gate = _gate(clock)
    tok = payment_token(gate, tool="card_checkout", merchant="shop.example", amount=99, currency="INR",
                        ttl_s=60, now=clock.t)
    req = Request("card_checkout", merchant="shop.example", amount=99, currency="INR")
    assert gate.check(tok, req, consume=False).ok          # a dry check doesn't spend it
    assert gate.check(tok, req).ok
    d = gate.check(tok, req)
    assert not d.ok and "already used" in d.reason         # single use
    tok2 = payment_token(gate, tool="card_checkout", merchant="shop.example", amount=99, currency="INR",
                         ttl_s=60, now=clock.t)
    clock.t += 61
    d = gate.check(tok2, req)
    assert not d.ok and "expired" in d.reason


def test_use_counts_and_the_root_key_survive_a_restart(tmp_path):
    gate = CapabilityGate(tmp_path, clock=Clock())
    tok = gate.mint(caveat("tool", "upi_pay"), caveat("uses", 1)).serialize()
    assert gate.check(tok, Request("upi_pay")).ok
    gate.close()
    again = CapabilityGate(tmp_path, clock=Clock())
    assert not again.check(tok, Request("upi_pay")).ok      # same key, the use is remembered
    assert (tmp_path / "capability.key").stat().st_size == 32


def test_the_audit_line_names_the_token_by_fingerprint_only():
    gate = _gate()
    tok = gate.mint(caveat("tool", "upi_pay"))
    req = Request("upi_pay", merchant="", amount=12.0, currency="INR")
    d = gate.check(tok, req)
    line = d.audit(req)
    assert line["capability"] == tok.fingerprint and len(tok.fingerprint) == 12
    assert tok.serialize() not in repr(line) and base64.urlsafe_b64encode(tok.sig).decode()[:20] not in repr(line)


def test_caveats_are_validated():
    with pytest.raises(CapabilityError):
        caveat("colour", "red")
    with pytest.raises(CapabilityError):
        _gate().mint(caveat("max_amount", 5))               # must name its tool
    with pytest.raises(CapabilityError):
        Token.parse("cap1." + base64.urlsafe_b64encode(b'{"v":1,"id":"x","c":["max_amount > 5"],"s":""}').decode())


# ── signed approvals (23.1) ─────────────────────────────────────────────────

ec = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ec")
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402


def _phone():
    key = ec.generate_private_key(ec.SECP256R1())
    pub = base64.b64encode(key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
    return key, pub


def _sign(key, msg: str) -> str:
    return base64.b64encode(key.sign(msg.encode(), ec.ECDSA(hashes.SHA256()))).decode()


ACTION = {"tool": "upi_pay", "args": {"upi_id": "ravi@okaxis", "amount": 450.5, "note": "Dinner – ₹"}}


def test_the_action_hash_matches_the_phone():
    # The same vector is asserted in the Android test (Phase23Test.theActionHashMatchesTheServer).
    assert canonical(ACTION) == '{"args":{"amount":450.5,"note":"Dinner – ₹","upi_id":"ravi@okaxis"},"tool":"upi_pay"}'
    assert action_hash(ACTION) == "49f230c0f05d03d5a058fdb2b2603bf56fbe0df395a55c722777c153e8896a8c"


def test_a_valid_signature_approves_once():
    key, pub = _phone()
    s = ApprovalSigner(clock=Clock())
    assert s.register("phone-1", pub, "Redmi")["ok"]
    ch = s.challenge(ACTION)
    v = s.verify(ch["nonce"], ACTION, _sign(key, ch["message"]))
    assert v.ok and v.device_id == "phone-1"
    replay = s.verify(ch["nonce"], ACTION, _sign(key, ch["message"]))
    assert not replay.ok and "replayed" in replay.reason


def test_wrong_key_tampered_action_expiry_and_revocation():
    clock = Clock()
    key, pub = _phone()
    stranger, _ = _phone()
    s = ApprovalSigner(clock=clock)
    s.register("phone-1", pub)
    ch = s.challenge(ACTION)
    assert "registered phone key" in s.verify(ch["nonce"], ACTION, _sign(stranger, ch["message"])).reason
    tampered = {"tool": "upi_pay", "args": {**ACTION["args"], "upi_id": "mallory@ybl"}}
    assert "changed" in s.verify(ch["nonce"], tampered, _sign(key, ch["message"])).reason
    assert "registered phone key" in s.verify(ch["nonce"], ACTION, "bm90IGEgc2ln").reason
    assert s.verify(ch["nonce"], ACTION, _sign(key, ch["message"])).ok   # the failures didn't spend it
    late = s.challenge(ACTION)
    clock.t += 301
    assert "expired" in s.verify(late["nonce"], ACTION, _sign(key, late["message"])).reason
    fresh = s.challenge(ACTION)
    s.revoke("phone-1")
    assert "No phone approval key" in s.verify(fresh["nonce"], ACTION, _sign(key, fresh["message"])).reason
    assert "Unknown" in s.verify("nope", ACTION, _sign(key, "x")).reason


def test_only_p256_public_keys_register(tmp_path):
    s = ApprovalSigner(tmp_path / "approvals.db")
    assert not s.register("p", "aGVsbG8=")["ok"]
    k384 = ec.generate_private_key(ec.SECP384R1()).public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    assert "P-256" in s.register("p", base64.b64encode(k384).decode())["error"]
    _, pub = _phone()
    assert s.register("p", pub)["ok"] and s.has_key()
    s.close()
    assert ApprovalSigner(tmp_path / "approvals.db").keys()[0]["device_id"] == "p"
