"""Money on the server (Phase 23.3 / 23.4 / 23.5): UPI links, the payment ledger,
spending caps and the card-checkout switches — the same rules as the phone's
``device/Payments.kt``.

Owner decision D-5: the agent never holds money or a PIN. A UPI payment is a
``upi://pay`` link (or its QR code) that the user pays in their own UPI app; a card
checkout (23.4, opt-in) is filled by code the model never sees, after a phone
fingerprint, with every cap here checked in code before anything is shown or
submitted. This module is that code: no prompt can change a cap.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qsl, quote, urlparse

#: NPCI's usual per-transaction ceiling for person-to-person UPI.
UPI_MAX = 100_000.0
_VPA = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-_]{1,255}@[A-Za-z][A-Za-z0-9.\-]{1,63}$")
_IFSC = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
_ACCOUNT = re.compile(r"^\d{9,18}$")


class MoneyError(ValueError):
    """A payment the rules don't allow; the message says why (shown to the model)."""


# ── UPI links (23.3) ─────────────────────────────────────────────────────────

def valid_vpa(vpa: str) -> bool:
    return bool(_VPA.match((vpa or "").strip()))


def fmt(amount: float) -> str:
    return f"{amount:.2f}"


def new_ref() -> str:
    """A transaction reference the UPI app echoes back (``tr``), to match the result."""
    return "NA" + uuid.uuid4().hex[:14].upper()


def payee_address(upi_id: str = "", account: str = "", ifsc: str = "") -> str:
    """The ``pa`` for each payee type: a UPI ID as is; a bank account as NPCI's
    ``<account>@<IFSC>.ifsc.npci`` address."""
    upi_id = (upi_id or "").strip()
    if upi_id:
        if not valid_vpa(upi_id):
            raise MoneyError(f'"{upi_id}" isn\'t a UPI ID (like name@bank).')
        return upi_id
    acct = re.sub(r"[\s-]", "", account or "")
    code = (ifsc or "").strip().upper()
    if acct or code:
        if not _ACCOUNT.match(acct):
            raise MoneyError("A bank account number is 9 to 18 digits.")
        if not _IFSC.match(code):
            raise MoneyError("An IFSC is 11 characters, like HDFC0001234.")
        return f"{acct}@{code}.ifsc.npci"
    raise MoneyError("Say who to pay: a UPI ID (name@bank), or a bank account number with its IFSC.")


def parse_upi_link(text: str) -> dict:
    """A ``upi://pay?…`` link (what a bill's QR code holds) → its fields. Only the
    payee, name, amount, note and merchant code are kept; our own ``tr`` replaces the
    biller's so the result can be matched."""
    raw = (text or "").strip()
    u = urlparse(raw)
    if u.scheme.lower() != "upi" or (u.netloc or u.path.strip("/")).lower() != "pay":
        raise MoneyError("That isn't a UPI payment link (upi://pay?…).")
    q = {k.lower(): v for k, v in parse_qsl(u.query, keep_blank_values=True)}
    pa = q.get("pa", "").strip()
    if not valid_vpa(pa):
        raise MoneyError("The UPI link has no valid payee address (pa).")
    out = {"pa": pa, "pn": q.get("pn", "").strip(), "tn": q.get("tn", "").strip(),
           "mc": q.get("mc", "").strip(), "cu": (q.get("cu") or "INR").upper()}
    if q.get("am"):
        try:
            out["am"] = float(q["am"])
        except ValueError as exc:
            raise MoneyError("The UPI link's amount isn't a number.") from exc
    if out["cu"] != "INR":
        raise MoneyError("UPI payments are in rupees (INR) only.")
    return out


def upi_uri(pa: str, name: str, amount: float, note: str, ref: str, mc: str = "") -> str:
    """NPCI's linking spec: pa, pn, am (2 decimals), cu=INR, tn; mc and tr only for a merchant."""
    if not valid_vpa(pa):
        raise MoneyError(f"Not a UPI address: {pa}")
    if not 0 < amount <= UPI_MAX:
        raise MoneyError(f"The amount must be between ₹0.01 and ₹{fmt(UPI_MAX)}.")

    def enc(s: str) -> str:
        return quote(s, safe="@.-_")

    parts = [f"pa={enc(pa)}"]
    if name.strip():
        parts.append(f"pn={enc(name.strip()[:50])}")
    if mc.strip():
        parts.append(f"mc={enc(mc.strip())}")
    parts += [f"am={fmt(amount)}", "cu=INR"]
    if note.strip():
        parts.append(f"tn={enc(note.strip()[:50])}")
    # tr (a transaction reference) only for a merchant (mc): some UPI apps decline a
    # person-to-person intent that carries one.
    if mc.strip() and ref:
        parts.append(f"tr={enc(ref)}")
    return "upi://pay?" + "&".join(parts)


