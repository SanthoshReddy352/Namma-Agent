"""Phase 24.7 (Lab: ``open_commerce``): ONDC / Beckn — search, order and track across
open-network sellers through the open protocol instead of scraping closed apps.

Beckn is asynchronous: the agent (a buyer app, "BAP") sends ``search`` to a gateway and
``select`` / ``init`` / ``confirm`` / ``status`` to a seller ("BPP"), each answered at
once with ACK; the real answers arrive later as signed callbacks (``on_search`` …) to
``<agent>/api/beckn/<on_action>``. Every message is signed with the agent's ed25519 key
(``Authorization: Signature keyId="<subscriber>|<key id>|ed25519" …`` over
``(created)``, ``(expires)`` and a BLAKE-512 digest of the body), and every callback's
signature is checked before it's used: against ``trusted_keys`` (a sandbox or a mock)
or the network registry's ``/lookup``.

Money (D-5): the agent never collects or holds it. Orders ask the seller to collect
(``collected_by: BPP``): pay now through the seller's link, or on delivery. Confirming
an order is a destructive, approval-gated step with a preview of what, how much and
where. Live ONDC needs the owner to register as a network participant; until then this
runs against a sandbox or a mock.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Callable, Optional

ACTIONS = ("search", "select", "init", "confirm", "status", "track", "cancel")
CALLBACKS = tuple(f"on_{a}" for a in ACTIONS)
CORE_VERSION = "1.2.0"
SIG_TTL_S = 300
CLOCK_SKEW_S = 60

Poster = Callable[[str, bytes, dict], tuple]   # (url, body, headers) -> (status, json-or-None)


# ── signing (ed25519 over the Beckn signing string) ─────────────────────────

def digest(body: bytes) -> str:
    return base64.b64encode(hashlib.blake2b(body, digest_size=64).digest()).decode()


def signing_string(created: int, expires: int, body: bytes) -> str:
    return f"(created): {created}\n(expires): {expires}\ndigest: BLAKE-512={digest(body)}"


def _private(key_b64: str):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    raw = base64.b64decode(key_b64)
    return Ed25519PrivateKey.from_private_bytes(raw[:32])       # a 64-byte (seed + public) key works too


def _public(key_b64: str):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    return Ed25519PublicKey.from_public_bytes(base64.b64decode(key_b64))


def new_keypair() -> tuple[str, str]:
    """(private, public), base64 of the raw 32-byte keys."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = Ed25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(priv).decode(), base64.b64encode(pub).decode()


def sign(body: bytes, subscriber_id: str, key_id: str, private_key: str, now: Optional[int] = None,
         ttl: int = SIG_TTL_S) -> str:
    created = int(now if now is not None else time.time())
    expires = created + ttl
    sig = base64.b64encode(_private(private_key).sign(signing_string(created, expires, body).encode())).decode()
    return (f'Signature keyId="{subscriber_id}|{key_id}|ed25519",algorithm="ed25519",created="{created}",'
            f'expires="{expires}",headers="(created) (expires) digest",signature="{sig}"')


def parse_signature(header: str) -> dict:
    h = (header or "").strip()
    if h.lower().startswith("signature "):
        h = h[10:]
    return {k: v for k, v in re.findall(r'(\w+)="([^"]*)"', h)}


def verify(header: str, body: bytes, public_key: str, now: Optional[int] = None) -> bool:
    p = parse_signature(header)
    try:
        created, expires = int(p["created"]), int(p["expires"])
        sub, _kid, alg = p["keyId"].split("|")
    except (KeyError, ValueError):
        return False
    if alg != "ed25519" or p.get("algorithm", "ed25519") != "ed25519" or not sub:
        return False
    t = int(now if now is not None else time.time())
    if created > t + CLOCK_SKEW_S or expires < t - CLOCK_SKEW_S:
        return False
    try:
        _public(public_key).verify(base64.b64decode(p["signature"]), signing_string(created, expires, body).encode())
        return True
    except Exception:  # noqa: BLE001 — any failure is "not verified"
        return False


