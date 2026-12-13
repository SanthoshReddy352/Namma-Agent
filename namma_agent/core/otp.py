"""One-time codes without the model (Phase 18.9).

A site sends a sign-in code by email. The agent's browser is on that site's code
field. ``browser_fill_email_code`` asks this module for the newest code from the
linked mailbox; it is filled straight into the page. The model only learns that a
code was filled and from whom, never the code.

Safety:
* the email must come from the same site as the page (same registrable domain, or
  the same brand on another country domain: amazon.com mail for amazon.in), so a
  phishing page can't harvest a bank's code; another sender needs ``allow_sender``,
  which goes through the approval card like every fill;
* only mail from the last few minutes counts;
* the code is never logged, returned or stored.

TOTP codes (authenticator apps) come from the vault: ``browser_fill`` with
``vault://site/otp#code`` (Phase 17.5).
"""
from __future__ import annotations

import email.utils
import re
import time
from typing import Callable, Optional
from urllib.parse import urlparse

# Two-label public suffixes common enough to matter (co.uk, com.au, co.in…).
_SECOND_LEVEL = {"co", "com", "org", "net", "ac", "gov", "edu", "gen", "firm", "ind", "ne", "or"}
_KEYWORDS = re.compile(r"(code|otp|one[\s-]*time|verif\w*|passcode|pin|security|login|sign[\s-]*in|"
                       r"confirm\w*|authenticat\w*)", re.I)
_CANDIDATE = re.compile(r"(?<![\w/#.-])([A-Z0-9]{4,8}|\d{3}[ -]\d{3})(?![\w/.-])")


class OtpError(RuntimeError):
    """No usable code (the message is shown to the model and says why, never a code)."""


def registrable(host: str) -> str:
    parts = [p for p in (host or "").lower().strip(".").split(".") if p]
    if len(parts) >= 3 and parts[-2] in _SECOND_LEVEL and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def brand(host: str) -> str:
    return registrable(host).split(".")[0]


def sender_domain(sender: str) -> str:
    addr = email.utils.parseaddr(sender or "")[1]
    return addr.rpartition("@")[2].lower()


def matches_site(sender: str, page_url: str) -> bool:
    """The email is from the page's own site (or the same brand elsewhere)."""
    sd = sender_domain(sender)
    host = (urlparse(page_url or "").hostname or "").lower()
    if not sd or not host:
        return False
    return registrable(sd) == registrable(host) or brand(sd) == brand(host)


def extract_code(subject: str, body: str) -> Optional[str]:
    """The one-time code in an email: a 4–8 character token next to words like
    "code" / "OTP" / "verification". Digits win over letters; a year or a price
    doesn't count."""
    for text in (subject or "", (body or "")[:4000]):
        # look near keywords first: the sentence holding "code"/"OTP"…
        for m in _KEYWORDS.finditer(text):
            window = text[max(0, m.start() - 80): m.end() + 120]
            code = _best(window)
            if code:
                return code
    return None


def _best(window: str) -> Optional[str]:
    found = []
    for m in _CANDIDATE.finditer(window):
        tok = m.group(1).replace(" ", "").replace("-", "")
        if not (4 <= len(tok) <= 8):
            continue
        if tok.isdigit() and len(tok) == 4 and 1900 <= int(tok) <= 2100:
            continue                       # a year
        if not tok.isdigit() and not (any(c.isdigit() for c in tok) and tok.isupper()):
            continue                       # plain words ("CODE", "LOGIN")
        found.append(tok)
    digits = [t for t in found if t.isdigit()]
    return (digits or found or [None])[0]


