"""``card_checkout`` (Phase 23.4): pay at the open checkout page with a saved card.

The flow and every safeguard live in core/checkout.py; this module wires it to the
agent's browser, the CVC prompt, the bank messages and the capability check. The
tool is destructive (approval gate), a money tool (fingerprint-signed approval on
the paired phone mints its single-use token; core/signed_gate.py) and risky.
"""
from __future__ import annotations

import time
from typing import Optional

from namma_agent.core.capabilities import Request
from namma_agent.core.tools import ToolRegistry, ToolResult


def _approved(args: dict):
    from namma_agent.core.checkout import Approved, CheckoutError
    try:
        amount = round(float(args.get("amount") or 0), 2)
    except (TypeError, ValueError) as exc:
        raise CheckoutError("amount must be a number") from exc
    merchant = str(args.get("merchant") or "").strip().lower()
    merchant = merchant.removeprefix("https://").removeprefix("http://").split("/")[0].removeprefix("www.")
    if not merchant or amount <= 0:
        raise CheckoutError("give the merchant's site and the amount shown on its checkout page")
    return Approved(merchant=merchant, amount=amount,
                    currency=str(args.get("currency") or "INR").strip().upper(),
                    card=str(args.get("card") or "").strip(), recurring=bool(args.get("recurring")),
                    items=[str(i)[:80] for i in (args.get("items") or [])][:10])


def _money(args: dict) -> Request:
    ap = _approved(args)
    return Request(tool="card_checkout", merchant=ap.merchant, amount=ap.amount, currency=ap.currency)


def _controller():
    from namma_agent.tools import browser
    with browser._controller_lock:          # noqa: SLF001 — never starts a browser here
        return browser._controller          # noqa: SLF001


def _preview(args: dict) -> Optional[dict]:
    """What the approval card shows: the merchant, items, the amount and currency READ
    FROM THE PAGE (not the model's number), the card, and any mismatch."""
    from namma_agent.core.checkout import BrowserCheckoutPage, CheckoutError, registrable
    try:
        ap = _approved(args)
    except CheckoutError:
        return None
    out = {"kind": "checkout", "merchant": ap.merchant, "card": ap.card, "items": ap.items,
           "amount": ap.amount, "currency": ap.currency, "recurring": ap.recurring}
    from namma_agent.core.vault import get_vault
    meta = next((e for e in get_vault().list() if e.get("handle") == ap.card), None)
    if meta:
        out["card_label"] = f"card ••{meta.get('last4', '')}"
    ctrl = _controller()
    if ctrl is None or not ctrl.running():
        out["warning"] = "No checkout page is open in the agent's browser."
        return out
    page = BrowserCheckoutPage(ctrl)
    try:
        url = page.url()
        amount, currency = page.total()
    except Exception as exc:  # noqa: BLE001
        out["warning"] = f"Couldn't read the checkout page: {exc}"
        return out
    out.update(page_url=url, page_site=registrable(url), page_amount=amount, page_currency=currency)
    if amount is None:
        out["warning"] = "Couldn't read the payable amount on the page."
    elif abs(float(amount) - ap.amount) >= 0.005 or (currency and currency != ap.currency):
        out["warning"] = (f"The page shows {currency or '?'} {amount:.2f}, not the {ap.currency} "
                          f"{ap.amount:.2f} asked for — deny this.")
    return out


def _bank_messages(since: float) -> list:
    """Recent bank messages for the sealed OTP reader: SMS on the paired phone, then
    the linked mailbox. Returned only to core/sealed_otp.py, never to the model."""
    out: list = []
    try:
        from namma_agent.core.phone_bridge import active_bridge
        bridge = active_bridge()
        if bridge is not None and bridge.connected:
            import json
            raw = bridge.call_internal("sealed_sms", {"since": since})
            for m in (json.loads(raw) if isinstance(raw, str) and raw.startswith("[") else []):
                out.append({"from": str(m.get("from") or ""), "text": str(m.get("text") or ""),
                            "ts": float(m.get("ts") or 0)})
    except Exception:  # noqa: BLE001 — try mail too
        pass
    try:
        import email.utils
        from namma_agent.core.connectors import google
        mails, _ = google.recent_mail(days=1, limit=10)
        for x in mails:
            if x.get("sent"):
                continue
            try:
                ts = email.utils.parsedate_to_datetime(x.get("date") or "").timestamp()
            except (TypeError, ValueError):
                continue
            if ts >= since:
                out.append({"from": x.get("from", ""), "text": f"{x.get('subject', '')} {x.get('text', '')}",
                            "ts": ts})
    except Exception:  # noqa: BLE001
        pass
    return out