# ── waiting for callbacks ───────────────────────────────────────────────────

class Pending:
    """message_id → the callbacks that answered it."""

    def __init__(self):
        self._lock = threading.Lock()
        self._waits: dict[str, dict] = {}

    def open(self, message_id: str, action: str) -> None:
        with self._lock:
            self._waits[message_id] = {"action": action, "got": [], "event": threading.Event(), "at": time.time()}
            for k in [k for k, w in self._waits.items() if time.time() - w["at"] > 900]:
                self._waits.pop(k, None)

    def expects(self, message_id: str, callback: str) -> bool:
        with self._lock:
            w = self._waits.get(message_id)
            return bool(w) and callback == f"on_{w['action']}"

    def add(self, message_id: str, payload: dict) -> bool:
        with self._lock:
            w = self._waits.get(message_id)
            if not w:
                return False
            w["got"].append(payload)
            w["event"].set()
            return True

    def wait(self, message_id: str, timeout: float, collect: bool) -> list[dict]:
        """The first answer (or, ``collect``, everything that came in ``timeout``)."""
        with self._lock:
            w = self._waits.get(message_id)
        if not w:
            return []
        if collect:
            time.sleep(timeout)
        else:
            w["event"].wait(timeout)
        with self._lock:
            self._waits.pop(message_id, None)
        return list(w["got"])


# ── the client ──────────────────────────────────────────────────────────────

@dataclass
class Settings:
    bap_id: str = ""
    bap_uri: str = ""                 # <agent's public https URL>/api/beckn
    gateway_url: str = ""             # where search goes
    registry_url: str = ""            # the network's registry (lookup of sellers' keys)
    key_id: str = "k1"
    public_key: str = ""
    private_key: str = ""             # from NAMMA_BECKN_SIGNING_KEY, never the config
    city: str = "std:080"
    country: str = "IND"
    domain: str = "ONDC:RET10"
    trusted_keys: dict = field(default_factory=dict)   # "subscriber|key id" → public key (sandbox / mock)
    delivery: dict = field(default_factory=dict)       # the owner's name, phone, address, gps

    def missing(self) -> list[str]:
        need = {"bap_id": self.bap_id, "bap_uri": self.bap_uri, "gateway_url": self.gateway_url,
                "signing key": self.private_key}
        return [k for k, v in need.items() if not v]


def load_settings(config: Optional[dict] = None) -> Settings:
    import os

    from namma_agent.config import load_config
    cfg = config if config is not None else load_config()
    oc = ((cfg.get("lab") or {}).get("open_commerce") or {})
    s = Settings(**{k: oc[k] for k in ("bap_id", "bap_uri", "gateway_url", "registry_url", "key_id", "public_key",
                                       "city", "country", "domain", "trusted_keys", "delivery") if oc.get(k)})
    s.private_key = os.environ.get("NAMMA_BECKN_SIGNING_KEY", "").strip()
    return s


def _http_post(url: str, body: bytes, headers: dict) -> tuple:
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 — https URLs from the owner's settings
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, None


class BecknError(RuntimeError):
    pass


