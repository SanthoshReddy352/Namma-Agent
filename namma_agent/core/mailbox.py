"""Phase 24.5 (Lab: ``mailbox``): an address the owner forwards receipts and tickets to.

Mail reaches the agent from a Cloudflare Email Worker (``deploy/mailbox/``) that posts
each message, raw, to ``POST /api/mailbox/inbound`` with a shared secret. Here:

* **Who may send:** only the owner's own addresses (``lab.mailbox.allowed_senders``),
  checked against the envelope sender the worker passes and the From header. Anything
  else is dropped and not stored.
* **Parsing (no model):** the text part (or the HTML with its tags removed), then
  plain rules that pull out what a receipt or a ticket says: amount, order number,
  merchant; PNR, train or flight, journey date, from → to.
* **Untrusted:** mail is attacker-writable text. It's screened for prompt injection
  (``docscan``), the tools that read it are read-only and in an untrusted category, and
  attachments are listed by name and size, never opened.
* Watchers can fire on new mail here (trigger type ``mailbox``).
"""
from __future__ import annotations

import email
import email.policy
import hashlib
import hmac
import html as _html
import json
import re
import secrets
import sqlite3
import threading
import time
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Optional

MAX_BYTES = 5 * 1024 * 1024
MAX_BODY_CHARS = 20_000
KINDS = ("receipt", "ticket", "other")

_AMOUNT = re.compile(r"(?:₹|\bRs\.?|\bINR)\s?([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.I)
_TOTAL_WORDS = re.compile(r"(grand\s+total|total\s+amount|amount\s+paid|order\s+total|total\s+paid|you\s+paid|total|amount)", re.I)
_ORDER = re.compile(r"\border\s*(?:id|no\.?|number|#)\s*[:#\-]?\s*([A-Z0-9][A-Z0-9\-]{4,30})", re.I)
_INVOICE = re.compile(r"\binvoice\s*(?:no\.?|number|#)\s*[:#\-]?\s*([A-Z0-9][A-Z0-9\-/]{3,30})", re.I)
_PNR = re.compile(r"\bPNR\s*(?:no\.?|number)?\s*[:\-]?\s*([A-Z0-9]{6,10})\b", re.I)
_TRAIN = re.compile(r"\btrain\s*(?:no\.?|number)?(?:\s*/\s*name)?\s*[:\-/]?\s*(\d{5})\b", re.I)
_FLIGHT = re.compile(r"\bflight\s*(?:no\.?|number)?\s*[:\-]?\s*([A-Z0-9]{2}\s?-?\s?\d{2,4})\b", re.I)
_JOURNEY = re.compile(r"\b(?:date\s+of\s+journey|journey\s+date|departure(?:\s+date)?|travel\s+date|boarding\s+date)\s*[:\-]?\s*"
                      r"([0-9]{1,2}[\-/ ][A-Za-z0-9]{2,9}[\-/ ][0-9]{2,4}(?:\s+[0-9]{1,2}:[0-9]{2})?)", re.I)
_ROUTE = re.compile(r"\b(?i:from)\s*[:\-]?\s*([A-Z][A-Za-z .()]{2,40}?)\s+(?:(?i:to)|→|->)\s+([A-Z][A-Za-z .()]{2,40}?)(?:\s*[\n,.|]|$)")
_TICKET_WORDS = re.compile(r"\b(e-?ticket|boarding\s+pass|PNR|booking\s+confirmed|itinerary|ERS|journey)\b", re.I)
_RECEIPT_WORDS = re.compile(r"\b(receipt|invoice|order\s+(?:confirmed|placed|summary)|payment\s+(?:successful|received)|you\s+paid|"
                            r"amount\s+paid|bill|tax\s+invoice|thank\s+you\s+for\s+(?:your\s+)?(?:order|purchase))\b", re.I)


# ── parsing (pure) ──────────────────────────────────────────────────────────

def html_to_text(markup: str) -> str:
    s = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", markup)
    s = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h[1-6]|table)>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = _html.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n", s).strip()


