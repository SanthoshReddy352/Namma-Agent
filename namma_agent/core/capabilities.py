"""Capability tokens (Phase 23.2): macaroon-style, minted by the gate.

A token says what one side effect may do — which tool, which merchant, how much,
until when, to whom, how many times — and nothing else. It is built like a
macaroon:

    sig_0 = HMAC(root_key, token_id)
    sig_i = HMAC(sig_{i-1}, caveat_i)

so anyone holding a token can *add* caveats (attenuate it for a sub-agent or a
routine) without the root key, but nobody can remove or loosen one: that would
need the earlier signature, which the token doesn't carry. Every caveat must
hold when the token is checked, so a looser caveat added later never widens it
either — and :func:`attenuate` refuses one outright, to make the mistake loud.

The executor calls :meth:`CapabilityGate.check` just before the side effect.
Unknown caveats fail closed. Use counts are kept by the gate (one SQLite table
next to the root key), and each check returns an audit line that names the token
by a short fingerprint, never the token itself.

Caveat grammar (one per string, ``<field> <op> <value>``):

    tool = upi_pay
    merchant = amazon.in            (the request's merchant domain, or a subdomain of it)
    currency = INR
    max_amount <= 1500.00
    expires < 1765800000            (unix seconds)
    recipients in a@b.com,c@d.com   (every recipient must be listed)
    uses <= 1
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

VERSION = 1
FIELDS = ("tool", "merchant", "currency", "max_amount", "expires", "recipients", "uses")
_OPS = {"tool": "=", "merchant": "=", "currency": "=", "max_amount": "<=",
        "expires": "<", "recipients": "in", "uses": "<="}


class CapabilityError(ValueError):
    """A token that can't be parsed, or a caveat that would widen it."""


# ── caveats ─────────────────────────────────────────────────────────────────

def caveat(name: str, value) -> str:
    """Build one caveat string, normalising the value the way the checker reads it."""
    if name not in _OPS:
        raise CapabilityError(f"unknown caveat {name!r}")
    if name == "max_amount":
        v = f"{float(value):.2f}"
    elif name in ("expires", "uses"):
        v = str(int(value))
    elif name == "recipients":
        items = [value] if isinstance(value, str) else list(value)
        v = ",".join(sorted({str(r).strip().lower() for r in items if str(r).strip()}))
    elif name in ("merchant", "currency"):
        v = str(value).strip().lower() if name == "merchant" else str(value).strip().upper()
    else:
        v = str(value).strip()
    if not v:
        raise CapabilityError(f"caveat {name!r} needs a value")
    return f"{name} {_OPS[name]} {v}"


def parse_caveat(c: str) -> tuple[str, str, str]:
    parts = c.split(" ", 2)
    if len(parts) != 3 or parts[0] not in _OPS or parts[1] != _OPS[parts[0]]:
        raise CapabilityError(f"bad caveat {c!r}")
    return parts[0], parts[1], parts[2]


def _host_within(host: str, allowed: str) -> bool:
    host, allowed = host.strip().lower().rstrip("."), allowed.strip().lower().rstrip(".")
    return bool(host) and (host == allowed or host.endswith("." + allowed))


def _narrower(name: str, new: str, old: str) -> bool:
    """True when caveat value ``new`` is at least as tight as ``old`` (same field)."""
    if name == "max_amount":
        return float(new) <= float(old)
    if name in ("expires", "uses"):
        return int(new) <= int(old)
    if name == "recipients":
        return set(new.split(",")) <= set(old.split(","))
    if name == "merchant":
        return _host_within(new, old)
    return new == old          # tool, currency: equality only


# ── tokens ──────────────────────────────────────────────────────────────────

def _mac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


@dataclass(frozen=True)
class Token:
    id: str
    caveats: tuple[str, ...]
    sig: bytes

    def serialize(self) -> str:
        body = json.dumps({"v": VERSION, "id": self.id, "c": list(self.caveats), "s": _b64(self.sig)},
                          separators=(",", ":"))
        return "cap1." + _b64(body.encode("utf-8"))

    @classmethod
    def parse(cls, raw: str) -> "Token":
        try:
            if not raw.startswith("cap1."):
                raise ValueError("prefix")
            o = json.loads(_unb64(raw[5:]))
            if o.get("v") != VERSION:
                raise ValueError("version")
            caveats = tuple(str(c) for c in o["c"])
            for c in caveats:
                parse_caveat(c)
            return cls(str(o["id"]), caveats, _unb64(o["s"]))
        except CapabilityError:
            raise
        except Exception as e:  # noqa: BLE001 — any malformed token is the same error
            raise CapabilityError(f"not a capability token ({e.__class__.__name__})") from None

    def values(self, name: str) -> list[str]:
        return [parse_caveat(c)[2] for c in self.caveats if c.startswith(name + " ")]

    @property
    def fingerprint(self) -> str:
        """A short, non-secret name for the token, for audit lines."""
        return hashlib.sha256(self.sig).hexdigest()[:12]