def cvc_key(session_id: str, ap) -> str:
    """Where the approval card's CVC waits for this checkout: this chat, shop, amount, card."""
    return f"{session_id or ''}|{ap.merchant}|{ap.amount:.2f}|{ap.currency}|{ap.card}"


def _card_checkout(args: dict) -> ToolResult:
    from namma_agent.core.checkout import BrowserCheckoutPage, CheckoutError, run, take_cvc
    from namma_agent.core.interactive import emit_event, get_askpass, get_current_session
    from namma_agent.core.money import get_money
    from namma_agent.core.vault import get_vault
    try:
        ap = _approved(args)
    except CheckoutError as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    ctrl = _controller()
    if ctrl is None or not ctrl.running():
        return ToolResult(ok=False, content="", error="Open the merchant's checkout page in the agent's "
                          "browser first (browser_goto), then call card_checkout.")
    sid = get_current_session() or ""
    # Nod-style: the code was typed in the approval card, next to the amount and shop.
    typed = take_cvc(cvc_key(sid, ap))
    ask = get_askpass()
    if typed is None and ask is None:
        return ToolResult(ok=False, content="", error="Card checkout needs the user here to type the card's "
                          "security code; nobody is at the app right now.")

    def ask_cvc(prompt: str):
        nonlocal typed
        if typed is not None:
            code, typed = typed, None
            return code
        return ask(prompt) if ask is not None else None

    def step(name: str, text: str) -> None:
        emit_event("checkout_status", {"session_id": sid, "step": name, "text": text,
                                       "merchant": ap.merchant, "amount": ap.amount, "currency": ap.currency})

    notes: list[str] = []
    try:
        row = run(BrowserCheckoutPage(ctrl), ap, money=get_money(), vault=get_vault(), ask_cvc=ask_cvc,
                  bank_messages=_bank_messages, pay_button=str(args.get("pay_button") or ""),
                  notify=notes.append, session_id=sid, step=step, otp_wait_s=300.0)
    except CheckoutError as exc:
        step("stopped", str(exc))
        return ToolResult(ok=False, content="", error=f"Card checkout stopped: {exc}")
    finally:
        typed = None
    status = "paid" if row["status"] == "paid" else "submitted, not confirmed"
    return ToolResult(ok=True, content=(
        f"Card checkout at {ap.merchant}: {ap.currency} {ap.amount:.2f} {status}"
        + (f", order {row.get('order_id')}" if row.get("order_id") else "") + ". "
        + " ".join(notes[-1:])), data={"payment_id": row["id"], "status": row["status"],
                                       "order_id": row.get("order_id", "")})


def _open_url(params: dict) -> dict:
    import webbrowser
    ok = webbrowser.open(str(params.get("url") or ""))
    return {"ok": bool(ok), "message": "Opened the merchant's cancel page; finish the cancellation there."}


def register(registry: ToolRegistry) -> None:
    from namma_agent.core import undo
    undo.undoer("open_url", _open_url)
    tool = registry.register(
        "card_checkout",
        "Pay at the checkout page open in the agent's browser with a saved card (vault://…/card). "
        "Only where a card is the only way to pay, and only when the user turned card checkout on. "
        "Give the merchant's site, the card handle, and the exact amount and currency shown on the "
        "page. The user types the card's security code in the approval card and approves with a "
        "fingerprint on their phone; the app fills the card, checks the amount again, hands the "
        "bank's page to the user (or reads the bank's OTP itself) and records the order. You never "
        "see the card, the code or the OTP. Never ask the user for the code in chat.",
        {"type": "object", "properties": {
            "merchant": {"type": "string", "description": "the site, e.g. amazon.in"},
            "card": {"type": "string", "description": "the card's vault handle, from vault_list"},
            "amount": {"type": "number", "description": "the payable total shown on the page"},
            "currency": {"type": "string", "description": "e.g. INR"},
            "items": {"type": "array", "items": {"type": "string"}, "description": "what is being bought"},
            "recurring": {"type": "boolean", "description": "true only if the user asked for a subscription"},
            "pay_button": {"type": "string", "description": "the pay button's text or selector, if unusual"}},
         "required": ["merchant", "card", "amount", "currency"]},
        _card_checkout, destructive=True)
    tool.money = _money
    tool.risky = True
    tool.preview = _preview
    tool.gate_context = lambda: (_controller().current_url() if _controller() else "")
