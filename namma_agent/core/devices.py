"""Linked devices — the multi-device gateway (Phase 8).

One Namma Agent instance (a desktop, a home server, an Oracle free-tier VM) is
the brain; phones, other desktops and the web are *clients* of it. Each client
is a **linked device** with its own revocable access key, WhatsApp-style:

* The owner opens *Settings → Devices* (or runs ``namma devices pair``, or
  sends ``/pair`` on Telegram) and gets a short **pairing code** plus a QR that
  carries ``namma://pair?url=<server>&code=<code>``.
* The new device posts the code to ``POST /api/devices/pair`` and receives its
  own **device key** (``nmd_…``). Only a SHA-256 of the key is stored, so a
  leaked database never leaks a usable key.
* Every later request carries the key (``Authorization: Bearer``,
  ``X-Namma-Token`` or ``?token=``). Revoking the device kills the key at once.

Pairing codes are single-use, expire after 10 minutes, and pairing attempts are
rate-limited per client address so the code space can't be brute-forced.

The same store keeps a small **notification inbox**: proactive messages
(routines, watchers, reminders, ``send_message``) land here as the ``app``
channel, so a phone that was asleep picks them up the next time it syncs.

Stdlib only (sqlite3 + secrets + hashlib).
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

# Unambiguous alphabet (no 0/O, 1/I/L) — codes are read off a screen and typed.
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_TTL_S = 600            # a pairing code lives 10 minutes
MAX_PENDING_CODES = 5       # at most this many unused codes at once
_FAIL_WINDOW_S = 60         # pairing-attempt rate limit: per address …
_FAIL_LIMIT = 8             # … this many failures per window
TOKEN_PREFIX = "nmd_"
INBOX_KEEP = 500            # newest notifications kept
PLATFORMS = ("android", "ios", "desktop", "web", "cli", "other")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def format_code(code: str) -> str:
    """``K7QM3XPD`` → ``K7QM-3XPD`` for display."""
    c = normalize_code(code)
    return f"{c[:4]}-{c[4:]}" if len(c) == 8 else c


def normalize_code(code: str) -> str:
    """Accept what people actually type: lower case, spaces, dashes."""
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())


class DeviceStore:
    """Linked devices + pairing codes + the app notification inbox."""

    def __init__(self, path: Optional[Path] = None):
        if path is None:
            from namma_agent.config import data_dir
            path = Path(data_dir()) / "devices.sqlite3"
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        # timeout: the CLI (`namma devices pair`) and the server share this file.
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS devices (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                platform TEXT NOT NULL DEFAULT 'other',
                token_hash TEXT NOT NULL UNIQUE,
                created REAL NOT NULL,
                last_seen REAL,
                last_ip TEXT DEFAULT '',
                app_version TEXT DEFAULT '',
                revoked INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS pairing_codes (
                code_hash TEXT PRIMARY KEY,
                label TEXT NOT NULL DEFAULT '',
                expires REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created REAL NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL DEFAULT 'message',
                session_id TEXT DEFAULT ''
            );
        """)
        # Phase 20: a nudge carries its id, category, why and urgency for the app
        # (feedback buttons, lock-screen card, spoken nudges). Older stores lack it.
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(notifications)")}
        if "meta" not in cols:
            self._conn.execute("ALTER TABLE notifications ADD COLUMN meta TEXT DEFAULT ''")
        self._conn.commit()
        self._fails: dict[str, list[float]] = {}
        # token_hash -> (device_id, cached_at) — keeps the auth check off disk.
        self._auth_cache: dict[str, tuple[str, float]] = {}
        self._seen_flush: dict[str, float] = {}

    # ── pairing codes ────────────────────────────────────────────────────

    # Codes live in the database (hashed) so a code minted by the CLI in
    # another process (`namma devices pair`) redeems against the running server.

    def _prune_codes(self, now: Optional[float] = None) -> None:
        self._conn.execute("DELETE FROM pairing_codes WHERE expires <= ?", (now or time.time(),))

    def create_code(self, label: str = "") -> dict:
        """Mint a single-use pairing code. Returns ``{code, display, expires_at, ttl}``."""
        with self._lock:
            now = time.time()
            self._prune_codes(now)
            rows = self._conn.execute("SELECT code_hash FROM pairing_codes ORDER BY expires").fetchall()
            for r in rows[: max(0, len(rows) - MAX_PENDING_CODES + 1)]:
                self._conn.execute("DELETE FROM pairing_codes WHERE code_hash=?", (r[0],))
            code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
            self._conn.execute("INSERT OR REPLACE INTO pairing_codes VALUES (?,?,?)",
                               (_hash(code), label.strip()[:60], now + CODE_TTL_S))
            self._conn.commit()
            return {"code": code, "display": format_code(code),
                    "expires_at": now + CODE_TTL_S, "ttl": CODE_TTL_S}

    def pending_codes(self) -> int:
        with self._lock:
            self._prune_codes()
            self._conn.commit()
            return int(self._conn.execute("SELECT COUNT(*) FROM pairing_codes").fetchone()[0])

    def _take_code(self, code: str) -> Optional[dict]:
        """Consume a code (single use). None when wrong or expired."""
        c = normalize_code(code)
        if not c:
            return None
        h = _hash(c)
        row = self._conn.execute("SELECT label, expires FROM pairing_codes WHERE code_hash=?",
                                 (h,)).fetchone()
        self._conn.execute("DELETE FROM pairing_codes WHERE code_hash=?", (h,))
        self._conn.commit()
        if not row or row[1] <= time.time():
            return None
        return {"label": row[0] or ""}

    def rate_limited(self, address: str) -> bool:
        with self._lock:
            now = time.time()
            hits = [t for t in self._fails.get(address, []) if now - t < _FAIL_WINDOW_S]
            self._fails[address] = hits
            return len(hits) >= _FAIL_LIMIT

    def _note_fail(self, address: str) -> None:
        self._fails.setdefault(address, []).append(time.time())

    def redeem(self, code: str, name: str, platform: str = "other",
               address: str = "", app_version: str = "") -> tuple[Optional[dict], str]:
        """Exchange a pairing code for a device key.

        Returns ``(result, error)``. ``result`` is ``{token, device}`` — the
        plaintext key is shown exactly once, here."""
        with self._lock:
            if self.rate_limited(address):
                return None, "Too many attempts. Wait a minute and try again."
            entry = self._take_code(code)
            if entry is None:
                self._note_fail(address)
                return None, "That pairing code is wrong or has expired. Create a new one."
            platform = (platform or "other").strip().lower()
            if platform not in PLATFORMS:
                platform = "other"
            name = (name or "").strip()[:60] or entry.get("label") or f"{platform.title()} device"
            token = TOKEN_PREFIX + secrets.token_urlsafe(32)
            did = uuid.uuid4().hex[:12]
            now = time.time()
            self._conn.execute(
                "INSERT INTO devices (id, name, platform, token_hash, created, last_seen,"
                " last_ip, app_version) VALUES (?,?,?,?,?,?,?,?)",
                (did, name, platform, _hash(token), now, now, address[:64], app_version[:32]))
            self._conn.commit()
            return {"token": token, "device": self.get(did)}, ""

    # ── devices ──────────────────────────────────────────────────────────

    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        return {"id": r["id"], "name": r["name"], "platform": r["platform"],
                "created": r["created"], "last_seen": r["last_seen"],
                "last_ip": r["last_ip"] or "", "app_version": r["app_version"] or "",
                "revoked": bool(r["revoked"])}

    def get(self, device_id: str) -> Optional[dict]:
        with self._lock:
            r = self._conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
            return self._row(r) if r else None

    def list(self, include_revoked: bool = False) -> list[dict]:
        with self._lock:
            sql = "SELECT * FROM devices"
            if not include_revoked:
                sql += " WHERE revoked=0"
            rows = self._conn.execute(sql + " ORDER BY created DESC").fetchall()
            return [self._row(r) for r in rows]

    def count(self) -> int:
        with self._lock:
            return int(self._conn.execute(
                "SELECT COUNT(*) FROM devices WHERE revoked=0").fetchone()[0])

    def ever_linked(self) -> bool:
        """True once any device was ever linked — revoked ones included, so
        revoking a lost phone never re-opens a server that had no master token."""
        with self._lock:
            return self._conn.execute("SELECT 1 FROM devices LIMIT 1").fetchone() is not None

    def rename(self, device_id: str, name: str) -> bool:
        name = (name or "").strip()[:60]
        if not name:
            return False
        with self._lock:
            cur = self._conn.execute("UPDATE devices SET name=? WHERE id=? AND revoked=0",
                                     (name, device_id))
            self._conn.commit()
            return cur.rowcount > 0

    def revoke(self, device_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("UPDATE devices SET revoked=1 WHERE id=? AND revoked=0",
                                     (device_id,))
            self._conn.commit()
            # Drop every cached auth for it — the key dies now, not in a minute.
            for h in [h for h, (d, _) in self._auth_cache.items() if d == device_id]:
                self._auth_cache.pop(h, None)
            return cur.rowcount > 0

    def authenticate(self, token: Optional[str], address: str = "") -> Optional[dict]:
        """Resolve a device key to its (non-revoked) device, or None.
        Records last-seen (throttled to one write a minute per device)."""
        token = (token or "").strip()
        if not token.startswith(TOKEN_PREFIX):
            return None
        h = _hash(token)
        now = time.time()
        with self._lock:
            cached = self._auth_cache.get(h)
            if cached and now - cached[1] < 60:
                did = cached[0]
            else:
                r = self._conn.execute(
                    "SELECT id FROM devices WHERE token_hash=? AND revoked=0", (h,)).fetchone()
                if not r:
                    self._auth_cache.pop(h, None)
                    return None
                did = r["id"]
                self._auth_cache[h] = (did, now)
            if now - self._seen_flush.get(did, 0) > 60:
                self._seen_flush[did] = now
                self._conn.execute("UPDATE devices SET last_seen=?, last_ip=? WHERE id=?",
                                   (now, (address or "")[:64], did))
                self._conn.commit()
            return {"id": did}

    # ── notification inbox (the "app" channel) ───────────────────────────

    def push(self, body: str, title: str = "", kind: str = "message",
             session_id: str = "", meta: Optional[dict] = None) -> int:
        body = (body or "").strip()
        if not body:
            return 0
        if not title:
            first, _, rest = body.partition("\n")
            # "📋 Morning brief\n\n…" (routines/watchers) → title + body.
            if rest.strip() and len(first) <= 80:
                title, body = first.strip(), rest.strip()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO notifications (created, title, body, kind, session_id, meta)"
                " VALUES (?,?,?,?,?,?)",
                (time.time(), title[:120], body[:8000], kind[:24], session_id or "",
                 json.dumps(meta) if meta else ""))
            nid = int(cur.lastrowid)
            self._conn.execute("DELETE FROM notifications WHERE id <= ?", (nid - INBOX_KEEP,))
            self._conn.commit()
            return nid

    def inbox(self, after: int = 0, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM notifications WHERE id > ? ORDER BY id DESC LIMIT ?",
                (int(after or 0), max(1, min(int(limit or 50), 200)))).fetchall()
            out = []
            for r in rows:
                item = {"id": r["id"], "created": r["created"], "title": r["title"],
                        "body": r["body"], "kind": r["kind"], "session_id": r["session_id"] or ""}
                try:
                    meta = json.loads(r["meta"]) if r["meta"] else None
                except ValueError:
                    meta = None
                if isinstance(meta, dict):
                    item["meta"] = meta
                out.append(item)
            return out

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class AppInboxChannel:
    """The phone-app inbox as a CommsManager channel: anything broadcast to
    the user (routines, watchers, reminders, send_message) is also queued here
    while at least one device is linked."""

    def __init__(self, store: Optional[DeviceStore]):
        self._store = store

    @property
    def available(self) -> bool:
        try:
            return bool(self._store is not None and self._store.count() > 0)
        except Exception:  # noqa: BLE001
            return False

    def send(self, text: str, **_kw) -> bool:
        if not self.available or not (text or "").strip():
            return False
        return self._store.push(text) > 0

    def send_nudge(self, title: str, body: str, meta: dict) -> bool:
        """A scored nudge (Phase 20) with what the app needs to act on it."""
        if not self.available or not (body or title or "").strip():
            return False
        kind = "brief" if meta.get("source") == "brief" else "nudge"
        return self._store.push(body or title, title=title, kind=kind, meta=meta) > 0


