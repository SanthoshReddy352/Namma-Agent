"""Fingerprint-signed approvals, server side (Phase 23.1).

The phone holds an EC P-256 key in its Keystore that only works after a
fingerprint, face or screen-lock check (``ApprovalKey.kt``). It registers the
public half here. For a risky step the server issues a challenge — a single-use
nonce bound to the SHA-256 of the exact action — the phone signs

    namma-approval-v1|<nonce>|<action hash hex>

after the biometric check, and :meth:`ApprovalSigner.verify` accepts the approval
only if the nonce is fresh and unused, the action is byte-for-byte the one that
was approved, and the signature is from a registered, unrevoked key.

The action hash is the same as the phone's: keys sorted at every level, compact
separators, UTF-8 (``ApprovalVerifier.canonical`` in Kotlin). Verifying needs the
``cryptography`` package; without it :meth:`verify` refuses with a clear message
rather than letting an unchecked approval through.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

TTL_S = 300
PREFIX = "namma-approval-v1"


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def action_hash(action: dict) -> str:
    return hashlib.sha256(canonical(action).encode("utf-8")).hexdigest()


def message(nonce: str, digest: str) -> str:
    return f"{PREFIX}|{nonce}|{digest}"


def verify_signature(public_key_b64: str, msg: str, signature_b64: str) -> bool:
    """ECDSA P-256 / SHA-256 over ``msg``; the key is X.509 SubjectPublicKeyInfo DER
    and the signature ASN.1 DER, both base64 — exactly what Android's Keystore gives."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = serialization.load_der_public_key(base64.b64decode(public_key_b64))
    if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
        return False
    try:
        key.verify(base64.b64decode(signature_b64), msg.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
        return True
    except InvalidSignature:
        return False


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    device_id: str = ""


class ApprovalSigner:
    """Registered phone keys, open challenges and spent nonces, in one SQLite file
    (or in memory for tests)."""

    def __init__(self, path: Optional[Path] = None, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._lock = threading.Lock()
        target = ":memory:"
        if path is not None:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            target = str(path)
        self._db = sqlite3.connect(target, check_same_thread=False)
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS approval_keys (device_id TEXT PRIMARY KEY, public_key TEXT NOT NULL,
                label TEXT NOT NULL DEFAULT '', created REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS approval_challenges (nonce TEXT PRIMARY KEY, digest TEXT NOT NULL,
                expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS approval_kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        self._db.commit()

    # keys
    def register(self, device_id: str, public_key_b64: str, label: str = "") -> dict:
        """Register (or replace) a phone's approval key. Refuses anything that isn't an
        EC P-256 public key, so a typo can't silently disable signing."""
        try:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec
            key = serialization.load_der_public_key(base64.b64decode(public_key_b64))
            if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
                return {"ok": False, "error": "The approval key must be an EC P-256 public key."}
        except ImportError:
            return {"ok": False, "error": "Install the 'cryptography' package to use signed approvals."}
        except Exception:  # noqa: BLE001
            return {"ok": False, "error": "That isn't a public key."}
        with self._lock:
            self._db.execute("INSERT INTO approval_keys (device_id, public_key, label, created, revoked) "
                             "VALUES (?,?,?,?,0) ON CONFLICT(device_id) DO UPDATE SET public_key=excluded.public_key, "
                             "label=excluded.label, created=excluded.created, revoked=0",
                             (device_id, public_key_b64.strip(), label, self._clock()))
            self._db.commit()
        return {"ok": True, "device_id": device_id}

    def revoke(self, device_id: str) -> bool:
        with self._lock:
            n = self._db.execute("UPDATE approval_keys SET revoked=1 WHERE device_id=?", (device_id,)).rowcount
            self._db.commit()
        return n > 0

    def has_key(self) -> bool:
        return self._db.execute("SELECT 1 FROM approval_keys WHERE revoked=0 LIMIT 1").fetchone() is not None

    def keys(self) -> list[dict]:
        rows = self._db.execute("SELECT device_id, label, created, revoked FROM approval_keys ORDER BY created").fetchall()
        return [{"device_id": r[0], "label": r[1], "created": r[2], "revoked": bool(r[3])} for r in rows]

    # challenges
    def challenge(self, action: dict, ttl_s: int = TTL_S) -> dict:
        nonce = secrets.token_hex(16)
        digest = action_hash(action)
        with self._lock:
            now = self._clock()
            self._db.execute("DELETE FROM approval_challenges WHERE expires < ? AND used = 0", (now - 3600,))
            self._db.execute("INSERT INTO approval_challenges (nonce, digest, expires) VALUES (?,?,?)",
                             (nonce, digest, now + ttl_s))
            self._db.commit()
        return {"nonce": nonce, "hash": digest, "message": message(nonce, digest), "expires": now + ttl_s}

    def verify(self, nonce: str, action: dict, signature_b64: str, device_id: str = "") -> Verdict:
        with self._lock:
            row = self._db.execute("SELECT digest, expires, used FROM approval_challenges WHERE nonce=?",
                                   (nonce,)).fetchone()
            if row is None:
                return Verdict(False, "Unknown approval challenge.")
            digest, expires, used = row
            if used:
                return Verdict(False, "That approval was already used (replayed nonce).")
            if self._clock() > expires:
                return Verdict(False, "The approval expired; ask again.")
            if digest != action_hash(action):
                return Verdict(False, "The action changed after it was approved.")
            q = "SELECT device_id, public_key FROM approval_keys WHERE revoked=0"
            keys = self._db.execute(q + (" AND device_id=?" if device_id else ""),
                                    (device_id,) if device_id else ()).fetchall()
            if not keys:
                return Verdict(False, "No phone approval key is registered.")
            msg = message(nonce, digest)
            try:
                match = next((d for d, k in keys if verify_signature(k, msg, signature_b64)), None)
            except ImportError:
                return Verdict(False, "Install the 'cryptography' package to check signed approvals.")
            except Exception:  # noqa: BLE001 — malformed signature
                match = None
            if match is None:
                return Verdict(False, "The signature doesn't match a registered phone key.")
            self._db.execute("UPDATE approval_challenges SET used=1 WHERE nonce=?", (nonce,))
            self._db.commit()
        return Verdict(True, "", match)

    # which approvals must be signed: "risky" (sends and payments, the default),
    # "all" (every approval card) or "off" (payments still always need one)
    def mode(self) -> str:
        row = self._db.execute("SELECT value FROM approval_kv WHERE key='mode'").fetchone()
        return row[0] if row and row[0] in MODES else "risky"

    def set_mode(self, mode: str) -> str:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        with self._lock:
            self._db.execute("INSERT INTO approval_kv (key, value) VALUES ('mode', ?) ON CONFLICT(key) "
                             "DO UPDATE SET value=excluded.value", (mode,))
            self._db.commit()
        return mode

    def close(self) -> None:
        self._db.close()


MODES = ("risky", "all", "off")
#: Tools that send or act in the owner's name, beyond the ``*_send`` names.
RISKY_TOOLS = frozenset({"gmail_send", "send_sms", "reply_to_notification", "telegram_send",
                         "whatsapp_send", "card_checkout"})


def is_risky(name: str, tool=None) -> bool:
    """Sends and payments: what "risky" signs."""
    return (name in RISKY_TOOLS or name.endswith("_send")
            or bool(getattr(tool, "risky", False)) or getattr(tool, "money", None) is not None)


def needs_signature(name: str, tool, mode: str) -> bool:
    """Whether this approval must be a fingerprint signature from the paired phone.
    A money tool always does, whatever the mode: its capability token is minted only
    from a verified signature."""
    if getattr(tool, "money", None) is not None:
        return True
    if mode == "all":
        return True
    return mode == "risky" and is_risky(name, tool)


_signer: Optional["ApprovalSigner"] = None
_signer_lock = threading.Lock()


def get_signer() -> "ApprovalSigner":
    """The process's key registry (``data/approvals.db``); tests swap it."""
    global _signer
    with _signer_lock:
        if _signer is None:
            from namma_agent.config import data_dir
            _signer = ApprovalSigner(Path(data_dir()) / "approvals.db")
        return _signer


def set_signer(signer: Optional["ApprovalSigner"]) -> None:
    global _signer
    with _signer_lock:
        _signer = signer
