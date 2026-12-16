"""The typed vault (Phase 17.5, plan A1): logins, cards, one-time-code seeds and
cookies the agent can USE without ever SEEING them.

* Entries live in the secret store (:mod:`namma_agent.core.secrets`, the OS
  credential vault or the encrypted file vault), one blob per entry. A small
  index next to it (``vault.index.json``) holds only what the UI may show:
  handle, type, domain, a masked username, and the fill history.
* The model sees **handles** — ``vault://amazon.in/login`` — via ``vault_list``,
  and passes ``vault://amazon.in/login#password`` to ``browser_fill``. The
  browser resolves the handle only after the action gate approved the fill.
* **Domain binding**: a value is filled only on an HTTPS page whose registered
  domain (eTLD+1) is the entry's, and only into the top-level frame — never an
  iframe. Every refusal is recorded with its reason.
* **No CVC**: a card entry never stores a security code (it's typed by the user).
* Every value is masked out of tool results, page text, OCR and logs by the
  secrets redaction map (``***vault://…#password***``).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import struct
import threading
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from namma_agent.core.logger import logger
from namma_agent.core.policy import registrable_domain

TYPES = ("login", "card", "totp", "cookies")
#: Fields ``browser_fill`` may ask for, per entry type.
FILL_FIELDS = {
    "login": ("username", "password"),
    "card": ("number", "expiry", "exp_month", "exp_year", "name"),
    "totp": ("code",),
    "cookies": (),
}
#: Fields that are secret (masked everywhere). Usernames and card names aren't.
SECRET_FIELDS = {"login": ("password",), "card": ("number",), "totp": ("seed",),
                 "cookies": ()}
_CVC_KEYS = re.compile(r"^(cvc|cvv|cvv2|csc|cid|security_?code|card_?code)$", re.I)
_HANDLE_RE = re.compile(r"^vault://([^/#\s]+)/([a-z0-9]+(?:-\d+)?)(?:#([a-z_]+))?$")
_MAX_FILLS = 20


class VaultError(ValueError):
    """Bad input to the vault (shown to the user)."""


class VaultRefusal(PermissionError):
    """A fill the vault refused (wrong domain, not HTTPS, an iframe …)."""


def is_handle(value: Any) -> bool:
    return isinstance(value, str) and value.strip().startswith("vault://")


def parse_handle(value: str) -> tuple[str, str]:
    """``vault://amazon.in/login#password`` → (``vault://amazon.in/login``, ``password``)."""
    m = _HANDLE_RE.match((value or "").strip())
    if not m:
        raise VaultError(f"not a vault handle: {value!r}")
    return f"vault://{m.group(1)}/{m.group(2)}", m.group(3) or ""