# ── gateway helpers ──────────────────────────────────────────────────────

def lan_addresses() -> list[str]:
    """Best-effort non-loopback IPv4 addresses of this machine (for the LAN
    pairing URL when no public URL is configured)."""
    import socket

    found: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))   # no packet is sent (UDP)
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                found.append(ip)
        finally:
            s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in found:
                found.append(ip)
    except OSError:
        pass
    return found


def gateway_urls(config: Optional[dict], request_base: str = "") -> dict:
    """The addresses a new device could use to reach this instance.

    ``public`` is ``server.public_url`` (set it for an OCI / VPS / tunnel
    deployment); ``lan`` are this machine's LAN addresses on the bound port;
    ``best`` is what the pairing QR carries."""
    import os

    from namma_agent.config import server_bind

    cfg = config or {}
    # NAMMA_PUBLIC_URL: set by `namma serve --tunnel` (and usable in containers).
    public = (os.environ.get("NAMMA_PUBLIC_URL", "").strip()
              or str((cfg.get("server") or {}).get("public_url") or "").strip()).rstrip("/")
    host, port = server_bind(cfg)
    reachable = host not in ("127.0.0.1", "localhost", "::1")
    lan = [f"http://{ip}:{port}" for ip in lan_addresses()] if reachable else []
    # "Allow phones on this Wi-Fi" (core/lan.py): the desktop engine's extra listener.
    try:
        from namma_agent.core.lan import lan as _lan
        if _lan().running:
            lan = _lan().urls() + [u for u in lan if u not in _lan().urls()]
            reachable = True
    except Exception:  # noqa: BLE001
        pass
    base = (request_base or "").rstrip("/")
    is_local_base = bool(base) and any(x in base for x in ("://127.0.0.1", "://localhost", "://[::1]"))
    best = public or (base if base and not is_local_base else "") or (lan[0] if lan else "")
    return {"public": public, "lan": lan, "best": best, "bound": f"{host}:{port}",
            "reachable": bool(public) or reachable}