class BecknClient:
    def __init__(self, settings: Settings, post: Optional[Poster] = None, pending: Optional[Pending] = None,
                 clock: Callable[[], float] = time.time):
        self.s = settings
        self.post = post or _http_post
        self.pending = pending or Pending()
        self.clock = clock
        self._key_cache: dict[str, tuple[float, str]] = {}

    def context(self, action: str, transaction_id: str, bpp: Optional[dict] = None, domain: str = "", city: str = "") -> dict:
        ctx = {"domain": domain or self.s.domain, "action": action, "version": CORE_VERSION,
               "bap_id": self.s.bap_id, "bap_uri": self.s.bap_uri, "transaction_id": transaction_id,
               "message_id": str(uuid.uuid4()),
               "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(self.clock())), "ttl": "PT30S",
               "location": {"city": {"code": city or self.s.city}, "country": {"code": self.s.country}}}
        if bpp:
            ctx["bpp_id"], ctx["bpp_uri"] = bpp["bpp_id"], bpp["bpp_uri"]
        return ctx

    def send(self, action: str, message: dict, transaction_id: str, bpp: Optional[dict] = None,
             wait: float = 15.0, collect: bool = False, domain: str = "", city: str = "") -> list[dict]:
        if self.s.missing():
            raise BecknError("Open commerce isn't set up: " + ", ".join(self.s.missing()) + " (Settings → Lab).")
        ctx = self.context(action, transaction_id, bpp, domain, city)
        url = self.s.gateway_url if action == "search" else bpp["bpp_uri"].rstrip("/") + "/" + action
        body = json.dumps({"context": ctx, "message": message}, separators=(",", ":")).encode()
        auth = sign(body, self.s.bap_id, self.s.key_id, self.s.private_key, now=int(self.clock()))
        self.pending.open(ctx["message_id"], action)
        status, reply = self.post(url, body, {"Authorization": auth})
        ack = (((reply or {}).get("message") or {}).get("ack") or {}).get("status")
        if status >= 400 or ack != "ACK":
            self.pending.wait(ctx["message_id"], 0, False)
            err = ((reply or {}).get("error") or {}).get("message") or f"HTTP {status}"
            raise BecknError(f"The {'gateway' if action == 'search' else 'seller'} refused {action}: {err}")
        return self.pending.wait(ctx["message_id"], wait, collect)

    # -- callbacks -------------------------------------------------------------

    def public_key_for(self, subscriber_id: str, key_id: str) -> str:
        k = f"{subscriber_id}|{key_id}"
        if k in self.s.trusted_keys:
            return str(self.s.trusted_keys[k])
        hit = self._key_cache.get(k)
        if hit and self.clock() - hit[0] < 3600:
            return hit[1]
        if not self.s.registry_url:
            return ""
        status, data = self.post(self.s.registry_url.rstrip("/") + "/lookup",
                                 json.dumps({"subscriber_id": subscriber_id, "ukId": key_id}).encode(), {})
        rows = data if isinstance(data, list) else []
        key = str(rows[0].get("signing_public_key") or "") if status < 400 and rows else ""
        if key:
            self._key_cache[k] = (self.clock(), key)
        return key

    def receive(self, callback: str, body: bytes, authorization: str) -> tuple[bool, str]:
        """A seller's callback: (accepted, why not). Only signed answers to our own open requests."""
        if callback not in CALLBACKS:
            return False, "unknown action"
        p = parse_signature(authorization)
        try:
            sub, kid, _alg = p.get("keyId", "").split("|")
        except ValueError:
            return False, "no signature"
        key = self.public_key_for(sub, kid)
        if not key or not verify(authorization, body, key, now=int(self.clock())):
            return False, "signature not verified"
        try:
            payload = json.loads(body)
        except ValueError:
            return False, "not JSON"
        ctx = payload.get("context") or {}
        if ctx.get("bap_id") != self.s.bap_id or ctx.get("action") != callback:
            return False, "not for this agent"
        if callback != "on_search" and ctx.get("bpp_id") != sub:
            return False, "signed by someone else"
        if not self.pending.expects(str(ctx.get("message_id")), callback):
            return False, "nothing asked for this"
        self.pending.add(str(ctx["message_id"]), payload)
        return True, ""


# ── reading the answers (pure) ──────────────────────────────────────────────

def _price(p: dict) -> tuple[str, str]:
    p = p or {}
    return str(p.get("value") or ""), str(p.get("currency") or "INR")