def _amount(text: str) -> Optional[str]:
    """The total: the amount after the strongest 'total' words (grand total beats item
    total beats a bare 'amount'), else the largest amount in the text."""
    rank = lambda w: 0 if re.match(r"(grand|order)\s+total|amount\s+paid|total\s+(paid|amount)|you\s+paid", w, re.I) \
        else (2 if w.lower() == "amount" else 1)  # noqa: E731
    best = None
    for m in _TOTAL_WORDS.finditer(text):
        before = text[max(0, m.start() - 12):m.start()].lower()
        r = rank(m.group(1)) + (1 if re.search(r"(item|sub)[\s-]*$", before) else 0)
        a = _AMOUNT.search(text, m.end(), m.end() + 60)
        if a and (best is None or r < best[0]):
            best = (r, a.group(1))
    if best:
        return best[1].replace(",", "")
    vals = []
    for a in _AMOUNT.finditer(text):
        try:
            vals.append(float(a.group(1).replace(",", "")))
        except ValueError:
            pass
    if not vals:
        return None
    top = max(vals)
    return f"{top:.2f}".rstrip("0").rstrip(".")


def classify(subject: str, text: str, sender_name: str = "", sender_domain: str = "") -> tuple[str, dict]:
    """(kind, facts) for a message, by plain rules."""
    blob = f"{subject}\n{text}"
    facts: dict = {}
    pnr = _PNR.search(blob)
    ticket = bool(pnr) or bool(_TICKET_WORDS.search(blob) and (_TRAIN.search(blob) or _FLIGHT.search(blob)))
    if ticket:
        if pnr:
            facts["pnr"] = pnr.group(1).upper()
        if (t := _TRAIN.search(blob)):
            facts["train"] = t.group(1)
        if (f := _FLIGHT.search(blob)):
            facts["flight"] = re.sub(r"[\s\-]", "", f.group(1)).upper()
        if (j := _JOURNEY.search(blob)):
            facts["date"] = j.group(1).strip()
        if (r := _ROUTE.search(blob)):
            facts["from"], facts["to"] = r.group(1).strip(), r.group(2).strip()
        if (a := _amount(blob)):
            facts["amount"] = a
        return "ticket", facts
    amount = _amount(blob)
    if _RECEIPT_WORDS.search(blob) and amount:
        facts["amount"] = amount
        facts["currency"] = "INR"
        if (o := _ORDER.search(blob)):
            facts["order"] = o.group(1)
        if (i := _INVOICE.search(blob)):
            facts["invoice"] = i.group(1)
        parts = [p for p in sender_domain.split(".") if p]
        merchant = sender_name.strip() or (parts[-2] if len(parts) >= 2 else "")
        if merchant:
            facts["merchant"] = merchant[:60]
        return "receipt", facts
    return "other", facts


def parse_message(raw: bytes) -> dict:
    """The parts of one raw RFC 822 message the mailbox keeps."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    name, addr = parseaddr(str(msg.get("From") or ""))
    subject = str(msg.get("Subject") or "").strip()[:300]
    try:
        sent = parsedate_to_datetime(str(msg.get("Date"))).timestamp() if msg.get("Date") else None
    except (TypeError, ValueError):
        sent = None
    plain, markup, attachments = "", "", []
    for part in msg.walk():
        if part.is_multipart():
            continue
        disp = (part.get_content_disposition() or "").lower()
        ctype = part.get_content_type()
        if disp == "attachment" or (part.get_filename() and disp != "inline"):
            payload = part.get_payload(decode=True) or b""
            attachments.append({"name": str(part.get_filename() or "attachment")[:120], "type": ctype, "size": len(payload)})
            continue
        try:
            content = part.get_content()
        except (LookupError, ValueError, AssertionError):
            continue
        if not isinstance(content, str):
            continue
        if ctype == "text/plain" and not plain:
            plain = content
        elif ctype == "text/html" and not markup:
            markup = content
    text = (plain.strip() or html_to_text(markup))[:MAX_BODY_CHARS]
    domain = addr.split("@")[-1].lower() if "@" in addr else ""
    kind, facts = classify(subject, text, name, domain)
    return {"sender": addr.lower(), "sender_name": name[:120], "subject": subject, "sent": sent, "body": text,
            "kind": kind, "facts": facts, "attachments": attachments[:20],
            "to": [a.lower() for _, a in getaddresses([str(msg.get("To") or "")]) if a][:10]}


def sender_allowed(allowed: list[str], envelope_from: str, header_from: str) -> bool:
    """Only the owner's own addresses (or ``@domain`` entries) may put mail here."""
    rules = [a.strip().lower() for a in (allowed or []) if a and a.strip()]
    if not rules:
        return False
    for who in (envelope_from, header_from):
        who = parseaddr(who or "")[1].lower()
        if not who or "@" not in who:
            continue
        for r in rules:
            if who == r or (r.startswith("@") and who.endswith(r)):
                return True
    return False


# ── secret ──────────────────────────────────────────────────────────────────

