"""The sealed OTP reader for card checkout (Phase 23.4).

A bank's 3-D Secure / payment OTP reaches the card fill step without passing
through the model, the transcript or the logs. This module is the reader: a pure
function with **no network access and no tools** — the caller hands it the recent
messages (bank SMS seen on the phone, bank alert mail from the linked mailbox) and
it returns only the digits, or raises :class:`SealedOtpError` saying why (never
with the code in it).

Rules, all deterministic (no model):
* only a message that arrived in the window this payment opened (from just before
  the OTP page appeared, for a few minutes);
* only from the card's bank: the message names the card's last four digits, or its
  sender is one the user listed for that card;
* the newest such message wins;
* when the message names an amount or a merchant, they must be the approved ones —
  an OTP for a different payment stops the checkout;
* the code is 4 to 8 digits next to an OTP keyword.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional


class SealedOtpError(RuntimeError):
    """No usable code. The message says why; it never contains a code."""


_KEYWORD = re.compile(r"(otp|one[\s-]*time\s*(password|pass\s*code|code|pin)|verification code|"
                      r"secure code|passcode|3d\s*secure|authentication code)", re.I)
_DIGITS = re.compile(r"(?<![\d.,])(\d{4,8})(?![\d,]|\.\d)")   # a code may end a sentence
_AMOUNT = re.compile(r"(?:rs\.?|inr|₹|usd|\$|eur|€)\s*([0-9][0-9,]*(?:\.\d{1,2})?)", re.I)
_MERCHANT = re.compile(r"\b(?:at|to|for|on)\s+([A-Za-z][A-Za-z0-9 .&'*-]{1,40}?)"
                       r"(?=\s+(?:on|is|of|for|with|using|valid|via|from|card)\b|[.,;]|$)", re.I)


@dataclass
class Payment:
    """The approved payment the OTP must belong to."""
    merchant: str           # registrable domain, e.g. amazon.in
    amount: float
    last4: str
    opened_at: float        # when this payment's OTP window opened (unix seconds)
    window_s: float = 300.0
    senders: tuple = ()     # extra bank senders the user named for this card


def _brand(merchant: str) -> str:
    return (merchant or "").lower().split(".")[0]


def _code(text: str, last4: str = "") -> Optional[str]:
    """The digits next to an OTP keyword (the closest candidate after the keyword,
    else before it). A masked card number ("XX4242", "ending 4242") or the card's
    last four digits are never the code."""
    def ok(m: re.Match) -> bool:
        lead = text[max(0, m.start(1) - 8):m.start(1)].lower()
        return m.group(1) != last4 and not re.search(r"(x|\*|ending( in)?\s*|no\.?\s*)$", lead)

    for kw in _KEYWORD.finditer(text):
        after = [m for m in _DIGITS.finditer(text, kw.end(), min(len(text), kw.end() + 60)) if ok(m)]
        if after:
            return after[0].group(1)
        start = max(0, kw.start() - 40)
        before = [m for m in _DIGITS.finditer(text, start, kw.start()) if ok(m)]
        if before:
            return before[-1].group(1)
    return None


def _amounts(text: str) -> list[float]:
    out = []
    for m in _AMOUNT.finditer(text):
        try:
            out.append(float(m.group(1).replace(",", "")))
        except ValueError:
            continue
    return out


def read_otp(messages: Iterable[dict], payment: Payment) -> str:
    """The OTP digits for ``payment`` from ``messages`` (each ``{"from", "text", "ts"}``)."""
    candidates = []
    for m in messages:
        try:
            ts = float(m.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if not (payment.opened_at - 30 <= ts <= payment.opened_at + payment.window_s):
            continue
        text = " ".join(str(m.get("text") or "").split())
        sender = str(m.get("from") or "").lower()
        from_bank = (payment.last4 and re.search(rf"(?<!\d){re.escape(payment.last4)}(?!\d)", text)) \
            or any(s and s.lower() in sender for s in payment.senders)
        if not from_bank or not _KEYWORD.search(text):
            continue
        candidates.append((ts, text))
    if not candidates:
        raise SealedOtpError("No OTP from the card's bank arrived for this payment yet.")
    ts, text = max(candidates)
    amounts = _amounts(text)
    if amounts and not any(abs(a - payment.amount) < 0.005 for a in amounts):
        raise SealedOtpError("The newest bank OTP is for a different amount; stopped.")
    named = [n.strip().lower() for n in _MERCHANT.findall(text)]
    brand = _brand(payment.merchant)
    shops = [n for n in named if not re.search(r"\b(card|account|a/c|xx|ending)\b", n)
             and not re.fullmatch(r"(txn|transaction|payment|purchase|online|your\b.*|the\b.*|a|an|use|login)", n)
             and not _AMOUNT.search(n) and not re.fullmatch(r"[\d\s/:-]+", n)]
    if shops and brand and not any(brand in n.replace(" ", "") for n in shops):
        raise SealedOtpError("The newest bank OTP names a different merchant; stopped.")
    code = _code(text, payment.last4 or "")
    if not code or (payment.last4 and code == payment.last4):
        raise SealedOtpError("The bank's message has no readable OTP.")
    return code