def _mask(s: str) -> str:
    s = s or ""
    if "@" in s:
        name, _, dom = s.partition("@")
        return (name[:1] + "•••@" + dom) if name else "•••@" + dom
    return (s[:2] + "•••") if len(s) > 3 else "•••"


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def _luhn_ok(num: str) -> bool:
    total, alt = 0, False
    for ch in reversed(num):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def totp_code(seed: str, at: Optional[float] = None, digits: int = 6, step: int = 30) -> str:
    """RFC 6238 (SHA-1, 30 s, 6 digits) from a base32 seed."""
    key = base64.b32decode(re.sub(r"\s", "", seed).upper() + "=" * (-len(re.sub(r"\s", "", seed)) % 8))
    counter = int((time.time() if at is None else at) // step)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def _norm_domain(raw: str) -> str:
    raw = (raw or "").strip().lower()
    if "://" in raw:
        raw = urlparse(raw).hostname or ""
    raw = raw.split("/")[0].split(":")[0].lstrip(".")
    if raw == "localhost":                       # a test shop on this computer
        return raw
    if not raw or "." not in raw or " " in raw:
        raise VaultError("give the site's domain, e.g. amazon.in")
    return registrable_domain(raw)


def check_binding(domains: list[str], page_url: str, top_frame: bool) -> str:
    """Why a value may NOT be filled on this page ("" when it may)."""
    try:
        u = urlparse(page_url or "")
    except ValueError:
        return "the page address couldn't be read"
    if u.scheme != "https":
        return f"the page isn't HTTPS ({u.scheme or 'no scheme'})"
    host = (u.hostname or "").lower()
    page = registrable_domain(host)
    if not any(page == registrable_domain(d) for d in domains):
        return f"the page is on {page or host or 'an unknown site'}, the entry is for {', '.join(domains)}"
    if not top_frame:
        return "the field is inside an embedded frame, not the page itself"
    return ""


class Vault:
    """Typed entries over a :class:`SecretStore`. Thread-safe."""

    def __init__(self, store=None, index_path: Optional[Path] = None):
        if store is None:
            from namma_agent.core.secrets import get_store
            store = get_store()
        self.store = store
        if index_path is None:
            index_path = Path(getattr(store, "_dir", ".")) / "vault.index.json"
        self.index_path = Path(index_path)
        self._lock = threading.Lock()

    # -- index (no secret values) ---------------------------------------------

    def _load(self) -> dict:
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_name(self.index_path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self.index_path)

    @staticmethod
    def _key(handle: str) -> str:
        from namma_agent.core.secrets import VAULT_PREFIX
        return VAULT_PREFIX + hashlib.sha256(handle.encode("utf-8")).hexdigest()[:24].upper()

    # -- entries -------------------------------------------------------------

    def add(self, kind: str, data: dict) -> dict:
        """Validate and store one entry; returns its public record (handle …)."""
        kind = (kind or "").strip().lower()
        entry, domains, public = self._build(kind, data)
        with self._lock:
            idx = self._load()
            handle = self._free_handle(idx, kind, entry, domains)
            if not self.store.set(self._key(handle), json.dumps(entry)):
                raise VaultError("the secret store refused the entry")
            idx[handle] = {"handle": handle, "type": kind, "domains": domains,
                           "created": time.time(), "fills": [], **public}
            self._save(idx)
        _changed()
        logger.info("[vault] added %s", handle)
        return idx[handle]

    def update(self, handle: str, data: dict) -> dict:
        """Change an entry. A blank secret field (password, number, seed, cookies)
        keeps the stored one, so the form never has to show it. The handle stays
        unless the site (or a card's last four) changed; the fill history moves with it."""
        with self._lock:
            idx = self._load()
            meta = idx.get(handle)
        if meta is None:
            raise VaultError(f"no vault entry {handle}")
        old = self._entry(handle)
        kind = meta["type"]
        merged = self._as_input(kind, old)
        for k, v in (data or {}).items():
            if k == "type":
                continue
            if isinstance(v, str) and not v.strip() and k in {*SECRET_FIELDS.get(kind, ()), "cookies"}:
                continue                                    # blank secret: keep
            merged[k] = v
        entry, domains, public = self._build(kind, merged)
        with self._lock:
            idx = self._load()
            meta = idx.pop(handle)
            new = handle if self._base(kind, entry, domains) == self._base_of(handle) \
                else self._free_handle(idx, kind, entry, domains)
            if not self.store.set(self._key(new), json.dumps(entry)):
                idx[handle] = meta
                raise VaultError("the secret store refused the entry")
            if new != handle:
                self.store.delete(self._key(handle))
            for k in ("username", "label", "last4", "expiry", "identity", "count"):
                meta.pop(k, None)
            idx[new] = {**meta, "handle": new, "domains": domains, "updated": time.time(), **public}
            self._save(idx)
        _changed()
        logger.info("[vault] updated %s%s", handle, f" → {new}" if new != handle else "")
        return idx[new]

    @staticmethod
    def _as_input(kind: str, e: dict) -> dict:
        if kind == "login":
            return {"domain": e.get("domain"), "username": e.get("username"),
                    "password": e.get("password")}
        if kind == "card":
            return {"number": e.get("number"), "expiry": e.get("expiry"),
                    "name": e.get("name"), "domains": e.get("domains")}
        if kind == "totp":
            return {"domain": e.get("domain"), "seed": e.get("seed"), "label": e.get("label")}
        return {"domain": e.get("domain"), "identity": e.get("identity"),
                "cookies": e.get("cookies")}

    @staticmethod
    def _base(kind: str, entry: dict, domains: list) -> str:
        return (f"vault://card/{entry['number'][-4:]}" if kind == "card"
                else f"vault://{domains[0]}/{kind}")

    @staticmethod
    def _base_of(handle: str) -> str:
        return re.sub(r"-\d+$", "", handle)

    def _free_handle(self, idx: dict, kind: str, entry: dict, domains: list) -> str:
        base = self._base(kind, entry, domains)
        handle, n = base, 2
        while handle in idx:
            handle, n = f"{base}-{n}", n + 1
        return handle

    def _build(self, kind: str, data: dict) -> tuple[dict, list, dict]:
        """Validate one entry's fields: (stored entry, domains, public metadata)."""
        if kind not in TYPES:
            raise VaultError(f"type must be one of {', '.join(TYPES)}")
        data = dict(data or {})
        bad = [k for k in data if _CVC_KEYS.match(str(k))]
        if bad:
            raise VaultError("a card's security code (CVC) is never stored — you type it "
                             "yourself at checkout")
        entry: dict = {"type": kind}
        if kind == "login":
            entry["domain"] = _norm_domain(data.get("domain", ""))
            entry["username"] = str(data.get("username") or "").strip()
            entry["password"] = str(data.get("password") or "")
            if not entry["password"]:
                raise VaultError("a login needs a password")
            domains, public = [entry["domain"]], {"username": _mask(entry["username"])}
        elif kind == "card":
            num = _digits(str(data.get("number") or ""))
            if not 12 <= len(num) <= 19 or not _luhn_ok(num):
                raise VaultError("that card number isn't valid")
            exp = str(data.get("expiry") or "").strip()
            m = re.match(r"^(\d{1,2})\s*/\s*(\d{2}|\d{4})$", exp)
            if not m or not 1 <= int(m.group(1)) <= 12:
                raise VaultError("expiry must look like MM/YY")
            raw_domains = data.get("domains") or data.get("domain") or []
            if isinstance(raw_domains, str):
                raw_domains = [d for d in re.split(r"[,\s]+", raw_domains) if d]
            domains = sorted({_norm_domain(d) for d in raw_domains})
            if not domains:
                raise VaultError("say which sites may use this card (e.g. amazon.in)")
            yy = m.group(2)[-2:]
            entry.update(number=num, exp_month=m.group(1).zfill(2), exp_year=yy,
                         expiry=f"{m.group(1).zfill(2)}/{yy}",
                         name=str(data.get("name") or "").strip(), domains=domains)
            public = {"last4": num[-4:], "expiry": entry["expiry"]}
        elif kind == "totp":
            entry["domain"] = _norm_domain(data.get("domain", ""))
            seed = re.sub(r"\s", "", str(data.get("seed") or "")).upper()
            try:
                totp_code(seed)
            except (ValueError, base64.binascii.Error) as exc:
                raise VaultError("that one-time-code seed isn't valid base32") from exc
            entry["seed"], domains = seed, [entry["domain"]]
            entry["label"] = str(data.get("label") or "").strip()
            public = {"label": entry["label"]}
        else:  # cookies
            entry["domain"] = _norm_domain(data.get("domain", ""))
            entry["identity"] = str(data.get("identity") or "default").strip() or "default"
            cookies = data.get("cookies")
            if isinstance(cookies, str):
                try:
                    cookies = json.loads(cookies)
                except ValueError as exc:
                    raise VaultError("cookies must be a JSON list") from exc
            if not isinstance(cookies, list) or not cookies:
                raise VaultError("cookies must be a non-empty JSON list")
            clean = []
            for c in cookies:
                if not isinstance(c, dict) or not c.get("name"):
                    raise VaultError("each cookie needs a name and value")
                cd = str(c.get("domain") or entry["domain"]).lstrip(".").lower()
                if registrable_domain(cd) != entry["domain"]:
                    raise VaultError(f"cookie {c['name']!r} is for {cd}, not {entry['domain']}")
                clean.append({"name": str(c["name"]), "value": str(c.get("value") or ""),
                              "domain": cd, "path": str(c.get("path") or "/")})
            entry["cookies"], domains = clean, [entry["domain"]]
            public = {"identity": entry["identity"], "count": len(clean)}
        return entry, domains, public

    def list(self) -> list[dict]:
        return sorted(self._load().values(), key=lambda e: e.get("handle", ""))

    def handles(self) -> list[dict]:
        """What the model may see: handle, type, domains, masked username, fields."""
        out = []
        for e in self.list():
            out.append({k: e[k] for k in ("handle", "type", "domains", "username", "label",
                                          "last4", "identity") if e.get(k)}
                       | {"fields": list(FILL_FIELDS.get(e["type"], ()))})
        return out

    def delete(self, handle: str) -> bool:
        with self._lock:
            idx = self._load()
            if handle not in idx:
                return False
            self.store.delete(self._key(handle))
            del idx[handle]
            self._save(idx)
        _changed()
        return True

    def _entry(self, handle: str) -> dict:
        raw = self.store.get(self._key(handle))
        if not raw:
            raise VaultError(f"no vault entry {handle}")
        return json.loads(raw)

    # -- use -------------------------------------------------------------------

    def resolve(self, value: str, page_url: str, top_frame: bool = True) -> str:
        """The secret for ``vault://…#field`` on this page, or :class:`VaultRefusal`
        (recorded in the entry's fill history either way)."""
        handle, fld = parse_handle(value)
        meta = self._load().get(handle)
        if meta is None:
            raise VaultError(f"no vault entry {handle} — vault_list shows the handles")
        kind = meta["type"]
        fld = fld or ("password" if kind == "login" else "code" if kind == "totp"
                      else "number" if kind == "card" else "")
        if fld not in FILL_FIELDS.get(kind, ()):
            raise VaultError(f"{handle} has no field {fld!r} (fields: "
                             f"{', '.join(FILL_FIELDS.get(kind, ())) or 'none'})")
        why = check_binding(meta["domains"], page_url, top_frame)
        if why:
            self.record_fill(handle, page_url, fld, False, why)
            raise VaultRefusal(f"Refused to fill {handle}#{fld}: {why}.")
        entry = self._entry(handle)
        secret = totp_code(entry["seed"]) if fld == "code" else str(entry.get(fld) or "")
        self.record_fill(handle, page_url, fld, True, "")
        return secret

    def cookies_for(self, handle: str) -> list[dict]:
        meta = self._load().get(handle)
        if meta is None or meta["type"] != "cookies":
            raise VaultError(f"{handle} isn't a cookies entry")
        entry = self._entry(handle)
        self.record_fill(handle, f"https://{entry['domain']}/", "cookies", True, "")
        return [{**c, "secure": True, "httpOnly": True, "sameSite": "Lax"} for c in entry["cookies"]]

    def record_fill(self, handle: str, url: str, fld: str, ok: bool, reason: str) -> None:
        with self._lock:
            idx = self._load()
            if handle not in idx:
                return
            host = ""
            try:
                host = urlparse(url or "").hostname or ""
            except ValueError:
                pass
            fills = idx[handle].setdefault("fills", [])
            fills.insert(0, {"at": time.time(), "domain": host, "field": fld, "ok": ok,
                             "reason": reason})
            del fills[_MAX_FILLS:]
            self._save(idx)
        if not ok:
            logger.warning("[vault] refused %s#%s on %s: %s", handle, fld, host, reason)

    # -- masking ---------------------------------------------------------------

    def redaction_pairs(self) -> list[tuple[str, str]]:
        """(secret value, ``vault://…#field``) for the secrets redaction map."""
        pairs: list[tuple[str, str]] = []
        for meta in self.list():
            try:
                entry = self._entry(meta["handle"])
            except (VaultError, ValueError):
                continue
            for fld in SECRET_FIELDS.get(meta["type"], ()):
                v = str(entry.get(fld) or "")
                if len(v) >= 4:
                    pairs.append((v, f"{meta['handle']}#{fld}"))
                    if fld == "number":   # the card number as pages print it
                        pairs.append((" ".join(v[i:i + 4] for i in range(0, len(v), 4)),
                                      f"{meta['handle']}#{fld}"))
            for c in entry.get("cookies") or []:
                if len(c.get("value") or "") >= 8:
                    pairs.append((c["value"], f"{meta['handle']}#cookie"))
        return pairs


_VAULT: Optional[Vault] = None
_VAULT_LOCK = threading.Lock()


def get_vault() -> Vault:
    global _VAULT
    with _VAULT_LOCK:
        if _VAULT is None:
            _VAULT = Vault()
        return _VAULT


def set_vault(vault: Optional[Vault]) -> None:
    global _VAULT
    with _VAULT_LOCK:
        _VAULT = vault
    _changed()


def current_vault() -> Optional[Vault]:
    """The vault if one was built (redaction never builds it — no I/O storms)."""
    return _VAULT


def _changed() -> None:
    from namma_agent.core.secrets import refresh_redaction
    refresh_redaction()


# ── filling a page (the browser controller calls this on its own thread) ─────

def secure_fill(page, selector: str, value: str, vault: Optional[Vault] = None) -> dict:
    """Fill ``selector`` on ``page`` with ``value``; a vault handle is resolved here,
    after the gate, with domain binding and the top-frame rule. Returns what
    happened, never the secret."""
    from namma_agent.core.page_snapshot import in_frame, ref_of
    if ref_of(selector):
        # A ref from browser_read: page-wide, so say which frame it is in from the
        # ref itself (``f1e3`` is inside an embedded frame) — the top-frame rule
        # for vault values must hold for refs too.
        loc = page.locator(selector)
        if loc.count() == 0:
            raise LookupError(f"{ref_of(selector)} isn't on the page any more; call browser_read again")
        in_top = not in_frame(selector)
        if is_handle(value):
            v = vault or get_vault()
            secret = v.resolve(value, page.url, top_frame=in_top)
            loc.first.fill(secret)
            return {"filled": selector, "from": value.split("#")[0], "url": page.url}
        loc.first.fill(value)
        return {"filled": selector, "url": page.url, **({"frame": True} if not in_top else {})}
    loc = page.main_frame.locator(selector)
    in_top = loc.count() > 0
    if not in_top:
        in_frame = any(f.locator(selector).count() > 0 for f in page.frames
                       if f is not page.main_frame)
        if not in_frame:
            raise LookupError(f"no field matches {selector!r} on this page")
    if is_handle(value):
        v = vault or get_vault()
        secret = v.resolve(value, page.url, top_frame=in_top)
        loc.first.fill(secret)
        return {"filled": selector, "from": value.split("#")[0], "url": page.url}
    if not in_top:   # plain text may go into an embedded editor; vault values never
        frame = next(f for f in page.frames
                     if f is not page.main_frame and f.locator(selector).count() > 0)
        frame.locator(selector).first.fill(value)
        return {"filled": selector, "url": page.url, "frame": True}
    loc.first.fill(value)
    return {"filled": selector, "url": page.url}