def attenuate(token: Token | str, *caveats: str) -> Token:
    """Add caveats to a token, without the root key. Refuses one that would be looser
    than a caveat of the same kind already on the token (it couldn't widen it — every
    caveat must hold — but a silent no-op hides a bug in the caller)."""
    tok = Token.parse(token) if isinstance(token, str) else token
    sig, added = tok.sig, []
    for c in caveats:
        name, _, value = parse_caveat(c)
        for old in tok.values(name) + [parse_caveat(a)[2] for a in added if a.startswith(name + " ")]:
            if not _narrower(name, value, old):
                raise CapabilityError(f"{c!r} would widen the token (it already has {name} {_OPS[name]} {old})")
        sig = _mac(sig, c)
        added.append(c)
    return Token(tok.id, tok.caveats + tuple(added), sig)


# ── the gate ────────────────────────────────────────────────────────────────

@dataclass
class Request:
    """What a side effect is about to do, as the executor sees it."""
    tool: str
    merchant: str = ""
    amount: Optional[float] = None
    currency: str = ""
    recipients: Iterable[str] = field(default_factory=list)


@dataclass
class Decision:
    ok: bool
    reason: str = ""
    fingerprint: str = ""

    def audit(self, req: Request) -> dict:
        """The line the executor writes to audit: never the token, only its fingerprint."""
        return {"capability": self.fingerprint, "tool": req.tool, "allowed": self.ok,
                "reason": self.reason, "merchant": req.merchant, "amount": req.amount,
                "currency": req.currency}


