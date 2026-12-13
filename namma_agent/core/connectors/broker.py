"""Provider-neutral OAuth broker (Phase 18.1): authorization code + PKCE, refresh,
revoke and the device authorization grant (RFC 8628).

* A flow is keyed by a random **nonce** that travels as ``state``. It is single-use
  (popped on the first callback, success or not) and expires after 10 minutes.
* The redirect URI is fixed per connector (``<base>/api/oauth/<id>/callback``)
  because providers match it exactly; the nonce rides in ``state``. (OpenRouter,
  which echoes no state, keeps its path nonce in ``core/oauth.py``.)
* For self-hosted installs behind a **redirect relay** (18.4b), ``state`` is signed:
  ``<nonce>.<b64 return address>.<hmac>``. The relay page forwards the code to the
  return address; this broker refuses any state whose signature doesn't verify. The
  code is useless without the PKCE verifier, which never leaves this process.
* Client authentication: ``client_secret_basic``, ``client_secret_post`` or ``none``
  (public PKCE clients). Token responses may be JSON or form-encoded, nested
  (``token_path``), or a 200 carrying ``{"error": …}`` (GitHub does this).

Nothing here logs or returns a code, verifier, secret or token in an error.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional

from namma_agent.core.connectors.spec import AuthSpec, dig

FLOW_TTL_S = 600.0
DEVICE_MAX_S = 1800.0

#: (method, url, form or None, headers, json_body or None, timeout) -> (status, headers, body bytes)
Http = Callable[..., tuple]


class OAuthError(RuntimeError):
    """A user-presentable sign-in failure (never contains a code, secret or token)."""


def pkce_verifier() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(64)).decode("ascii").rstrip("=")[:128]


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def urllib_http(method: str, url: str, form: Optional[dict] = None,
                headers: Optional[dict] = None, json_body=None, timeout: float = 20.0) -> tuple:
    """The default transport (stdlib). Returns (status, headers dict, body bytes)."""
    data = None
    hdrs = {"Accept": "application/json", "User-Agent": "Namma Agent (connectors)",
            **(headers or {})}
    if form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    elif json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method.upper(), headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return resp.status, dict(resp.headers.items()), resp.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(1024 * 1024)
        except Exception:  # noqa: BLE001
            body = b""
        return exc.code, dict(exc.headers.items()) if exc.headers else {}, body
    except urllib.error.URLError as exc:
        raise OAuthError(f"couldn't reach {urllib.parse.urlparse(url).hostname} ({exc.reason})") from exc


def parse_body(body: bytes, headers: Optional[dict] = None) -> dict:
    text = (body or b"").decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {"_": obj}
    except ValueError:
        pass
    if "=" in text and "<" not in text[:50]:
        return {k: v for k, v in urllib.parse.parse_qsl(text)}
    return {}


@dataclass
class TokenSet:
    access_token: str
    refresh_token: str = ""
    expires_at: float = 0.0          # epoch seconds; 0 = no expiry given
    scope: str = ""
    token_type: str = "Bearer"
    id_token: str = ""

    def expired(self, now: float, skew: float = 60.0) -> bool:
        return bool(self.expires_at) and now >= self.expires_at - skew

    def to_dict(self) -> dict:
        return {"access_token": self.access_token, "refresh_token": self.refresh_token,
                "expires_at": self.expires_at, "scope": self.scope,
                "token_type": self.token_type, "id_token": self.id_token}

    @classmethod
    def from_dict(cls, d: dict) -> "TokenSet":
        return cls(
            access_token=str(d.get("access_token") or ""),
            refresh_token=str(d.get("refresh_token") or ""),
            expires_at=float(d.get("expires_at") or 0), scope=str(d.get("scope") or ""),
            token_type=str(d.get("token_type") or "Bearer"), id_token=str(d.get("id_token") or ""))


@dataclass
class Flow:
    connector: str
    verifier: str
    redirect_uri: str
    client_id: str
    account: str = ""
    created: float = field(default_factory=time.time)
    extra: dict = field(default_factory=dict)


@dataclass
class DeviceFlow:
    connector: str
    device_code: str
    client_id: str
    interval: float
    expires_at: float
    account: str = ""
    next_poll: float = 0.0


class OAuthBroker:
    def __init__(self, http: Optional[Http] = None, clock: Callable[[], float] = time.time,
                 state_key: Optional[bytes] = None):
        self.http = http or urllib_http
        self.clock = clock
        self._flows: dict[str, Flow] = {}
        self._devices: dict[str, DeviceFlow] = {}
        self._lock = threading.Lock()
        self._state_key = state_key or secrets.token_bytes(32)

    # -- state ---------------------------------------------------------------

    def sign_state(self, nonce: str, return_to: str) -> str:
        ret = base64.urlsafe_b64encode(return_to.encode("utf-8")).decode("ascii").rstrip("=")
        mac = hmac.new(self._state_key, f"{nonce}.{ret}".encode("ascii"), hashlib.sha256).hexdigest()[:32]
        return f"{nonce}.{ret}.{mac}"

    def verify_state(self, state: str) -> tuple[str, str]:
        """``state`` → (nonce, return address). A plain nonce returns (nonce, "").
        A signed state whose MAC doesn't verify raises."""
        parts = (state or "").split(".")
        if len(parts) == 1:
            return parts[0], ""
        if len(parts) != 3:
            raise OAuthError("This sign-in link was altered. Start again.")
        nonce, ret, mac = parts
        want = hmac.new(self._state_key, f"{nonce}.{ret}".encode("ascii"), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(want, mac):
            raise OAuthError("This sign-in link was altered. Start again.")
        pad = "=" * (-len(ret) % 4)
        try:
            return nonce, base64.urlsafe_b64decode(ret + pad).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as exc:
            raise OAuthError("This sign-in link was altered. Start again.") from exc

    def _prune(self) -> None:
        now = self.clock()
        for n in [n for n, f in self._flows.items() if now - f.created > FLOW_TTL_S]:
            self._flows.pop(n, None)
        for n in [n for n, d in self._devices.items() if now > d.expires_at]:
            self._devices.pop(n, None)

    def pending(self) -> int:
        with self._lock:
            self._prune()
            return len(self._flows) + len(self._devices)

    # -- authorization code + PKCE ------------------------------------------

    def start(self, spec: AuthSpec, client_id: str, redirect_uri: str, account: str = "",
              relay_return: str = "", extra: Optional[dict] = None) -> dict:
        if not spec.authorize_url:
            raise OAuthError(f"{spec.title} has no browser sign-in; use the device code instead.")
        if not client_id:
            raise OAuthError(f"{spec.title} needs an OAuth client ID first.")
        nonce = secrets.token_urlsafe(24)
        verifier = pkce_verifier()
        with self._lock:
            self._prune()
            self._flows[nonce] = Flow(spec.id, verifier, redirect_uri, client_id, account,
                                      created=self.clock(), extra=dict(extra or {}))
        state = self.sign_state(nonce, relay_return) if relay_return else nonce
        q = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri,
             "state": state}
        if spec.scopes:
            q["scope"] = spec.scope_sep.join(spec.scopes)
        if spec.pkce:
            q["code_challenge"] = pkce_challenge(verifier)
            q["code_challenge_method"] = "S256"
        if spec.audience:
            q["audience"] = spec.audience
        if spec.resource:
            q["resource"] = spec.resource
        q.update({k: str(v) for k, v in (spec.extra_authorize or {}).items()})
        sep = "&" if "?" in spec.authorize_url else "?"
        return {"authorize_url": spec.authorize_url + sep + urllib.parse.urlencode(q),
                "state": state, "nonce": nonce, "redirect_uri": redirect_uri}

    def take(self, state: str) -> Flow:
        """Pop the flow for ``state`` (single use). Raises when unknown or expired."""
        nonce, _ret = self.verify_state(state)
        with self._lock:
            self._prune()
            flow = self._flows.pop(nonce or "", None)
        if flow is None:
            raise OAuthError("This sign-in link expired or was already used. Start again.")
        return flow

    def exchange(self, spec: AuthSpec, flow: Flow, code: str, client_secret: str = "") -> TokenSet:
        if not code:
            raise OAuthError(f"{spec.title} didn't return an authorization code.")
        form = {"grant_type": "authorization_code", "code": code,
                "redirect_uri": flow.redirect_uri}
        if spec.pkce:
            form["code_verifier"] = flow.verifier
        if spec.resource:
            form["resource"] = spec.resource
        return self._token_call(spec, form, flow.client_id, client_secret)

    def refresh(self, spec: AuthSpec, tokens: TokenSet, client_id: str,
                client_secret: str = "") -> TokenSet:
        if not tokens.refresh_token:
            raise OAuthError(f"{spec.title} gave no refresh token; sign in again.")
        form = {"grant_type": "refresh_token", "refresh_token": tokens.refresh_token}
        if spec.resource:
            form["resource"] = spec.resource
        new = self._token_call(spec, form, client_id, client_secret)
        if not new.refresh_token:            # providers often omit an unrotated refresh token
            new.refresh_token = tokens.refresh_token
        return new

    def revoke(self, spec: AuthSpec, tokens: TokenSet, client_id: str,
               client_secret: str = "") -> bool:
        """RFC 7009. Best effort: True when the provider accepted (or has no endpoint)."""
        if not spec.revoke_url:
            return True
        ok = True
        for tok, hint in ((tokens.refresh_token, "refresh_token"), (tokens.access_token, "access_token")):
            if not tok:
                continue
            form = {"token": tok, "token_type_hint": hint}
            headers = self._client_auth(spec, form, client_id, client_secret)
            try:
                status, _h, _b = self.http("POST", spec.revoke_url, form, headers, None, 15.0)
            except OAuthError:
                return False
            ok = ok and status < 400
        return ok

    # -- device authorization grant (RFC 8628) -------------------------------

    def device_start(self, spec: AuthSpec, client_id: str, account: str = "") -> dict:
        if not spec.device_url:
            raise OAuthError(f"{spec.title} doesn't offer a device code sign-in.")
        if not client_id:
            raise OAuthError(f"{spec.title} needs an OAuth client ID first.")
        form = {"client_id": client_id}
        if spec.scopes:
            form["scope"] = spec.scope_sep.join(spec.scopes)
        if spec.audience:
            form["audience"] = spec.audience
        status, headers, body = self.http("POST", spec.device_url, form, {}, None, 20.0)
        data = parse_body(body, headers)
        if status >= 400 or not data.get("device_code"):
            raise OAuthError(f"{spec.title} refused the device sign-in ({_err(data, status)}).")
        now = self.clock()
        flow_id = secrets.token_urlsafe(16)
        interval = float(data.get("interval") or 5)
        expires = now + min(float(data.get("expires_in") or 900), DEVICE_MAX_S)
        with self._lock:
            self._prune()
            self._devices[flow_id] = DeviceFlow(spec.id, str(data["device_code"]), client_id,
                                                interval, expires, account, next_poll=now)
        return {"flow_id": flow_id, "user_code": data.get("user_code", ""),
                "verification_uri": data.get("verification_uri") or data.get("verification_url", ""),
                "verification_uri_complete": data.get("verification_uri_complete", ""),
                "interval": interval, "expires_in": int(expires - now)}

    def device_poll(self, spec: AuthSpec, flow_id: str, client_secret: str = "") -> dict:
        """One poll. Returns {status: pending|slow_down|ok|expired|denied, tokens?, account?}."""
        with self._lock:
            self._prune()
            flow = self._devices.get(flow_id)
        if flow is None or flow.connector != spec.id:
            return {"status": "expired"}
        now = self.clock()
        if now < flow.next_poll:
            return {"status": "pending", "retry_in": round(flow.next_poll - now, 1)}
        form = {"grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "device_code": flow.device_code}
        headers = self._client_auth(spec, form, flow.client_id, client_secret)
        status, rh, body = self.http("POST", spec.token_url, form, headers, None, 20.0)
        data = parse_body(body, rh)
        err = str(data.get("error") or "")
        if err in ("authorization_pending", "slow_down"):
            if err == "slow_down":
                flow.interval += 5
            flow.next_poll = now + flow.interval
            return {"status": "slow_down" if err == "slow_down" else "pending"}
        with self._lock:
            self._devices.pop(flow_id, None)
        if err == "expired_token":
            return {"status": "expired"}
        if err == "access_denied":
            return {"status": "denied"}
        if status >= 400 or err:
            return {"status": "error", "error": f"{spec.title} sign-in failed ({_err(data, status)})"}
        return {"status": "ok", "tokens": self._tokens_from(spec, data), "account": flow.account}

    # -- internals -----------------------------------------------------------

    @staticmethod
    def _client_auth(spec: AuthSpec, form: dict, client_id: str, client_secret: str) -> dict:
        if spec.client_auth == "client_secret_basic":
            if not client_secret:
                raise OAuthError(f"{spec.title} needs its client secret saved first.")
            pair = f"{urllib.parse.quote(client_id, safe='')}:{urllib.parse.quote(client_secret, safe='')}"
            return {"Authorization": "Basic " + base64.b64encode(pair.encode("utf-8")).decode("ascii")}
        form["client_id"] = client_id
        if spec.client_auth == "client_secret_post":
            if not client_secret:
                raise OAuthError(f"{spec.title} needs its client secret saved first.")
            form["client_secret"] = client_secret
        return {}

    def _token_call(self, spec: AuthSpec, form: dict, client_id: str, client_secret: str) -> TokenSet:
        headers = self._client_auth(spec, form, client_id, client_secret)
        status, rh, body = self.http("POST", spec.token_url, form, headers, None, 20.0)
        data = parse_body(body, rh)
        if status >= 400 or data.get("error"):
            if str(data.get("error")) == "invalid_grant":
                raise OAuthError(f"{spec.title} rejected the sign-in (expired or already used). "
                                 "Start again.")
            raise OAuthError(f"{spec.title} sign-in failed ({_err(data, status)}).")
        return self._tokens_from(spec, data)

    def _tokens_from(self, spec: AuthSpec, data: dict) -> TokenSet:
        src = dig(data, spec.token_path) if spec.token_path else data
        if not isinstance(src, dict) or not src.get("access_token"):
            src = data if data.get("access_token") else (src or {})
        token = str(src.get("access_token") or "")
        if not token:
            raise OAuthError(f"{spec.title}'s reply had no access token.")
        expires_in = src.get("expires_in") or data.get("expires_in")
        try:
            expires_at = self.clock() + float(expires_in) if expires_in else 0.0
        except (TypeError, ValueError):
            expires_at = 0.0
        scope = src.get("scope") or data.get("scope") or ""
        if isinstance(scope, list):
            scope = " ".join(str(s) for s in scope)
        return TokenSet(access_token=token, refresh_token=str(src.get("refresh_token") or
                                                             data.get("refresh_token") or ""),
                        expires_at=expires_at, scope=str(scope),
                        token_type=str(src.get("token_type") or "Bearer"),
                        id_token=str(data.get("id_token") or ""))


def _err(data: dict, status: int) -> str:
    code = str(data.get("error") or "").strip()
    desc = str(data.get("error_description") or data.get("message") or "").strip()
    out = ": ".join(x for x in (code, desc[:160]) if x)
    return out or f"HTTP {status}"