def parse_upi_response(raw: Optional[str]) -> dict:
    """A UPI app's result string (``txnId=…&Status=SUCCESS&txnRef=…``)."""
    if not raw or not raw.strip():
        return {"status": "unknown"}
    kv = {k.strip().lower(): v.strip() for k, v in parse_qsl(raw, keep_blank_values=True)}
    status = {"SUCCESS": "success", "FAILURE": "failure", "FAILED": "failure",
              "SUBMITTED": "submitted", "PENDING": "submitted"}.get(kv.get("status", "").upper(), "unknown")
    out = {"status": status}
    for src, dst in (("txnid", "txn_id"), ("txnref", "txn_ref"), ("approvalrefno", "approval_ref"),
                     ("approvalref", "approval_ref"), ("responsecode", "response_code")):
        if kv.get(src) and kv[src].lower() != "null" and dst not in out:   # apps send "txnId=null"
            out[dst] = kv[src]
    return out


# Bank SMS / alert mail, Indian banks' usual shapes:
#   "Rs.1.00 debited from A/c XX1234 on 15-12-26 to VPA shop@ybl. UPI Ref No 512345678901"
#   "Sent Rs.250.00 From HDFC Bank A/C *1234 To Ravi On 15/12/26 Ref 512345678901"
#   "INR 499.00 spent on ICICI Bank Card XX9876 on 15-Dec-26 at AMAZON. Avl Lmt…"
#   "Your UPI transaction of Rs 100 to x@ybl has failed"
_AMT = r"(?:rs\.?|inr|₹)\s*([0-9][0-9,]*(?:\.\d{1,2})?)"
_DEBIT = re.compile(r"\b(debited|sent|paid|spent|withdrawn|transferred|purchase|txn of|payment of)\b", re.I)
_CREDIT = re.compile(r"\b(credited|received|refund(?:ed)?|reversed)\b", re.I)
_FAILED = re.compile(r"\b(failed|declined|unsuccessful|could not be processed|not successful)\b", re.I)
_REF = re.compile(r"(?:upi\s*ref(?:erence)?(?:\s*no\.?)?|rrn|ref(?:erence)?\s*(?:no\.?|number|#)?|txn\s*id)"
                  r"\s*[:.]?\s*([A-Za-z0-9]{8,22})", re.I)
_TO = re.compile(r"\b(?:to|at|towards)\s+(?:vpa\s+)?([A-Za-z0-9.\-_]+@[A-Za-z][A-Za-z0-9.\-]+|[A-Z][A-Za-z0-9 &.'*-]{1,40}?)"
                 r"(?=\s+(?:on|ref|upi|avl|avbl|via|from)\b|[.,;]|$)", re.I)
_CARD = re.compile(r"\b(?:card|a/c|ac|acct|account)\s*(?:no\.?\s*)?(?:xx|x+|\*+)\s*(\d{4})\b", re.I)


def parse_bank_message(text: str) -> Optional[dict]:
    """A bank SMS or alert mail → ``{direction, status, amount, ref, payee, last4}``,
    or None when it isn't about money moving. Deterministic: no model involved."""
    t = " ".join((text or "").split())
    m = re.search(_AMT, t, re.I)
    if not m:
        return None
    try:
        amount = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    failed = bool(_FAILED.search(t))
    if _CREDIT.search(t) and not _DEBIT.search(t):
        direction = "credit"
    elif _DEBIT.search(t) or failed:
        direction = "debit"
    else:
        return None
    out = {"direction": direction, "status": "failure" if failed else "success", "amount": amount}
    if (r := _REF.search(t)):
        out["ref"] = r.group(1)
    if (p := _TO.search(t)):
        out["payee"] = p.group(1).strip().rstrip(".")
    if (c := _CARD.search(t)):
        out["last4"] = c.group(1)
    return out


# ── caps (23.5) ───────────────────────────────────────────────────────────────