def pairing_link(url: str, code: str) -> str:
    from urllib.parse import urlencode
    return "namma://pair?" + urlencode({"url": url, "code": normalize_code(code)})


def pairing_qr_link(url: str, code: str) -> str:
    """What pairing QRs carry: ``<agent>/pair#code=<code>``.

    A plain web address, so *any* camera app opens it (a ``namma://`` link in a
    QR does nothing in most camera apps). The agent serves a small page there
    with an "Open in the app" button; the app's own scanner reads it directly.
    The code sits in the fragment, so it never reaches access logs.
    """
    return f"{url.rstrip('/')}/pair#code={normalize_code(code)}"


def qr_svg_data_uri(data: str) -> str:
    """An SVG data URI for ``data``, or "" when ``segno`` isn't installed
    (the UI then shows the code and link only)."""
    try:
        import segno
    except ImportError:
        return ""
    try:
        return segno.make_qr(data, error="m").svg_data_uri(scale=6, border=2)
    except Exception:  # noqa: BLE001
        return ""


def qr_png_bytes(data: str) -> bytes:
    """PNG bytes of a QR for ``data`` (Telegram /pair), or b"" without segno."""
    try:
        import io

        import segno
    except ImportError:
        return b""
    try:
        buf = io.BytesIO()
        segno.make_qr(data, error="m").save(buf, kind="png", scale=10, border=3)
        return buf.getvalue()
    except Exception:  # noqa: BLE001
        return b""


def qr_terminal(data: str) -> str:
    """A compact text QR for the terminal, or "" without segno.

    Always drawn dark-on-light with explicit ANSI colours: plain block
    characters come out *inverted* on a dark terminal, which many scanners
    can't read.
    """
    try:
        import segno
    except ImportError:
        return ""
    try:
        rows = [list(r) for r in segno.make_qr(data, error="m").matrix_iter(scale=1, border=2)]
    except Exception:  # noqa: BLE001
        return ""
    if os.name == "nt":
        os.system("")  # noqa: S605,S607 — turns on ANSI colours in a classic Windows console
    if len(rows) % 2:
        rows.append([0] * len(rows[0]))
    out = []
    for top, bottom in zip(rows[0::2], rows[1::2]):
        cells = []
        for t, b in zip(top, bottom):
            fg = "30" if t else "97"    # upper half: black or bright white
            bg = "40" if b else "107"   # lower half
            cells.append(f"\x1b[{fg};{bg}m\u2580")
        out.append("".join(cells) + "\x1b[0m")
    return "\n".join(out) + "\n"