"""Guarded card checkout (Phase 23.4, D-5): only for sites where a card is the only
way to pay, opt-in per card and per merchant, and every step below in code.

The model navigates to the checkout page with the browser tools and calls
``card_checkout`` with the merchant, the card's vault handle and the amount it read.
From there this module runs the payment without the model:

1. **Preconditions** — card checkout switched on, this card opted in, the merchant
   on the allowlist and bound to the card in the vault, not a banking / wallet /
   crypto / trading site, inside the spending caps.
2. **The approval** happened before the call: a fingerprint on the phone over this
   exact call minted a single-use capability token for this merchant and amount
   (the executor already checked it; core/signed_gate.py).
3. **Amount check** — the payable amount and currency are read from the page in
   code and must equal the approved ones; the page's domain must be the merchant's.
4. No new card is saved on the site; a subscription or recurring charge stops the
   checkout unless the approval said so.
5. **CVC** — the user types it (desktop dialog or phone secure field); it goes
   straight into the field and is never stored, logged or returned.
6. Card number, expiry and name come from the vault, filled in the top frame (or
   a payment provider's frame on the allowlist).
7. Submit; the amount is read once more right before.
8. **OTP** — the sealed reader (core/sealed_otp.py) picks the bank's code from the
   messages of this payment's window and passes only digits to the fill step.
9. **After** — the order id and receipt land in the ledger, the user is told, and
   the merchant's cancel / refund link is registered as the Undo (23.6).

A page is driven through :class:`CheckoutPage`, so the flow is tested with a fake
page; :class:`BrowserCheckoutPage` is the Playwright one.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional, Protocol
from urllib.parse import urlparse

from namma_agent.core.logger import logger

#: Payment providers whose card fields live in their own iframe.
PROVIDER_FRAMES = ("stripe.com", "razorpay.com", "braintreegateway.com", "adyen.com",
                   "checkout.com", "juspay.in", "cashfree.com", "payu.in", "ccavenue.com",
                   "billdesk.com", "paypal.com")
#: Sites card checkout never runs on (D-5 / 17.3's hard-blocked kinds).
_BLOCKED = re.compile(r"(bank|netbanking|wallet|crypto|coin|bitcoin|forex|trading|broker|demat|"
                      r"invest|mutualfund|zerodha|groww|upstox|binance|wazirx|paytm|phonepe|"
                      r"mobikwik|freecharge|paypal|skrill|remitly|westernunion|wise\.com|moneygram)",
                      re.I)
_RECURRING = re.compile(r"\b(subscri(be|ption)|auto[- ]?renew(al|s)?|recurring|billed (monthly|yearly|"
                        r"annually|every)|per month|/\s?mo(nth)?\b|every month|standing instruction|"
                        r"e-?mandate|autopay)\b", re.I)
_TEST_HOSTS = ("localhost", "127.0.0.1")


class CheckoutError(RuntimeError):
    """Stopped; the message says why (never a card number, CVC or OTP)."""


# ── the CVC typed in the approval card (Nod-style) ────────────────────────────
# The user types the security code in the same card that shows the amount, shop and
# card, then approves with the fingerprint. The code waits here — in memory only,
# for one payment, a few minutes at most — until the checkout takes it. Never
# logged, stored or returned.
_CVC_TTL_S = 600.0
_cvc_lock = threading.Lock()
_cvcs: dict[str, tuple[str, float]] = {}


def stash_cvc(key: str, cvc: str, *, now: Optional[float] = None) -> bool:
    cvc = str(cvc or "").strip()
    if not key or not re.fullmatch(r"\d{3,4}", cvc):
        return False
    with _cvc_lock:
        _cvcs[key] = (cvc, (now if now is not None else time.time()) + _CVC_TTL_S)
    return True


def take_cvc(key: str, *, now: Optional[float] = None) -> Optional[str]:
    """The stashed code, once (None when there is none or it's too old)."""
    with _cvc_lock:
        item = _cvcs.pop(key or "", None)
    if item is None or item[1] < (now if now is not None else time.time()):
        return None
    return item[0]


def drop_cvc(key: str) -> None:
    with _cvc_lock:
        _cvcs.pop(key or "", None)


#: The steps a checkout goes through, as the apps show them.
STEPS = ("read", "approve", "fill", "cvc", "pay", "bank", "confirm")


class CheckoutPage(Protocol):
    def url(self) -> str: ...
    def total(self) -> tuple[Optional[float], str]: ...
    def text(self) -> str: ...
    def fill_card(self, part: str, value: str, frames: tuple) -> bool: ...
    def unsave_card(self) -> int: ...
    def submit(self, button: str) -> None: ...
    def otp_needed(self) -> bool: ...
    def fill_otp(self, code: str) -> None: ...
    def order(self) -> dict: ...


@dataclass
class Approved:
    merchant: str          # registrable domain
    amount: float
    currency: str
    card: str              # vault handle
    recurring: bool = False
    items: list = field(default_factory=list)


def registrable(url_or_host: str) -> str:
    from namma_agent.core.policy import registrable_domain
    host = urlparse(url_or_host).hostname if "://" in url_or_host else url_or_host
    return registrable_domain((host or "").lower())


def is_test_host(url: str) -> bool:
    """A page on this machine (the test checkout); only these may be plain http."""
    return (urlparse(url).hostname or "") in _TEST_HOSTS


def blocked_merchant(domain: str) -> bool:
    return bool(_BLOCKED.search(domain or ""))


def preconditions(ap: Approved, page_url: str, *, money, vault) -> None:
    """Every rule that must hold before anything is filled (raises CheckoutError)."""
    caps = money.caps()
    merchant = ap.merchant.lower()
    if not caps.card_checkout_on:
        raise CheckoutError("Card checkout is switched off (Settings → Spending).")
    if blocked_merchant(merchant):
        raise CheckoutError(f"Card checkout never runs on banking, wallet, crypto or trading sites ({merchant}).")
    if ap.card not in caps.cards:
        raise CheckoutError(f"The card {ap.card} isn't turned on for card checkout (Settings → Spending).")
    if merchant not in caps.card_merchants:
        raise CheckoutError(f"{merchant} isn't on the card-checkout merchant list (Settings → Spending).")
    meta = next((e for e in vault.list() if e.get("handle") == ap.card), None)
    if meta is None or meta.get("type") != "card":
        raise CheckoutError(f"No card {ap.card} in the vault.")
    if merchant not in [d.lower() for d in meta.get("domains") or []] and not is_test_host(page_url):
        raise CheckoutError(f"The card {ap.card} isn't allowed on {merchant} (Vault → the card's sites).")
    host_ok = registrable(page_url) == merchant or (is_test_host(page_url) and merchant in _TEST_HOSTS)
    if not host_ok:
        raise CheckoutError(f"The open page ({urlparse(page_url).hostname}) isn't {merchant}; stopped.")
    if not page_url.startswith("https://") and not is_test_host(page_url):
        raise CheckoutError("The checkout page isn't on HTTPS; stopped.")
    why = money.refuse(ap.amount, merchant, kind="card", currency=ap.currency)
    if why:
        raise CheckoutError(f"The spending caps don't allow it: {why}")


def check_amount(page: CheckoutPage, ap: Approved, when: str) -> float:
    amount, currency = page.total()
    if amount is None:
        raise CheckoutError(f"Couldn't read the payable amount on the page ({when}); stopped.")
    if currency and currency.upper() != ap.currency.upper():
        raise CheckoutError(f"The page's currency is {currency}, not the approved {ap.currency}; stopped "
                            "— approve again if this is right.")
    if abs(float(amount) - ap.amount) >= 0.005:
        raise CheckoutError(f"The page's amount is {amount:.2f}, not the approved {ap.amount:.2f} ({when}); "
                            "stopped — approve again if the new amount is right.")
    return float(amount)


def run(page: CheckoutPage, ap: Approved, *, money, vault, ask_cvc: Callable[[str], Optional[str]],
        bank_messages: Callable[[float], list], pay_button: str = "",
        notify: Callable[[str], None] = lambda _t: None, clock: Callable[[], float] = time.time,
        otp_wait_s: float = 180.0, poll_s: float = 3.0, sleep: Callable[[float], None] = time.sleep,
        session_id: str = "", step: Callable[[str, str], None] = lambda _s, _t: None) -> dict:
    """Pay at the open checkout page. Returns the ledger row. [step] reports progress
    (one of :data:`STEPS`, a sentence) to the apps; it never carries a card value."""
    from namma_agent.core.sealed_otp import Payment, SealedOtpError, read_otp
    url = page.url()
    preconditions(ap, url, money=money, vault=vault)
    check_amount(page, ap, "before filling")
    if not ap.recurring and _RECURRING.search(page.text() or ""):
        raise CheckoutError("This checkout looks like a subscription or recurring charge, which needs its "
                            "own approval; stopped.")
    entry = vault._entry(ap.card)                               # noqa: SLF001 — sealed fill step
    last4 = str(entry.get("number") or "")[-4:]
    frames = PROVIDER_FRAMES + ((urlparse(url).hostname or "",) if is_test_host(url) else ())
    prep = getattr(page, "open_card_form", None)
    step("fill", f"Filling in card ••{last4}…")
    if prep is not None:
        prep(frames)          # a provider's checkout (Razorpay…) may first list methods: pick "Cards"
    filled = 0
    for part in ("number", "expiry", "exp_month", "exp_year", "name"):
        val = str(entry.get(part) or "")
        if val and page.fill_card(part, val, frames):
            filled += 1
    if filled == 0 or not page.fill_card("probe_number_filled", "", frames):
        raise CheckoutError("Couldn't find the card fields on this page; stopped before paying.")
    entry = None                                                 # drop the card data
    vault.record_fill(ap.card, url, "number", True, "card checkout")
    page.unsave_card()
    step("cvc", "Entering the security code…")
    cvc = ask_cvc(f"Security code (CVC) of card ••{last4} for {ap.merchant} — "
                  f"{ap.currency} {ap.amount:.2f}. Used once, never stored.")
    if not cvc or not re.fullmatch(r"\d{3,4}", cvc.strip()):
        raise CheckoutError("No security code was given; stopped before paying.")
    ok = page.fill_card("cvc", cvc.strip(), frames)
    cvc = None                                                   # used once, never kept
    if not ok:
        raise CheckoutError("Couldn't find the security-code field; stopped before paying.")
    check_amount(page, ap, "just before paying")
    row = money.add("card", ap.merchant, ap.amount, ap.currency, status="submitted",
                    card=ap.card, last4=last4, items=ap.items[:10], session_id=session_id)
    opened = clock()
    step("pay", f"Paying {ap.currency} {ap.amount:.2f}…")
    page.submit(pay_button)
    if page.otp_needed():
        # Nod-style takeover: the bank's page is the user's. Bring the browser to the
        # front; the user types the code there, while the sealed reader also looks
        # for the bank's message. Whichever comes first.
        hand_over = getattr(page, "hand_over", None)
        if hand_over is not None:
            try:
                hand_over()
            except Exception:  # noqa: BLE001 — a headless browser has no window
                pass
        step("bank", "You have control: type your bank's code on the bank's page in the agent's "
                     "browser window. I'm also watching for the bank's message.")
        notify(f"Your bank asked for a one-time code for the {ap.currency} {ap.amount:.2f} payment to "
               f"{ap.merchant}. Type it on the bank's page in the agent's browser, or I'll read it from "
               "your bank's message (I never see it).")
        caps = money.caps()
        pay = Payment(merchant=ap.merchant, amount=ap.amount, last4=last4, opened_at=opened,
                      window_s=max(otp_wait_s, 60), senders=tuple(caps.otp_senders))
        code, last_err, done_on_page = None, "no OTP arrived", False
        shown = getattr(page, "otp_shown", None)
        deadline = clock() + otp_wait_s
        while code is None and clock() < deadline:
            if shown is not None and not shown():
                done_on_page = True               # the user finished the bank's step themselves
                break
            try:
                code = read_otp(bank_messages(opened - 30), pay)
            except SealedOtpError as exc:
                last_err = str(exc)
                if "different" in last_err:
                    money.update(row["id"], status="failure", outcome=last_err)
                    raise CheckoutError(last_err) from None
                sleep(poll_s)
        if code is None and not done_on_page:
            money.update(row["id"], status="unknown", outcome=f"OTP: {last_err}")
            raise CheckoutError(f"Stopped at the bank's OTP page: {last_err}. Finish it yourself in the "
                                "browser, or ask me to try again.")
        if code is not None:
            page.fill_otp(code)
            code = None
    step("confirm", "Waiting for the shop to confirm…")
    info = page.order() or {}
    status = "paid" if info.get("success") else "unknown"
    row = money.update(row["id"], status=status, order_id=info.get("order_id", ""),
                       receipt=str(info.get("receipt") or "")[:500], cancel_url=info.get("cancel_url", ""))
    if info.get("cancel_url"):
        from namma_agent.core.undo import get_undo
        get_undo().add(session_id, "card_checkout",
                       f"Cancel order {info.get('order_id') or ''} at {ap.merchant}".replace("  ", " "),
                       "open_url", {"url": info["cancel_url"]}, window_s=30 * 86400)
    notify(f"Paid {ap.currency} {ap.amount:.2f} to {ap.merchant} with card ••{last4}"
           + (f", order {info['order_id']}" if info.get("order_id") else "") + "."
           if status == "paid" else
           f"Submitted {ap.currency} {ap.amount:.2f} to {ap.merchant}; I couldn't confirm the order page.")
    step("done" if status == "paid" else "unconfirmed",
         f"Paid {ap.currency} {ap.amount:.2f}" + (f" · order {info['order_id']}" if info.get("order_id") else "")
         if status == "paid" else "Sent, but the shop didn't confirm it. Check your bank's message or the shop's order page.")
    logger.info("[checkout] %s %.2f %s at %s → %s", ap.card, ap.amount, ap.currency, ap.merchant, status)
    return row


# ── the Playwright page ───────────────────────────────────────────────────────

_TOTAL_JS = r"""() => {
  const rx = /(order total|total payable|amount payable|amount to pay|grand total|you pay|pay now|total)\s*[:\-]?\s*(₹|rs\.?|inr|\$|usd|€|eur|£|gbp)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)/ig;
  const marked = document.querySelector('[data-total],[data-amount-payable],[itemprop=totalPrice]');
  if (marked) {
    const raw = marked.getAttribute('data-total') || marked.getAttribute('data-amount-payable') || marked.getAttribute('content') || marked.innerText;
    const cur = marked.getAttribute('data-currency') || '';
    const n = parseFloat(String(raw).replace(/[^0-9.]/g, ''));
    if (!isNaN(n)) return {amount: n, currency: cur};
  }
  const text = document.body ? document.body.innerText : '';
  let m, last = null;
  while ((m = rx.exec(text)) !== null) last = m;
  if (!last) return {amount: null, currency: ''};
  const sym = last[2].toLowerCase().replace('.', '');
  const cur = {'₹': 'INR', 'rs': 'INR', 'inr': 'INR', '$': 'USD', 'usd': 'USD', '€': 'EUR', 'eur': 'EUR', '£': 'GBP', 'gbp': 'GBP'}[sym] || '';
  return {amount: parseFloat(last[3].replace(/,/g, '')), currency: cur};
}"""

# Each card part: autocomplete tokens first, then name/id patterns.
_PART_SELECTORS = {
    "number": ['[autocomplete="cc-number"]', 'input[name*="cardnumber" i]', 'input[name*="card_number" i]',
               'input[id*="cardnumber" i]', 'input[id*="card-number" i]', 'input[name="number"]'],
    "expiry": ['[autocomplete="cc-exp"]', 'input[name*="expiry" i]', 'input[id*="expiry" i]',
               'input[name*="exp-date" i]'],
    "exp_month": ['[autocomplete="cc-exp-month"]', 'select[name*="month" i]', 'input[name*="exp_month" i]'],
    "exp_year": ['[autocomplete="cc-exp-year"]', 'select[name*="year" i]', 'input[name*="exp_year" i]'],
    "name": ['[autocomplete="cc-name"]', 'input[name*="cardname" i]', 'input[name*="card_name" i]',
             'input[name*="nameoncard" i]'],
    "cvc": ['[autocomplete="cc-csc"]', 'input[name*="cvc" i]', 'input[name*="cvv" i]', 'input[id*="cvc" i]',
            'input[id*="cvv" i]', 'input[name*="security" i]'],
}
_OTP_SELECTORS = ['[autocomplete="one-time-code"]', 'input[name*="otp" i]', 'input[id*="otp" i]',
                  'input[placeholder*="OTP" i]']
_SAVE_CARD_JS = r"""() => {
  let n = 0;
  for (const el of document.querySelectorAll('input[type=checkbox]')) {
    const label = ((el.labels && el.labels[0] ? el.labels[0].innerText : '') + ' ' + (el.name || '') + ' ' + (el.id || '')).toLowerCase();
    if (/(save|remember|store).{0,20}card|card.{0,20}(save|future)/.test(label) && el.checked) { el.click(); n++; }
  }
  return n;
}"""
_ORDER_JS = r"""() => {
  const text = document.body ? document.body.innerText : '';
  const id = text.match(/(order|booking|transaction|reference)\s*(id|no\.?|number|#)\s*[:#]?\s*([A-Z0-9][A-Z0-9_-]{4,})/i);
  const ok = /(thank you|order (is )?(placed|confirmed)|payment (was )?(successful|received|complete))/i.test(text);
  let cancel = '';
  for (const a of document.querySelectorAll('a[href]')) {
    if (/(cancel|refund|return)/i.test(a.innerText || '')) { cancel = a.href; break; }
  }
  return {order_id: id ? id[3] : '', success: ok, cancel_url: cancel, receipt: text.slice(0, 500)};
}"""


_CARD_OPTION = re.compile(r"^\s*(cards?|pay by card|(credit|debit)\s*(/|or|&|and)?\s*(credit|debit)?\s*cards?)\s*$", re.I)
#: A provider's "save this card?" prompt after Continue: always the no-save answer.
_NO_SAVE = re.compile(r"^\s*(maybe later|pay without saving|not now|skip|no,? thanks|don'?t save)", re.I)
_PAY_MAIN = re.compile(r"^(pay|place order|complete (order|purchase)|confirm (and|&) pay|pay now)", re.I)
#: Inside a payment provider's own frame its submit may read "Continue" (Razorpay).
_PAY_PROVIDER = re.compile(r"^(pay\b|pay now|continue$|proceed( to pay)?$|make payment)", re.I)
_OTP_SUBMIT = re.compile(r"^(submit|verify|confirm|continue|pay)\b", re.I)
_OTP_NOT = re.compile(r"(bank'?s page|resend|cancel|change)", re.I)
_CAPTCHA_JS = r"""() => [...document.querySelectorAll('iframe')].some(f => {
  if (!/(hcaptcha|recaptcha|turnstile|captcha)/i.test(f.src || '')) return false;
  if (f.offsetParent === null) return false;
  const r = f.getBoundingClientRect(), st = getComputedStyle(f);
  const onScreen = r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
  return onScreen && r.width >= 150 && r.height >= 150 && st.visibility !== 'hidden' && st.opacity !== '0';
})"""
_OTP_SUBMIT_NEAR_JS = r"""(box) => {
  const ok = /^(submit|verify|confirm|continue|pay)\b/i, not = /(bank'?s page|resend|cancel|change)/i;
  const seen = (el) => { const r = el.getBoundingClientRect(); return r.width > 1 && r.height > 1 && getComputedStyle(el).visibility !== 'hidden'; };
  for (let a = box.parentElement; a; a = a.parentElement) {
    for (const b of a.querySelectorAll('button,[role=button],input[type=submit]')) {
      const t = (b.innerText || b.value || '').trim();
      if (ok.test(t) && !not.test(t) && seen(b) && !b.disabled) { b.click(); return true; }
    }
  }
  return false;
}"""
_FAILED_RX = re.compile(r"(payment (has )?failed|transaction (has )?failed|payment declined|could not be verified)", re.I)


@dataclass
class _Stop:
    reason: str


class BrowserCheckoutPage:
    """:class:`CheckoutPage` over the agent's Playwright browser. Each step is one
    call on the browser's thread, so waiting for the user (CVC) or the bank (OTP)
    never holds the browser. Card fields, the pay button, the "save card" prompt and
    the OTP box may live in the payment provider's own frame (Razorpay, Stripe…)."""

    def __init__(self, ctrl):
        self._ctrl = ctrl
        self._allowed: tuple = PROVIDER_FRAMES

    def _do(self, fn, timeout: float = 30.0):
        # A stop raised on the browser's thread comes back as a clean CheckoutError.
        def wrapped(page):
            try:
                return fn(page)
            except CheckoutError as exc:
                return _Stop(str(exc))
        out = self._ctrl._call(wrapped, timeout=timeout)   # noqa: SLF001
        if isinstance(out, _Stop):
            raise CheckoutError(out.reason)
        return out

    def url(self) -> str:
        return self._ctrl.current_url()

    def total(self) -> tuple[Optional[float], str]:
        out = self._do(lambda page: page.main_frame.evaluate(_TOTAL_JS)) or {}
        return out.get("amount"), str(out.get("currency") or "")

    def text(self) -> str:
        return str(self._do(lambda page: page.evaluate("() => document.body ? document.body.innerText : ''")) or "")

    def open_card_form(self, frames: tuple) -> None:
        """If no card-number field shows yet, pick the card method in the provider's
        frame (Razorpay lists "Pay by card", then "Cards"). Only inside provider frames:
        the merchant's own page is the model's to navigate."""
        self._allowed = frames

        def _do(page):
            # Try each visible card option once ("Cards" before a "Pay by card" heading),
            # until a card-number field shows. At most 8 clicks.
            tried: set = set()
            for _ in range(8):
                if _number_field(page, frames) is not None:
                    return True
                pick = None
                for frame in _frames(page, frames):
                    if frame is page.main_frame:
                        continue
                    loc = frame.get_by_text(_CARD_OPTION)
                    opts = []
                    for i in range(min(loc.count(), 8)):
                        el = loc.nth(i)
                        try:
                            text = (el.inner_text() or "").strip().lower()
                            key = (frame.url, i, text)
                            if key not in tried and el.is_visible():
                                opts.append((0 if text in ("cards", "card") else 1, key, el))
                        except Exception:  # noqa: BLE001
                            continue
                    if opts:
                        pick = sorted(opts, key=lambda o: o[0])[0]
                        break
                if pick is None:
                    return False
                tried.add(pick[1])
                pick[2].click(timeout=5_000)
                page.wait_for_timeout(1_500)
            return _number_field(page, frames) is not None
        self._do(_do, timeout=30)

    def fill_card(self, part: str, value: str, frames: tuple) -> bool:
        if part == "probe_number_filled":
            return bool(self._do(lambda page: _probe(page, frames)))
        sels = _PART_SELECTORS.get(part, [])

        def _do(page):
            for frame in _frames(page, frames):
                for sel in sels:
                    loc = frame.locator(sel)
                    if loc.count() == 0:
                        continue
                    el = loc.first
                    if el.evaluate("e => e.tagName") == "SELECT":
                        try:
                            el.select_option(value=value)
                        except Exception:  # noqa: BLE001 — a 2-digit year option list
                            el.select_option(label=value)
                    else:
                        el.fill(value)
                    return True
            return False
        return bool(self._do(_do))

    def unsave_card(self) -> int:
        def _do(page):
            n = 0
            for frame in _frames(page, self._allowed):
                try:
                    n += int(frame.evaluate(_SAVE_CARD_JS) or 0)
                except Exception:  # noqa: BLE001 — a frame that went away
                    continue
            return n
        return int(self._do(_do) or 0)

    def submit(self, button: str) -> None:
        def _do(page):
            card_frame = _number_field(page, self._allowed)
            order = ([card_frame] if card_frame is not None else []) + \
                [f for f in _frames(page, self._allowed) if f is not card_frame]
            target = None
            for frame in order:
                if button:
                    loc = frame.locator(button) if button[:1] in "#.[" else frame.get_by_role("button", name=button)
                else:
                    rx = _PAY_MAIN if frame is page.main_frame else _PAY_PROVIDER
                    loc = frame.get_by_role("button", name=rx)
                for i in range(min(loc.count(), 6)):
                    if loc.nth(i).is_visible():
                        target = loc.nth(i)
                        break
                if target is not None:
                    break
            if target is None:
                raise CheckoutError("Couldn't find the pay button; stopped.")
            target.click(timeout=15_000)
            # A provider may ask "save this card?" first: always the no-save answer.
            for _ in range(16):
                page.wait_for_timeout(500)
                if _captcha(page, self._allowed):
                    raise CheckoutError("A captcha appeared after Pay. I don't solve captchas: finish it "
                                        "yourself in the browser, or ask me to try again later.")
                done = False
                for frame in _frames(page, self._allowed):
                    try:
                        no = frame.locator('button[name="pay_without_saving_card"]')
                        if not no.count():
                            no = frame.get_by_role("button", name=_NO_SAVE)
                        if no.count() and no.first.is_visible():
                            no.first.click(timeout=10_000)
                            done = True
                            break
                        if _otp_field(frame) is not None:
                            done = True
                            break
                    except Exception:  # noqa: BLE001 — frame navigated
                        continue
                if done:
                    break
            try:
                page.wait_for_load_state("domcontentloaded", timeout=15_000)
            except Exception:  # noqa: BLE001
                pass
        self._do(_do, timeout=60)

    def otp_needed(self) -> bool:
        def _do(page):
            for _ in range(20):
                if _captcha(page, self._allowed):
                    raise CheckoutError("A captcha appeared. I don't solve captchas: finish it yourself in the "
                                        "browser.")
                if any(_otp_field(f) is not None for f in _frames(page, self._allowed)):
                    return True
                if _ORDER_OK.search(_main_text(page)):
                    return False
                page.wait_for_timeout(500)
            return False
        return bool(self._do(_do, timeout=30))

    def otp_shown(self) -> bool:
        """One look: is the bank's code box still there? (False once the user finished it.)"""
        def _do(page):
            return any(_otp_field(f) is not None for f in _frames(page, self._allowed))
        try:
            return bool(self._do(_do, timeout=10))
        except Exception:  # noqa: BLE001 — mid-navigation: still on it
            return True

    def hand_over(self) -> None:
        """Bring the agent's browser window to the front for the user."""
        self._do(lambda page: page.bring_to_front(), timeout=10)

    def fill_otp(self, code: str) -> None:
        def _do(page):
            for frame in _frames(page, self._allowed):
                field = _otp_field(frame)
                if field is None:
                    continue
                field.fill(code)
                # A moment for the page to take the code (an immediate click read the box
                # as empty), then the submit button nearest the box — Razorpay's frame
                # has several "Continue" buttons.
                page.wait_for_timeout(800)
                clicked = field.evaluate(_OTP_SUBMIT_NEAR_JS)
                btns = frame.get_by_role("button", name=_OTP_SUBMIT)
                for i in range(0 if clicked else min(btns.count(), 6)):
                    b = btns.nth(i)
                    if b.is_visible() and not _OTP_NOT.search(b.inner_text() or ""):
                        b.click(timeout=15_000)
                        break
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=15_000)
                except Exception:  # noqa: BLE001
                    pass
                return
            raise CheckoutError("The OTP field disappeared; stopped.")
        self._do(_do, timeout=45)

    def order(self) -> dict:
        """The merchant's result page: waits a little for the provider to hand back."""
        def _do(page):
            info: dict = {}
            for _ in range(180):                  # up to 3 min: the bank's page may need the user
                info = page.main_frame.evaluate(_ORDER_JS) or {}
                if info.get("success") or _FAILED_RX.search(info.get("receipt") or ""):
                    return info
                page.wait_for_timeout(1_000)
            return info
        return self._do(_do, timeout=200) or {}