@dataclass
class Caps:
    """Spending rules, checked in code. 0 means "no cap"."""
    monthly: float = 0.0
    per_payment: float = 10_000.0
    per_merchant: dict = field(default_factory=dict)      # payee/domain (lowercase) → monthly cap
    ask_above: float = 2_000.0                            # above this a payment asks before its card is even made
    payments_on: bool = True                              # the payments kill switch
    card_checkout_on: bool = False                        # 23.4 is opt-in (off by default)
    card_merchants: list = field(default_factory=list)    # domains allowed for card checkout
    cards: list = field(default_factory=list)             # vault handles opted in to card checkout
    otp_senders: list = field(default_factory=list)       # bank SMS / mail senders for the sealed OTP reader

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "Caps":
        d = dict(d or {})
        c = cls()
        for k in ("monthly", "per_payment", "ask_above"):
            if k in d:
                try:
                    setattr(c, k, max(0.0, float(d[k] or 0)))
                except (TypeError, ValueError):
                    pass
        for k in ("payments_on", "card_checkout_on"):
            if k in d:
                setattr(c, k, bool(d[k]))
        if isinstance(d.get("per_merchant"), dict):
            pm = {}
            for k, v in d["per_merchant"].items():
                try:
                    pm[str(k).strip().lower()] = max(0.0, float(v or 0))
                except (TypeError, ValueError):
                    continue
            c.per_merchant = {k: v for k, v in pm.items() if k}
        if "card_merchants" in d:
            from namma_agent.core.policy import registrable_domain
            raw = d["card_merchants"]
            if isinstance(raw, str):
                raw = re.split(r"[,\s]+", raw)
            c.card_merchants = sorted({registrable_domain(str(x).strip().lower().removeprefix("https://")
                                                          .removeprefix("http://").split("/")[0])
                                       for x in raw or [] if str(x).strip()})
        if "otp_senders" in d:
            raw = d["otp_senders"]
            if isinstance(raw, str):
                raw = re.split(r"[,\n]+", raw)
            c.otp_senders = sorted({str(x).strip().lower() for x in raw or [] if str(x).strip()})
        if "cards" in d and isinstance(d["cards"], list):
            c.cards = sorted({str(x) for x in d["cards"] if str(x).startswith("vault://")})
        return c

    def as_dict(self) -> dict:
        return asdict(self)


#: Ledger statuses that count against the caps. A card that was never paid
#: ("pending") doesn't: an abandoned one would hold budget forever.
COUNTED = ("success", "submitted", "authorized", "unknown", "paid")