class CapabilityGate:
    """Mints and checks tokens. The root key lives in ``capability.key`` beside the
    use-count table (or in memory for tests); it never leaves this process."""

    def __init__(self, path: Optional[Path] = None, *, key: Optional[bytes] = None,
                 clock: Callable[[], float] = time.time):
        self._clock = clock
        self._lock = threading.Lock()
        if path is None:
            self._key = key or secrets.token_bytes(32)
            self._db = sqlite3.connect(":memory:", check_same_thread=False)
        else:
            path = Path(path)
            path.mkdir(parents=True, exist_ok=True)
            kf = path / "capability.key"
            if key is not None:
                self._key = key
            elif kf.exists():
                self._key = kf.read_bytes()
            else:
                self._key = secrets.token_bytes(32)
                kf.write_bytes(self._key)
                try:
                    os.chmod(kf, 0o600)
                except OSError:
                    pass
            self._db = sqlite3.connect(str(path / "capabilities.db"), check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS cap_uses (token_id TEXT PRIMARY KEY, uses INTEGER NOT NULL)")
        self._db.commit()

    # minting
    def mint(self, *caveats: str) -> Token:
        """A new token, bound to ``caveats`` (at least a tool). Minted only by the gate,
        after the user approved the action the caveats describe."""
        if not any(c.startswith("tool ") for c in caveats):
            raise CapabilityError("a capability must name its tool")
        tid = secrets.token_hex(12)
        return attenuate(Token(tid, (), _mac(self._key, tid)), *caveats)

    def _signature_ok(self, tok: Token) -> bool:
        sig = _mac(self._key, tok.id)
        for c in tok.caveats:
            sig = _mac(sig, c)
        return hmac.compare_digest(sig, tok.sig)

    def uses(self, token_id: str) -> int:
        row = self._db.execute("SELECT uses FROM cap_uses WHERE token_id=?", (token_id,)).fetchone()
        return int(row[0]) if row else 0

    # checking
    def check(self, token: Token | str | None, req: Request, *, consume: bool = True) -> Decision:
        """Every caveat must hold. ``consume`` counts this as a use when it passes."""
        if not token:
            return Decision(False, "No capability token: this step needs the user's approval first.")
        try:
            tok = Token.parse(token) if isinstance(token, str) else token
        except CapabilityError as e:
            return Decision(False, str(e))
        fp = tok.fingerprint
        if not self._signature_ok(tok):
            return Decision(False, "The token's signature is wrong (it was altered).", fp)
        recipients = {str(r).strip().lower() for r in req.recipients if str(r).strip()}
        max_uses: Optional[int] = None
        for c in tok.caveats:
            name, _, v = parse_caveat(c)
            if name == "tool" and req.tool != v:
                return Decision(False, f"The token is for {v}, not {req.tool}.", fp)
            if name == "merchant" and not _host_within(req.merchant, v):
                return Decision(False, f"The token is for {v}, not {req.merchant or 'an unnamed merchant'}.", fp)
            if name == "currency" and req.currency.strip().upper() != v:
                return Decision(False, f"The token is for {v}, not {req.currency or 'an unnamed currency'}.", fp)
            if name == "max_amount" and (req.amount is None or round(float(req.amount), 2) > float(v)):
                return Decision(False, f"The amount {req.amount} is over the approved {v}.", fp)
            if name == "expires" and self._clock() >= int(v):
                return Decision(False, "The token expired.", fp)
            if name == "recipients" and (not recipients or not recipients <= set(v.split(","))):
                extra = sorted(recipients - set(v.split(","))) or ["(none named)"]
                return Decision(False, "Not approved for " + ", ".join(extra) + ".", fp)
            if name == "uses":
                max_uses = int(v) if max_uses is None else min(max_uses, int(v))
        with self._lock:
            used = self.uses(tok.id)
            if max_uses is not None and used >= max_uses:
                return Decision(False, f"The token was already used {used} time(s).", fp)
            if consume:
                self._db.execute("INSERT INTO cap_uses (token_id, uses) VALUES (?, 1) "
                                 "ON CONFLICT(token_id) DO UPDATE SET uses = uses + 1", (tok.id,))
                self._db.commit()
        return Decision(True, "", fp)

    def close(self) -> None:
        self._db.close()


def payment_token(gate: CapabilityGate, *, tool: str, merchant: str, amount: float, currency: str,
                  ttl_s: int = 600, now: Optional[float] = None) -> Token:
    """The single-use token an approved payment gets: that merchant, at most that
    amount, in that currency, once, for ``ttl_s`` seconds (23.4's "capped single-use
    token")."""
    t = (now if now is not None else time.time()) + ttl_s
    return gate.mint(caveat("tool", tool), caveat("merchant", merchant), caveat("max_amount", amount),
                     caveat("currency", currency), caveat("expires", t), caveat("uses", 1))


# ── wiring into the executor (Phase 23.2) ────────────────────────────────────
#
# A tool that moves money declares ``tool.money = fn(args) -> Request``. The
# executor (:meth:`ToolRegistry.execute`) then refuses to run it unless a token
# covers that exact request: no token means no submit. Tokens come from two places:
#
# * a **grant** — the server mints a single-use :func:`payment_token` right after
#   the user's fingerprint-signed approval of that exact call (tool + args) and
#   parks it here for the executor to take; nothing else can mint one;
# * **held** tokens — standing tokens a turn carries (a contextvar). A sub-agent
#   gets only attenuated copies (:func:`for_child`: shorter expiry, one use), and
#   routines and watchers start with none, so they can't pay at all.

import contextvars as _cv

_grants: dict[str, tuple[Token, float]] = {}
_grants_lock = threading.Lock()
_held: _cv.ContextVar[tuple] = _cv.ContextVar("namma_capabilities_held", default=())
_gate: Optional[CapabilityGate] = None
_gate_lock = threading.Lock()


def get_gate() -> CapabilityGate:
    """The process's gate (root key in the data dir); tests swap it with :func:`set_gate`."""
    global _gate
    with _gate_lock:
        if _gate is None:
            from namma_agent.config import data_dir
            _gate = CapabilityGate(Path(data_dir()) / "capabilities")
        return _gate


def set_gate(gate: Optional[CapabilityGate]) -> None:
    global _gate
    with _gate_lock:
        _gate = gate


def _call_key(tool: str, args: dict) -> str:
    from namma_agent.core.approval_signing import action_hash
    return action_hash({"tool": tool, "args": args or {}})


def grant(tool: str, args: dict, token: Token, ttl_s: float = 600) -> None:
    """Park a token minted for this exact call until the executor takes it."""
    with _grants_lock:
        now = time.time()
        for k in [k for k, (_, exp) in _grants.items() if exp < now]:
            _grants.pop(k, None)
        _grants[_call_key(tool, args)] = (token, now + ttl_s)


def take(tool: str, args: dict) -> Optional[Token]:
    with _grants_lock:
        item = _grants.pop(_call_key(tool, args), None)
    if item is None or item[1] < time.time():
        return None
    return item[0]


def hold(tokens: Iterable[Token]):
    """Make ``tokens`` the current turn's standing tokens (returns a reset handle)."""
    return _held.set(tuple(tokens))


def release(handle) -> None:
    _held.reset(handle)


def held() -> tuple:
    return _held.get()


def for_child(ttl_s: int = 600, now: Optional[float] = None) -> list[Token]:
    """The held tokens, attenuated for a sub-agent: expiring within ``ttl_s`` and
    usable once. A caveat the parent already has that is tighter stays (attenuation
    can only narrow), so a child never gets more than its parent."""
    t = int((now if now is not None else time.time()) + ttl_s)
    out = []
    for tok in held():
        extra = []
        if all(_narrower("expires", str(t), old) for old in tok.values("expires")):
            extra.append(caveat("expires", t))
        if not tok.values("uses"):
            extra.append(caveat("uses", 1))
        try:
            out.append(attenuate(tok, *extra))
        except CapabilityError:
            out.append(tok)        # already tighter than what we'd add
    return out


def enforce(tool_name: str, req: Request, args: dict, gate: Optional[CapabilityGate] = None,
            ) -> tuple[bool, dict]:
    """The executor's check for a money tool: a granted token for this call, or a
    held one that covers it. Returns (allowed, audit line)."""
    gate = gate or get_gate()
    candidates = [t for t in (take(tool_name, args),) if t is not None] + list(held())
    last = Decision(False, "No capability token: this payment needs the user's fingerprint "
                           "approval first, and nothing approved it.")
    for tok in candidates:
        d = gate.check(tok, req, consume=False)
        if d.ok:
            d = gate.check(tok, req, consume=True)
            if d.ok:
                return True, d.audit(req)
        last = d
    return False, last.audit(req)