_ORDER_OK = re.compile(r"(thank you|order (is )?(placed|confirmed)|payment (was )?(successful|received|complete))", re.I)


def _main_text(page) -> str:
    try:
        return str(page.main_frame.evaluate("() => document.body ? document.body.innerText : ''") or "")
    except Exception:  # noqa: BLE001
        return ""


def _number_field(page, allowed: tuple):
    """The frame showing a card-number field (None when none is visible)."""
    for frame in _frames(page, allowed):
        for sel in _PART_SELECTORS["number"]:
            try:
                loc = frame.locator(sel)
                if loc.count() and loc.first.is_visible():
                    return frame
            except Exception:  # noqa: BLE001
                continue
    return None


def _otp_field(frame):
    for sel in _OTP_SELECTORS:
        try:
            loc = frame.locator(sel)
            if loc.count() and loc.first.is_visible():
                return loc.first
        except Exception:  # noqa: BLE001
            continue
    return None


def _captcha(page, allowed: tuple) -> bool:
    """A captcha challenge the user could actually see (an invisible one is not)."""
    for frame in _frames(page, allowed):
        try:
            if frame is not page.main_frame:
                box = frame.frame_element().bounding_box()
                if not box or box["width"] < 150 or box["height"] < 150:
                    continue                    # a hidden or tiny frame shows nothing
            if frame.evaluate(_CAPTCHA_JS):
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _frames(page, allowed: tuple):
    """The top frame, then frames from the payment providers allowed to hold card fields."""
    yield page.main_frame
    for f in page.frames:
        if f is page.main_frame:
            continue
        host = (urlparse(f.url).hostname or "").lower()
        if any(host == d or host.endswith("." + d) for d in allowed if d):
            yield f


def _probe(page, allowed: tuple) -> bool:
    for frame in _frames(page, allowed):
        for sel in _PART_SELECTORS["number"]:
            loc = frame.locator(sel)
            if loc.count() and (loc.first.input_value() or "").strip():
                return True
    return False