class Money:
    """The ledger and caps, one SQLite file (or memory for tests)."""

    def __init__(self, path: Optional[Path] = None, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._lock = threading.Lock()
        target = ":memory:"
        if path is not None:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            target = str(path)
        self._db = sqlite3.connect(target, check_same_thread=False)
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS ledger (id TEXT PRIMARY KEY, created REAL NOT NULL, kind TEXT NOT NULL,
                status TEXT NOT NULL, payee TEXT NOT NULL, amount REAL NOT NULL, currency TEXT NOT NULL,
                data TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS ledger_created ON ledger(created);
            CREATE TABLE IF NOT EXISTS money_kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        self._db.commit()

    # caps
    def caps(self) -> Caps:
        row = self._db.execute("SELECT value FROM money_kv WHERE key='caps'").fetchone()
        try:
            return Caps.from_dict(json.loads(row[0]) if row else None)
        except ValueError:
            return Caps()

    def save_caps(self, patch: dict) -> Caps:
        merged = Caps.from_dict({**self.caps().as_dict(), **(patch or {})})
        with self._lock:
            self._db.execute("INSERT INTO money_kv (key, value) VALUES ('caps', ?) ON CONFLICT(key) "
                             "DO UPDATE SET value=excluded.value", (json.dumps(merged.as_dict()),))
            self._db.commit()
        return merged

    def _month_start(self) -> float:
        now = datetime.fromtimestamp(self._clock()).astimezone()
        return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()

    def spent(self, payee: Optional[str] = None, exclude: str = "") -> float:
        q = (f"SELECT COALESCE(SUM(amount),0) FROM ledger WHERE created>=? AND id<>? AND status IN "
             f"({','.join('?' * len(COUNTED))})")
        args: list = [self._month_start(), exclude, *COUNTED]
        if payee is not None:
            q += " AND lower(payee)=?"
            args.append(payee.lower())
        return float(self._db.execute(q, args).fetchone()[0] or 0.0)

    def refuse(self, amount: float, payee: str, *, kind: str = "upi", exclude: str = "",
               currency: str = "INR") -> str:
        """Why a payment isn't allowed, or "" — the gate's money check."""
        c = self.caps()
        payee = (payee or "").strip().lower()
        if not c.payments_on:
            return "Payments are switched off (Settings → Spending)."
        if kind == "card" and not c.card_checkout_on:
            return "Card checkout is switched off (Settings → Spending)."
        if currency.upper() != "INR" and kind == "upi":
            return "UPI payments are in rupees only."
        if amount <= 0:
            return "The amount must be more than zero."
        if c.per_payment > 0 and amount > c.per_payment:
            return f"₹{fmt(amount)} is over the per-payment cap of ₹{fmt(c.per_payment)}."
        month = self.spent(exclude=exclude)
        if c.monthly > 0 and month + amount > c.monthly:
            return (f"That would pass this month's budget of ₹{fmt(c.monthly)} "
                    f"(₹{fmt(month)} already spent).")
        cap = c.per_merchant.get(payee)
        if cap and self.spent(payee, exclude=exclude) + amount > cap:
            return f"That would pass this month's cap for {payee} (₹{fmt(cap)})."
        return ""

    # ledger
    def add(self, kind: str, payee: str, amount: float, currency: str = "INR", **data) -> dict:
        row = {"id": uuid.uuid4().hex[:16], "kind": kind, "status": data.pop("status", "pending"),
               "payee": payee, "amount": round(float(amount), 2), "currency": currency.upper(),
               "created": self._clock(), **data}
        self._save(row)
        return row

    def _save(self, row: dict) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO ledger (id, created, kind, status, payee, amount, currency, data) "
                             "VALUES (?,?,?,?,?,?,?,?)",
                             (row["id"], row["created"], row["kind"], row["status"], row["payee"],
                              row["amount"], row["currency"], json.dumps(row, ensure_ascii=False)))
            self._db.commit()

    def get(self, pid: str) -> Optional[dict]:
        r = self._db.execute("SELECT data FROM ledger WHERE id=?", (pid,)).fetchone()
        return json.loads(r[0]) if r else None

    def update(self, pid: str, **fields) -> dict:
        row = self.get(pid)
        if row is None:
            raise MoneyError("No such payment.")
        row.update(fields, updated=self._clock())
        self._save(row)
        return row

    def list(self, limit: int = 100) -> list[dict]:
        rows = self._db.execute("SELECT data FROM ledger ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def reconcile(self, outcome: dict, window_s: float = 3 * 86400) -> Optional[dict]:
        """Match a parsed bank message (:func:`parse_bank_message`) to a waiting ledger
        row — same amount, within the window, payee or reference agreeing when the
        message names them — and record the outcome. Returns the updated row."""
        if not outcome or outcome.get("direction") != "debit":
            return None
        since = self._clock() - window_s
        rows = self._db.execute(
            "SELECT data FROM ledger WHERE created>=? AND status IN ('pending','authorized','submitted','unknown') "
            "AND abs(amount-?)<0.005 ORDER BY created DESC", (since, float(outcome["amount"]))).fetchall()
        payee = str(outcome.get("payee") or "").lower()
        for (raw,) in rows:
            row = json.loads(raw)
            names = {str(row.get(k) or "").lower() for k in ("payee", "vpa", "merchant", "pa")} - {""}
            if payee and names and not any(payee in n or n in payee for n in names):
                continue
            status = "paid" if outcome["status"] == "success" else "failure"
            return self.update(row["id"], status=status, bank_ref=outcome.get("ref", ""),
                               outcome="bank message")
        return None

    def overview(self) -> dict:
        c = self.caps()
        month = self.spent()
        return {"caps": c.as_dict(), "month_spent": month, "currency": "INR",
                "left": (max(0.0, c.monthly - month) if c.monthly > 0 else None),
                "ledger": self.list()}

    def close(self) -> None:
        self._db.close()


_money: Optional[Money] = None
_money_lock = threading.Lock()


def get_money() -> Money:
    """The process's ledger (``data/money.db``); tests swap it with :func:`set_money`."""
    global _money
    with _money_lock:
        if _money is None:
            from namma_agent.config import data_dir
            _money = Money(Path(data_dir()) / "money.db")
        return _money


def set_money(m: Optional[Money]) -> None:
    global _money
    with _money_lock:
        _money = m
