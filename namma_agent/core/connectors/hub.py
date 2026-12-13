"""The Connector Hub (Phase 18.1, 18.3, 18.8, 18.13): one place that knows every
connector — built-in presets, custom ones the user added, and remote MCP servers
that sign in with OAuth — and the accounts linked to each.

Everything goes through here: sign-in (browser redirect or device code), refresh on
expiry or 401, revoke, the read/write toggles, the test call, and the HTTP calls the
connector tools make. The model never sees a token: :meth:`request` attaches it on
the server side, locked to the connector's API base URL.
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
import urllib.parse
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from namma_agent.core.connectors import discovery
from namma_agent.core.connectors.broker import Http, OAuthBroker, OAuthError, TokenSet, urllib_http
from namma_agent.core.connectors.presets import PRESETS
from namma_agent.core.connectors.spec import AuthSpec, SpecError, dig
from namma_agent.core.connectors.tokens import TokenStore, account_id
from namma_agent.core.logger import logger

BUNDLE_FORMAT = "namma-connector/1"
_MAX_BODY = 12_000
_LOOPBACK = re.compile(r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$")

Emit = Callable[[str, dict], None]


class ConnectorError(RuntimeError):
    """A readable connector failure (never holds a token or secret)."""


class ConnectorHub:
    def __init__(self, tokens: Optional[TokenStore] = None, broker: Optional[OAuthBroker] = None,
                 http: Optional[Http] = None, config: Optional[Callable[[], dict]] = None,
                 persist: Optional[Callable[[list], None]] = None, emit: Optional[Emit] = None,
                 env: Optional[Callable[[str], str]] = None, clock: Callable[[], float] = time.time):
        self.http = http or urllib_http
        self.clock = clock
        self.tokens = tokens or TokenStore()
        self.broker = broker or OAuthBroker(http=self.http, clock=clock)
        self._config = config or (lambda: {})
        self._persist = persist
        self.emit: Emit = emit or (lambda _t, _p: None)
        self._env = env or (lambda name: os.environ.get(name, "").strip())
        self._lock = threading.RLock()
        self._mcp: dict[str, AuthSpec] = {}
        self.on_change: Optional[Callable[[], None]] = None

    # -- definitions -------------------------------------------------------------

    def custom_raw(self) -> list[dict]:
        conf = (self._config() or {}).get("connectors") or {}
        return [c for c in (conf.get("custom") or []) if isinstance(c, dict)]

    def specs(self) -> dict[str, AuthSpec]:
        out = dict(PRESETS)
        for raw in self.custom_raw():
            try:
                spec = AuthSpec.from_dict(raw, custom=True)
            except SpecError as exc:
                logger.warning("[connectors] skipped custom connector %s: %s", raw.get("id"), exc)
                continue
            if spec.id not in PRESETS:          # a core connector always wins
                out[spec.id] = spec
        out.update(self._mcp)
        return out

    def spec(self, cid: str) -> AuthSpec:
        spec = self.specs().get(cid)
        if spec is None:
            raise ConnectorError(f"no connector called {cid!r}")
        return spec

    def client(self, spec: AuthSpec) -> tuple[str, str]:
        """(client id, client secret): a registered/saved client id first, else the
        ``client_id_env`` variable; the secret from the store or ``client_secret_env``."""
        cid, secret = self.tokens.client(spec.id)
        if not cid and spec.client_id_env:
            cid = self._env(spec.client_id_env)
        if not secret and spec.client_secret_env:
            secret = self._env(spec.client_secret_env)
        return cid, secret

    def set_client_id(self, cid: str, client_id: str) -> dict:
        """Save an OAuth client ID (not a secret; the secret goes through the secure
        field into ``client_secret_env``)."""
        spec = self.spec(cid)
        client_id = str(client_id or "").strip()
        if not client_id or len(client_id) > 300 or any(c.isspace() for c in client_id):
            raise ConnectorError("that doesn't look like a client ID")
        self.tokens.save_client(spec.id, client_id)
        return {"ok": True, "connector": cid, "needs_client": self.needs_client(spec),
                "secret_env": spec.client_secret_env}

    def needs_client(self, spec: AuthSpec) -> bool:
        if spec.kind != "oauth":
            return False
        cid, secret = self.client(spec)
        return not cid or (spec.client_auth != "none" and not secret)

    # -- what the UI and the Setup agent see (never a token) ---------------------

    def describe(self, spec: AuthSpec, redirect_base: str = "") -> dict:
        d = spec.to_dict(public=True)
        accts = self.tokens.accounts(spec.id)
        d.update({
            "accounts": accts,
            "connected": bool(accts),
            **self.tokens.toggles(spec.id),
            "needs_client": self.needs_client(spec),
            "has_device_flow": bool(spec.device_url),
            "redirect_uri": self.redirect_uri(spec.id, redirect_base) if redirect_base else "",
            "mcp": spec.id in self._mcp,
        })
        d.pop("operations", None)
        return d

    def catalog(self, redirect_base: str = "") -> list[dict]:
        return [self.describe(s, redirect_base) for s in self.specs().values()]

    def status(self) -> list[dict]:
        """Connected connectors only: accounts, scopes, toggles, health."""
        out = []
        for spec in self.specs().values():
            accts = self.tokens.accounts(spec.id)
            if not accts:
                continue
            out.append({"id": spec.id, "title": spec.title, "custom": spec.custom,
                        **self.tokens.toggles(spec.id),
                        "accounts": [{k: a.get(k) for k in ("id", "label", "identity", "scopes",
                                                             "default", "health", "expires_at")}
                                     for a in accts]})
        return out

    # -- sign-in -------------------------------------------------------------------

    @staticmethod
    def redirect_uri(cid: str, base: str) -> str:
        return f"{base.rstrip('/')}/api/oauth/{cid}/callback"

    def connect(self, cid: str, *, redirect_base: str, label: str = "",
                relay_url: str = "", device: bool = False) -> dict:
        """Start a sign-in. Returns ``{mode: "redirect", authorize_url, state}``,
        ``{mode: "device", user_code, verification_uri, flow_id}`` or, for API-key style
        connectors, ``{mode: "secret", field}`` (the value goes through the secure field)."""
        spec = self.spec(cid)
        if spec.kind != "oauth":
            return {"ok": True, "mode": "secret", "connector": cid, "kind": spec.kind,
                    "label": label, "field": f"{spec.title} {spec.kind.replace('_', ' ')}"}
        if self.needs_client(spec) and spec.registration_url:
            self.register_client(cid, redirect_base)
        client_id, _secret = self.client(spec)
        if not client_id:
            raise ConnectorError(f"{spec.title} needs an OAuth client first: create one at "
                                 f"{spec.docs_url or 'its developer console'} with redirect URI "
                                 f"{self.redirect_uri(cid, redirect_base)}")
        if device and not spec.device_url:
            raise ConnectorError(f"{spec.title} doesn't offer sign-in with a code; "
                                 "use the browser sign-in instead")
        if device or (not spec.authorize_url and spec.device_url):
            flow = self.broker.device_start(spec, client_id, account=label)
            return {"ok": True, "mode": "device", "connector": cid, **flow}
        relay = bool(relay_url) and not _LOOPBACK.match(redirect_base.rstrip("/"))
        redirect = relay_url if relay else self.redirect_uri(cid, redirect_base)
        # Behind the relay, the signed state carries this agent's own callback URL, so
        # the static relay page knows where to forward the code (and nothing else).
        flow = self.broker.start(spec, client_id, redirect, account=label,
                                 relay_return=self.redirect_uri(cid, redirect_base) if relay else "")
        return {"ok": True, "mode": "redirect", "connector": cid,
                "authorize_url": flow["authorize_url"], "state": flow["state"],
                "redirect_uri": redirect}

    def finish(self, cid: str, state: str, code: str, error: str = "") -> dict:
        """The OAuth callback. Emits ``connector_connected`` or ``connector_failed``."""
        try:
            flow = self.broker.take(state)
            if flow.connector != cid:
                raise OAuthError("This sign-in link belongs to a different connector.")
            spec = self.spec(cid)
            if error:
                raise OAuthError(f"{spec.title} sign-in was cancelled or refused ({error[:80]}).")
            _client_id, secret = self.client(spec)
            tokens = self.broker.exchange(spec, flow, code, secret)
            return self._linked(spec, tokens, flow.account)
        except (OAuthError, ConnectorError) as exc:
            self.emit("connector_failed", {"connector": cid, "error": str(exc)})
            raise

    def device_poll(self, cid: str, flow_id: str) -> dict:
        spec = self.spec(cid)
        _cid, secret = self.client(spec)
        res = self.broker.device_poll(spec, flow_id, secret)
        if res["status"] == "ok":
            acct = self._linked(spec, res["tokens"], res.get("account", ""))
            return {"ok": True, "status": "ok", "account": acct}
        if res["status"] in ("expired", "denied", "error"):
            msg = res.get("error") or {"expired": "the code expired", "denied": "access was denied"
                                       }.get(res["status"], "sign-in failed")
            self.emit("connector_failed", {"connector": cid, "error": msg})
            return {"ok": False, "status": res["status"], "error": msg}
        return {"ok": True, **res}

    def set_credential(self, cid: str, value: str, label: str = "") -> dict:
        """API key / bearer token / ``user:password`` for non-OAuth connectors. The
        value arrives from the secure field and goes straight to the store."""
        spec = self.spec(cid)
        if spec.kind == "oauth":
            raise ConnectorError(f"{spec.title} signs in with OAuth, not a pasted key")
        if not value:
            raise ConnectorError("empty credential")
        return self._linked(spec, TokenSet(access_token=value), label)

    def _linked(self, spec: AuthSpec, tokens: TokenSet, label: str) -> dict:
        probe = self._probe(spec, tokens) if spec.test_path else {"ok": True, "identity": ""}
        identity = probe.get("identity", "")
        aid = account_id(label or identity or "default")
        acct = self.tokens.save(spec.id, aid, tokens, label=label or identity or aid,
                                identity=identity)
        if spec.test_path:
            self.tokens.set_health(spec.id, aid, probe["ok"], probe.get("detail", ""), identity)
        logger.info("[connectors] %s connected (account %s)", spec.id, aid)
        self.emit("connector_connected", {"connector": spec.id, "title": spec.title,
                                          "account": aid, "identity": identity})
        self._changed()
        return {**acct, "test": {k: probe.get(k) for k in ("ok", "detail", "identity")}}

    def register_client(self, cid: str, redirect_base: str) -> dict:
        spec = self.spec(cid)
        if not spec.registration_url:
            raise ConnectorError(f"{spec.title} doesn't offer automatic client registration")
        reg = discovery.register_client(spec.registration_url, [self.redirect_uri(cid, redirect_base)],
                                        "Namma Agent", self.http, scope=spec.scope_sep.join(spec.scopes))
        self.tokens.save_client(cid, reg["client_id"], reg.get("client_secret", ""))
        return {"ok": True, "client_id": reg["client_id"]}

    def disconnect(self, cid: str, account: str = "") -> dict:
        spec = self.spec(cid)
        aid = self.tokens.resolve(cid, account) if account else ""
        targets = [aid] if aid else [a["id"] for a in self.tokens.accounts(cid)]
        revoked = True
        for a in targets:
            t = self.tokens.tokens(cid, a)
            if t and spec.kind == "oauth":
                cid_, secret = self.client(spec)
                try:
                    revoked = self.broker.revoke(spec, t, cid_, secret) and revoked
                except OAuthError:
                    revoked = False
            self.tokens.delete(cid, a)
        self.emit("connector_disconnected", {"connector": cid, "accounts": targets})
        self._changed()
        return {"ok": True, "removed": targets, "revoked_at_provider": revoked}

    # -- calling the API -------------------------------------------------------------

    def access_token(self, cid: str, account: str = "", *, force_refresh: bool = False) -> str:
        spec = self.spec(cid)
        aid = self.tokens.resolve(cid, account)
        t = self.tokens.tokens(cid, aid)
        if t is None:
            raise ConnectorError(f"{spec.title} ({aid}) has no saved sign-in; connect it again")
        if spec.kind == "oauth" and (force_refresh or t.expired(self.clock())):
            if not t.refresh_token:
                if force_refresh or t.expired(self.clock(), skew=0):
                    raise ConnectorError(f"{spec.title} sign-in expired; sign in again")
            else:
                client_id, secret = self.client(spec)
                try:
                    t = self.broker.refresh(spec, t, client_id, secret)
                except OAuthError as exc:
                    self.tokens.set_health(cid, aid, False, str(exc))
                    raise ConnectorError(str(exc)) from exc
                self.tokens.update_tokens(cid, aid, t)
        return t.access_token

    def _auth_headers(self, spec: AuthSpec, token: str) -> dict:
        if spec.kind == "none":
            return {}
        if spec.kind == "basic":
            return {"Authorization": "Basic " + base64.b64encode(token.encode("utf-8")).decode("ascii")}
        if spec.kind == "api_key":
            return {spec.header or "Authorization": (spec.header_format or "{token}").format(token=token)}
        return {"Authorization": f"Bearer {token}"}

    def url_for(self, spec: AuthSpec, path: str, query: Optional[dict] = None,
                base_name: str = "") -> str:
        """``api_base`` (or the named ``api_bases`` entry) + ``path``, refusing anything
        that would leave that base."""
        if base_name and base_name not in (spec.api_bases or {}):
            raise ConnectorError(f"{spec.title} has no API named {base_name!r}")
        base = str((spec.api_bases or {}).get(base_name) if base_name else spec.api_base).rstrip("/")
        raw = str(path or "")
        path = "/" + raw.lstrip("/") if raw else "/"
        # "@" only as a whole alias segment ("/users/@me/", Google's "@default");
        # anywhere else it could read as userinfo, so it's refused.
        at_ok = all(seg.startswith("@") and seg[1:].isalpha() and seg[1:].islower()
                    for seg in path.split("?")[0].split("/") if "@" in seg)
        bad = ("://" in path or ".." in path or "\\" in path or not at_ok
               or raw.startswith("//") or any(ord(c) < 33 for c in path))
        if not base or bad:
            raise ConnectorError(f"path {path!r} isn't under {spec.title}'s API ({spec.api_base})")
        url = base + path
        b, u = urlparse(base), urlparse(url)
        if (u.scheme, u.netloc) != (b.scheme, b.netloc) or not u.path.startswith(b.path):
            raise ConnectorError(f"path {path!r} isn't under {spec.title}'s API ({spec.api_base})")
        q = {k: (json.dumps(v) if isinstance(v, (dict, list)) else
                 ("true" if v is True else "false" if v is False else str(v)))
             for k, v in (query or {}).items() if v is not None and v != ""}
        if q:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(q)
        return url

    def request(self, cid: str, method: str, path: str, *, query: Optional[dict] = None,
                body: Any = None, account: str = "", base: str = "") -> dict:
        spec = self.spec(cid)
        method = (method or "GET").upper()
        aid = self.tokens.resolve(cid, account) if spec.kind != "none" else ""
        url = self.url_for(spec, path, query, base)
        for attempt in (0, 1):
            token = self.access_token(cid, aid, force_refresh=attempt == 1) if spec.kind != "none" else ""
            headers = {**(spec.api_headers or {}), **self._auth_headers(spec, token)}
            send_body = body if method != "GET" else None
            if method != "GET" and send_body is None:
                send_body = {}
            try:
                status, rh, raw = self.http(method, url, None, headers, send_body, 30.0)
            except OAuthError as exc:
                raise ConnectorError(str(exc)) from exc
            refreshable = (spec.kind == "oauth" and attempt == 0
                           and bool((self.tokens.tokens(cid, aid) or TokenSet("")).refresh_token))
            if status == 401 and refreshable:
                continue
            break
        text = (raw or b"").decode("utf-8", errors="replace")
        parsed = None
        try:
            parsed = json.loads(text) if text.strip()[:1] in ("{", "[") else None
        except ValueError:
            parsed = None
        if status == 401:
            self.tokens.set_health(cid, aid, False, "the provider rejected the sign-in (401)")
        return {"ok": status < 400, "status": status, "account": aid,
                "json": parsed, "text": text[:_MAX_BODY], "truncated": len(text) > _MAX_BODY}

    def _probe(self, spec: AuthSpec, tokens: TokenSet) -> dict:
        try:
            url = self.url_for(spec, spec.test_path)
            headers = {**(spec.api_headers or {}), **self._auth_headers(spec, tokens.access_token)}
            body = {} if spec.test_method.upper() != "GET" else None
            status, _rh, raw = self.http(spec.test_method.upper(), url, None, headers,
                                         None if spec.test_method.upper() == "GET" else body, 20.0)
        except (OAuthError, ConnectorError) as exc:
            return {"ok": False, "detail": str(exc), "identity": ""}
        data = None
        try:
            data = json.loads((raw or b"").decode("utf-8", errors="replace") or "null")
        except ValueError:
            pass
        if status >= 400 or (isinstance(data, dict) and data.get("ok") is False):
            err = data.get("error") if isinstance(data, dict) else ""
            return {"ok": False, "detail": f"HTTP {status}" + (f": {err}" if err else ""), "identity": ""}
        return {"ok": True, "detail": f"HTTP {status}", "identity": _identity(spec, data)}

    def test(self, cid: str, account: str = "") -> dict:
        """A real call to the connector's test endpoint, recorded as its health."""
        spec = self.spec(cid)
        if not spec.test_path:
            return {"ok": False, "connector": cid, "detail": f"{spec.title} has no test endpoint"}
        try:
            aid = self.tokens.resolve(cid, account)
            res = self.request(cid, spec.test_method, spec.test_path, account=aid)
        except (ConnectorError, LookupError) as exc:
            return {"ok": False, "connector": cid, "detail": str(exc)}
        ok = res["ok"] and not (isinstance(res["json"], dict) and res["json"].get("ok") is False)
        identity = _identity(spec, res["json"]) if ok else ""
        detail = f"HTTP {res['status']}" + ("" if ok else f": {res['text'][:160]}")
        self.tokens.set_health(cid, aid, ok, detail, identity)
        return {"ok": ok, "connector": cid, "account": aid, "identity": identity, "detail": detail}

    # -- toggles and accounts ------------------------------------------------------------

    def set_toggles(self, cid: str, read: Optional[bool] = None, write: Optional[bool] = None) -> dict:
        self.spec(cid)
        out = self.tokens.set_toggles(cid, read, write)
        self._changed()
        return out

    def set_default(self, cid: str, account: str) -> bool:
        ok = self.tokens.set_default(cid, self.tokens.resolve(cid, account))
        self._changed()
        return ok

    # -- custom connectors (18.13) ---------------------------------------------------------

    def save_custom(self, raw: dict, *, from_docs: bool = False, confirmed: bool = False,
                    service: str = "") -> dict:
        try:
            spec = AuthSpec.from_dict(dict(raw), custom=True)
        except (SpecError, TypeError) as exc:
            return {"ok": False, "error": str(exc)}
        if spec.id in PRESETS:
            return {"ok": False, "error": f"{spec.id!r} is a built-in connector; pick another id"}
        domain = service or spec.domain or discovery.host_of(spec.api_base or spec.authorize_url)
        verdict = discovery.review(spec.to_dict(), domain, from_docs=from_docs)
        if not verdict["ok"]:
            return {"ok": False, "error": "refused: " + "; ".join(verdict["problems"])}
        if verdict.get("needs_confirmation") and not confirmed:
            return {"ok": False, "needs_confirmation": True, "show": verdict["show"],
                    "error": "these endpoints came from a web page; show them to the user and "
                             "save again with confirmed=true once they agree"}
        if not spec.domain:
            from namma_agent.core.policy import registrable_domain
            spec.domain = registrable_domain(discovery.host_of(domain)) or discovery.host_of(domain)
        clean = spec.to_dict()
        clean["custom"] = True
        others = [c for c in self.custom_raw() if c.get("id") != spec.id]
        if self._persist is None:
            raise ConnectorError("custom connectors can't be saved here")
        self._persist(others + [clean])
        self._changed()
        return {"ok": True, "connector": self.describe(spec)}

    def delete_custom(self, cid: str) -> dict:
        if cid in PRESETS:
            return {"ok": False, "error": "built-in connectors can't be removed (disconnect instead)"}
        others = [c for c in self.custom_raw() if c.get("id") != cid]
        if len(others) == len(self.custom_raw()):
            return {"ok": False, "error": f"no custom connector {cid!r}"}
        try:
            self.disconnect(cid)
        except (ConnectorError, LookupError):
            pass
        self.tokens.forget(cid)
        if self._persist is not None:
            self._persist(others)
        self._changed()
        return {"ok": True, "removed": cid}

    def export(self, cid: str) -> dict:
        spec = self.spec(cid)
        d = spec.to_dict()
        d.pop("custom", None)
        return {"format": BUNDLE_FORMAT, "connector": d}

    def import_bundle(self, bundle: dict, *, confirmed: bool = False) -> dict:
        if not isinstance(bundle, dict) or bundle.get("format") != BUNDLE_FORMAT:
            return {"ok": False, "error": f"not a {BUNDLE_FORMAT} bundle"}
        # Someone else's file: treat it like docs — the user confirms the endpoints.
        return self.save_custom(dict(bundle.get("connector") or {}), from_docs=True,
                                confirmed=confirmed)

    # -- remote MCP servers that sign in with OAuth (18.2) ------------------------------------

    def add_mcp(self, server: str, spec: AuthSpec) -> None:
        with self._lock:
            self._mcp[spec.id] = spec
        self.tokens.save_meta(spec.id, "mcp", {"server": server, **spec.to_dict()})

    def restore_mcp(self) -> None:
        for cid, meta in self.tokens.all_meta("mcp").items():
            try:
                raw = {k: v for k, v in meta.items() if k != "server"}
                self._mcp[cid] = AuthSpec.from_dict(raw)
            except SpecError:
                continue

    # -- change notification ----------------------------------------------------------------

    def _changed(self) -> None:
        cb = self.on_change
        if cb is not None:
            try:
                cb()
            except Exception as exc:  # noqa: BLE001
                logger.warning("[connectors] refresh after change failed: %s", exc)


def _identity(spec: AuthSpec, data: Any) -> str:
    if not isinstance(data, dict):
        return ""
    for f in spec.identity_fields or []:
        v = dig(data, f)
        if isinstance(v, (str, int)) and str(v).strip():
            return str(v).strip()[:120]
    return ""


# The running hub, for code that isn't handed the service (tools/gws.py's Google
# adapter, watchers). None until the service boots, and in tests that don't set one.
_HUB: Optional[ConnectorHub] = None


def set_hub(hub: Optional[ConnectorHub]) -> None:
    global _HUB
    _HUB = hub


def get_hub() -> Optional[ConnectorHub]:
    return _HUB