def pick_code(messages: list[dict], page_url: str, *, within_minutes: float = 10,
              allow_sender: str = "", now: Optional[float] = None) -> tuple[str, dict]:
    """The newest usable code for this page from ``messages`` ({from, subject, body,
    ts}). Raises OtpError with a reason (never containing a code)."""
    now = now or time.time()
    fresh = sorted((m for m in messages if now - float(m.get("ts") or 0) <= within_minutes * 60),
                   key=lambda m: float(m.get("ts") or 0), reverse=True)
    if not fresh:
        raise OtpError(f"no email arrived in the last {int(within_minutes)} minutes; ask the "
                       "user whether the site sent the code yet (or wait and try again)")
    allow = (allow_sender or "").lower().strip()
    skipped = []
    for m in fresh:
        sender = str(m.get("from") or "")
        ok_sender = matches_site(sender, page_url) or (allow and (
            allow == sender_domain(sender) or allow in sender.lower()))
        if not ok_sender:
            skipped.append(sender_domain(sender) or sender)
            continue
        code = extract_code(str(m.get("subject") or ""), str(m.get("body") or ""))
        if code:
            return code, m
    site = registrable(urlparse(page_url or "").hostname or "") or "this page"
    if skipped:
        raise OtpError(f"the recent emails with codes came from {', '.join(sorted(set(skipped))[:3])}, "
                       f"not {site}. If the user confirms that sender belongs to {site}, call again "
                       "with allow_sender set to it")
    raise OtpError(f"the recent email from {site} has no code in it")


# -- the mailbox ----------------------------------------------------------------


def fetch_recent(within_minutes: float = 10, sender: str = "", account: str = "",
                 limit: int = 5) -> list[dict]:
    """Recent mail as {from, subject, body, ts}: the Google connector when signed in,
    otherwise the first IMAP account. Raises OtpError when no mailbox is linked."""
    from namma_agent.core.connectors import google
    since = int(time.time() - within_minutes * 60 - 60)
    try:
        google.route()
        return _from_google(since, sender, account, limit)
    except google.NotReady as exc:
        if str(exc):
            raise OtpError(str(exc)) from exc
    from namma_agent.tools import mail
    try:
        return mail.recent_messages(account=account, since_ts=since, sender=sender, limit=limit)
    except LookupError as exc:
        raise OtpError("no mailbox is linked: sign in to Google in Settings → Connectors or add "
                       "an email account in Settings → Mail") from exc


def _from_google(since: int, sender: str, account: str, limit: int) -> list[dict]:
    from namma_agent.core.connectors import google
    q = f"after:{since}" + (f" from:{sender}" if sender else "")
    msgs, _acct = google.gmail_list(q, limit, account)
    out = []
    for m in msgs[:limit]:
        full, _ = google.gmail_read(m["id"], account)
        ts = email.utils.parsedate_to_datetime(full["date"]).timestamp() if full.get("date") else 0
        out.append({"from": full["from"], "subject": full["subject"], "body": full["body_text"],
                    "ts": ts})
    return out


def fill_from_email(fill: Callable[[str], dict], page_url: str, *, within_minutes: float = 10,
                    sender: str = "", allow_sender: str = "", account: str = "",
                    fetch: Optional[Callable[..., list]] = None) -> dict:
    """Find the code and hand it straight to ``fill``. Returns what happened, without
    the code."""
    msgs = (fetch or fetch_recent)(within_minutes=within_minutes, sender=sender or allow_sender,
                                   account=account)
    code, msg = pick_code(msgs, page_url, within_minutes=within_minutes, allow_sender=allow_sender)
    try:
        fill(code)
    except Exception as exc:  # noqa: BLE001 — scrub: an error must never carry the code
        why = str(exc).replace(code, "•" * len(code)).split("\n")[0][:200]
        raise OtpError(f"the code field couldn't be filled ({why})") from None
    finally:
        code = ""          # not kept past the fill
    age = max(0, round((time.time() - float(msg.get("ts") or time.time())) / 60))
    return {"from": sender_domain(str(msg.get("from") or "")) or "the mailbox", "age_min": age,
            "subject_words": len(str(msg.get("subject") or "").split())}
