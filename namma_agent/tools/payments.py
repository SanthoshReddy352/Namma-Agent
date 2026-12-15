"""Payments on the server (Phase 23.3 / 23.5): UPI payment cards, the ledger, and
matching bank messages to payments.

D-5: nothing here moves money. ``prepare_payment`` makes a ``upi://pay`` link and a QR
code; the user pays it in their own UPI app with their PIN (scan the QR on the
desktop, or tap Pay on the phone). The ledger records the card; the outcome comes
from the UPI app's result, a bank SMS or alert mail, or the user's word.
"""
from __future__ import annotations

import json

from namma_agent.core.money import (MoneyError, fmt, get_money, new_ref, parse_bank_message,
                                    parse_upi_link, payee_address, upi_uri)
from namma_agent.core.tools import ToolRegistry, ToolResult


def _amount(args: dict) -> float:
    try:
        return round(float(args.get("amount") or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _ask_above(args: dict) -> str:
    """Phase 23.5 "always ask above": a big payment is confirmed before its card is made."""
    caps = get_money().caps()
    amount = _amount(args)
    if not amount and args.get("upi_link"):
        try:
            amount = float(parse_upi_link(str(args["upi_link"])).get("am") or 0)
        except MoneyError:
            amount = 0.0
    if caps.ask_above > 0 and amount > caps.ask_above:
        return (f"₹{fmt(amount)} is above your \"always ask above\" amount of ₹{fmt(caps.ask_above)}; "
                "confirm before the payment card is made.")
    return ""


def _upi_payment(args: dict) -> ToolResult:
    m = get_money()
    name, note, mc = str(args.get("name") or "").strip(), str(args.get("note") or "").strip(), ""
    amount = _amount(args)
    try:
        if args.get("upi_link"):
            link = parse_upi_link(str(args["upi_link"]))
            pa, mc = link["pa"], link.get("mc", "")
            name = name or link.get("pn", "")
            note = note or link.get("tn", "")
            amount = amount or float(link.get("am") or 0)
        else:
            pa = payee_address(str(args.get("upi_id") or ""), str(args.get("account") or ""),
                               str(args.get("ifsc") or ""))
        if amount <= 0:
            raise MoneyError("Say how much to pay.")
        why = m.refuse(amount, pa)
        if why:
            return ToolResult(ok=False, content="", error=f"Not allowed by the spending caps: {why}")
        ref = new_ref()
        uri = upi_uri(pa, name, amount, note, ref, mc)
    except MoneyError as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    payee = name or pa.split("@")[0]
    row = m.add("upi", pa, amount, "INR", payee_name=payee, vpa=pa, note=note[:50], ref=ref)
    card = {"id": row["id"], "payee": payee, "vpa": pa, "amount": amount, "currency": "INR",
            "note": row["note"], "uri": uri}
    fence = "```payment\n" + json.dumps(card, ensure_ascii=False) + "\n```"
    return ToolResult(ok=True, content=(
        f"A payment card for ₹{fmt(amount)} to {payee} ({pa}) is shown in the chat with a QR code. "
        "Nothing is paid yet: the user scans it (or taps Pay on their phone) and pays in their own "
        "UPI app with their PIN. Don't say it's paid, and don't repeat the card's details."),
        data={"inline": fence, "payment_id": row["id"]})


def _spending_summary(_args: dict) -> ToolResult:
    m = get_money()
    ov = m.overview()
    caps = ov["caps"]
    left = (f" (₹{fmt(ov['left'])} left of ₹{fmt(caps['monthly'])})" if ov["left"] is not None
            else " (no monthly budget set)")
    lines = [f"- {r.get('payee_name') or r['payee']} ₹{fmt(r['amount'])} · {r['status']}"
             + (f" · {r['note']}" if r.get("note") else "") for r in ov["ledger"][:20]]
    return ToolResult(ok=True, content=(
        f"This month: ₹{fmt(ov['month_spent'])} paid{left}. Per-payment cap: "
        + (f"₹{fmt(caps['per_payment'])}" if caps["per_payment"] else "none") + ".\n"
        + ("\n".join(lines) or "No payments yet.")), data=ov)


def _payment_check(args: dict) -> ToolResult:
    """Match bank messages to waiting payments: a pasted SMS, or recent bank mail."""
    m = get_money()
    texts = [str(args["message"])] if args.get("message") else []
    if not texts:
        try:
            from namma_agent.core.connectors import google
            mails, _ = google.recent_mail(days=3, limit=25)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(ok=False, content="", error=(
                f"Couldn't read recent mail ({exc}). Paste the bank's SMS as `message` instead."))
        texts = [f"{x.get('subject', '')} {x.get('text', '')}" for x in mails if not x.get("sent")]
    matched = []
    for t in texts:
        outcome = parse_bank_message(t)
        if outcome:
            row = m.reconcile(outcome)
            if row:
                matched.append(row)
    if not matched:
        return ToolResult(ok=True, content="No bank message matched a waiting payment.", data=[])
    return ToolResult(ok=True, content="\n".join(
        f"- ₹{fmt(r['amount'])} to {r.get('payee_name') or r['payee']}: {r['status']}"
        + (f" (bank ref {r['bank_ref']})" if r.get("bank_ref") else "") for r in matched), data=matched)


def register(registry: ToolRegistry) -> None:
    pay = registry.register(
        "prepare_payment",
        "Prepare a UPI payment: shows a payment card with a QR code and a Pay link. The USER pays "
        "it in their own UPI app with their UPI PIN — you never pay and never see the PIN. Pay to a "
        "UPI ID (name@bank), a bank account + IFSC, or a bill's UPI link/QR text (upi://pay?…). "
        "Checked against the user's spending caps.",
        {"type": "object", "properties": {
            "upi_id": {"type": "string", "description": "the payee's UPI ID, e.g. ravi@okaxis"},
            "account": {"type": "string", "description": "bank account number (with ifsc), instead of a UPI ID"},
            "ifsc": {"type": "string", "description": "the account's IFSC, e.g. HDFC0001234"},
            "upi_link": {"type": "string", "description": "a bill's upi://pay?… link (from its QR code)"},
            "amount": {"type": "number", "description": "rupees"},
            "name": {"type": "string", "description": "the payee's name"},
            "note": {"type": "string", "description": "a short note for the payee"}}},
        _upi_payment)
    pay.ask_if = _ask_above
    registry.register(
        "spending_summary",
        "This month's payments from the ledger, the spending caps and what's left.",
        {"type": "object", "properties": {}}, _spending_summary)
    registry.register(
        "payment_check",
        "Check whether waiting payments went through: matches a bank SMS (pass it as message) or "
        "the last 3 days of bank alert mail to the ledger.",
        {"type": "object", "properties": {"message": {"type": "string"}}}, _payment_check)