def catalog_items(payloads: list[dict], limit: int = 30) -> list[dict]:
    """on_search answers → flat items (seller, product, price) for the model."""
    out = []
    for pl in payloads:
        ctx = pl.get("context") or {}
        cat = (pl.get("message") or {}).get("catalog") or {}
        providers = cat.get("providers") or cat.get("bpp/providers") or []
        for prov in providers:
            pname = ((prov.get("descriptor") or {}).get("name") or prov.get("id") or "")
            for it in prov.get("items") or []:
                value, cur = _price(it.get("price"))
                locs = it.get("location_ids") or ([it["location_id"]] if it.get("location_id") else [])
                out.append({"bpp_id": ctx.get("bpp_id", ""), "bpp_uri": ctx.get("bpp_uri", ""),
                            "transaction_id": ctx.get("transaction_id", ""),
                            "provider_id": prov.get("id", ""), "provider": str(pname)[:80],
                            "item_id": it.get("id", ""), "name": str((it.get("descriptor") or {}).get("name") or it.get("id"))[:120],
                            "price": value, "currency": cur, "location_id": locs[0] if locs else ""})
                if len(out) >= limit:
                    return out
    return out


def quote_of(payload: dict) -> dict:
    order = (payload.get("message") or {}).get("order") or {}
    q = order.get("quote") or {}
    value, cur = _price(q.get("price"))
    lines = [f"{b.get('title') or b.get('@ondc/org/title_type') or 'item'}: {_price(b.get('price'))[0]}"
             for b in (q.get("breakup") or [])][:12]
    return {"total": value, "currency": cur, "lines": lines}


def payment_of(order: dict) -> dict:
    pays = order.get("payments") or ([order["payment"]] if order.get("payment") else [])
    p = pays[0] if pays else {}
    return {"uri": str(p.get("uri") or ""), "status": str(p.get("status") or ""), "type": str(p.get("type") or "")}


def order_message(item: dict, qty: int, delivery: dict, pay: str = "", stage: str = "select") -> dict:
    """The order block for select / init / confirm. The seller collects any payment (D-5)."""
    order: dict = {"provider": {"id": item["provider_id"]},
                   "items": [{"id": item["item_id"], "quantity": {"selected": {"count": int(qty)}},
                              **({"location_id": item["location_id"]} if item.get("location_id") else {})}],
                   "fulfillments": [{"type": "Delivery", "end": {"location": {
                       "gps": str(delivery.get("gps") or ""),
                       "address": {"area_code": str((delivery.get("address") or {}).get("area_code") or "")}}}}]}
    if stage in ("init", "confirm"):
        addr = dict(delivery.get("address") or {})
        order["billing"] = {"name": delivery.get("name", ""), "phone": delivery.get("phone", ""), "address": addr}
        order["fulfillments"][0]["end"]["contact"] = {"phone": delivery.get("phone", "")}
        order["fulfillments"][0]["end"]["location"]["address"] = addr
        order["payments"] = [{"collected_by": "BPP", "type": "ON-FULFILLMENT" if pay == "on_delivery" else "PRE-ORDER"}]
    return {"order": order}


def delivery_missing(delivery: dict) -> list[str]:
    addr = (delivery or {}).get("address") or {}
    need = {"name": delivery.get("name"), "phone": delivery.get("phone"), "gps": delivery.get("gps"),
            "address.area_code (PIN)": addr.get("area_code"), "address.city": addr.get("city")}
    return [k for k, v in need.items() if not v]


_client: Optional[BecknClient] = None
_fixed = False
_client_lock = threading.Lock()


def get_client() -> BecknClient:
    """The process's client, with settings read fresh (the pending waits are kept)."""
    global _client
    with _client_lock:
        if _client is None:
            _client = BecknClient(load_settings())
        elif not _fixed:
            _client.s = load_settings()
        return _client


def set_client(c: Optional[BecknClient]) -> None:
    """Tests: use this client as is (None: back to the configured one)."""
    global _client, _fixed
    with _client_lock:
        _client, _fixed = c, c is not None