def new_secret() -> tuple[str, str]:
    """(secret shown once to the owner, its hash kept in the config)."""
    s = "nmb_" + secrets.token_urlsafe(32)
    return s, hashlib.sha256(s.encode()).hexdigest()


def secret_ok(supplied: str, stored_hash: str) -> bool:
    if not supplied or not stored_hash:
        return False
    return hmac.compare_digest(hashlib.sha256(supplied.encode()).hexdigest(), stored_hash)


# ── store ───────────────────────────────────────────────────────────────────

class MailboxStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS mail (
                id INTEGER PRIMARY KEY AUTOINCREMENT, received REAL, sender TEXT, sender_name TEXT,
                subject TEXT, sent REAL, kind TEXT, facts TEXT, body TEXT, attachments TEXT,
                flagged INTEGER, reasons TEXT)""")

    def _db(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def add(self, item: dict, flagged: bool = False, reasons: Optional[list] = None, now: Optional[float] = None) -> int:
        with self._lock, self._db() as db:
            cur = db.execute(
                "INSERT INTO mail (received, sender, sender_name, subject, sent, kind, facts, body, attachments, flagged, reasons)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (now or time.time(), item.get("sender", ""), item.get("sender_name", ""), item.get("subject", ""),
                 item.get("sent"), item.get("kind", "other"), json.dumps(item.get("facts") or {}), item.get("body", ""),
                 json.dumps(item.get("attachments") or []), int(bool(flagged)), json.dumps(reasons or [])))
            return int(cur.lastrowid)

    @staticmethod
    def _row(r, body: bool) -> dict:
        d = {"id": r["id"], "received": r["received"], "sender": r["sender"], "sender_name": r["sender_name"],
             "subject": r["subject"], "sent": r["sent"], "kind": r["kind"], "facts": json.loads(r["facts"] or "{}"),
             "attachments": json.loads(r["attachments"] or "[]"), "flagged": bool(r["flagged"]),
             "reasons": json.loads(r["reasons"] or "[]")}
        if body:
            d["body"] = r["body"]
        return d

    def list(self, kind: str = "", limit: int = 20, after_id: int = 0) -> list[dict]:
        q, args = "SELECT * FROM mail WHERE id > ?", [after_id]
        if kind in KINDS:
            q += " AND kind = ?"
            args.append(kind)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(int(limit), 200)))
        with self._db() as db:
            return [self._row(r, False) for r in db.execute(q, args)]

    def get(self, mail_id: int) -> Optional[dict]:
        with self._db() as db:
            r = db.execute("SELECT * FROM mail WHERE id = ?", (mail_id,)).fetchone()
        return self._row(r, True) if r else None

    def delete(self, mail_id: int) -> bool:
        with self._lock, self._db() as db:
            return db.execute("DELETE FROM mail WHERE id = ?", (mail_id,)).rowcount > 0

    def last_id(self) -> int:
        with self._db() as db:
            return int(db.execute("SELECT COALESCE(MAX(id), 0) FROM mail").fetchone()[0])


_store: Optional[MailboxStore] = None
_store_lock = threading.Lock()


def get_store() -> MailboxStore:
    global _store
    with _store_lock:
        if _store is None:
            from namma_agent.config import data_dir
            _store = MailboxStore(Path(data_dir()) / "mailbox.sqlite3")
        return _store


def set_store(store: Optional[MailboxStore]) -> None:
    global _store
    with _store_lock:
        _store = store


def settings(config: Optional[dict] = None) -> dict:
    from namma_agent.config import load_config
    cfg = config if config is not None else load_config()
    m = ((cfg.get("lab") or {}).get("mailbox") or {})
    return {"allowed_senders": [str(a) for a in (m.get("allowed_senders") or []) if a],
            "secret_hash": str(m.get("secret_hash") or "")}


def receive(raw: bytes, envelope_from: str = "", config: Optional[dict] = None) -> dict:
    """One inbound message → stored (dict with id) or refused (``ok`` False, ``why``)."""
    if len(raw) > MAX_BYTES:
        return {"ok": False, "why": "too large"}
    item = parse_message(raw)
    if not sender_allowed(settings(config)["allowed_senders"], envelope_from, item["sender"]):
        return {"ok": False, "why": "sender not allowed"}
    from namma_agent.core.docscan import scan_text
    report = scan_text(f"{item['subject']}\n{item['body']}")
    mail_id = get_store().add(item, flagged=report.flagged, reasons=report.reasons)
    return {"ok": True, "id": mail_id, "kind": item["kind"], "facts": item["facts"], "subject": item["subject"],
            "flagged": report.flagged}
