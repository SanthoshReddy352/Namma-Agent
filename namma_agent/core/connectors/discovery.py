"""Finding OAuth endpoints automatically, and not trusting them blindly (18.13, 18.2).

* :func:`discover` tries RFC 8414 (``/.well-known/oauth-authorization-server``) and
  OpenID discovery (``/.well-known/openid-configuration``) on the service's own
  hosts (``example.com``, ``auth.example.com``, ``api.example.com`` …).
* :func:`check_endpoints` binds every endpoint to the service's registrable domain
  and HTTPS — a poisoned docs page can't send the sign-in to a phishing host.
  Values found only in docs come back ``needs_confirmation`` for the user to approve.
* :func:`register_client` is RFC 7591 dynamic client registration.
* :func:`protected_resource` is RFC 9728 (the MCP authorization flow): the server's
  ``WWW-Authenticate`` header or its well-known metadata names its authorization server.
"""
from __future__ import annotations

import json
import re
from typing import Optional
from urllib.parse import urlparse

from namma_agent.core.connectors.broker import Http, OAuthError, parse_body, urllib_http
from namma_agent.core.connectors.spec import _https
from namma_agent.core.policy import registrable_domain

_ENDPOINT_KEYS = ("authorization_endpoint", "token_endpoint", "revocation_endpoint",
                  "device_authorization_endpoint", "registration_endpoint")


def host_of(service: str) -> str:
    s = (service or "").strip().lower()
    if "://" not in s:
        s = "https://" + s
    return (urlparse(s).hostname or "").strip(".")


def candidate_hosts(service: str) -> list[str]:
    host = host_of(service)
    if not host:
        return []
    base = registrable_domain(host) or host
    out = [host]
    for sub in ("", "auth.", "login.", "oauth.", "accounts.", "api.", "id."):
        h = f"{sub}{base}"
        if h not in out:
            out.append(h)
    return out


def _get_json(http: Http, url: str) -> Optional[dict]:
    try:
        status, headers, body = http("GET", url, None, {"Accept": "application/json"}, None, 10.0)
    except OAuthError:
        return None
    if status != 200:
        return None
    data = parse_body(body, headers)
    return data or None


def _well_known(issuer: str, suffix: str) -> list[str]:
    """RFC 8414 §3: the well-known segment goes between host and path."""
    p = urlparse(issuer)
    path = p.path.rstrip("/")
    base = f"{p.scheme}://{p.netloc}"
    urls = [f"{base}/.well-known/{suffix}{path}"] if path else []
    urls.append(f"{base}/.well-known/{suffix}")
    if path:
        urls.append(f"{base}{path}/.well-known/{suffix}")
    return urls


def metadata_for_issuer(issuer: str, http: Optional[Http] = None) -> Optional[dict]:
    http = http or urllib_http
    for suffix in ("oauth-authorization-server", "openid-configuration"):
        for url in _well_known(issuer, suffix):
            data = _get_json(http, url)
            if data and data.get("authorization_endpoint") or (data and data.get("token_endpoint")):
                data["_source"] = url
                return data
    return None


def discover(service: str, http: Optional[Http] = None) -> dict:
    """Find a service's OAuth metadata from its own well-known documents.
    Returns {ok, source, endpoints…, scopes_supported, pkce} or {ok: False, tried}."""
    http = http or urllib_http
    tried = []
    for host in candidate_hosts(service):
        issuer = f"https://{host}"
        tried.append(host)
        meta = metadata_for_issuer(issuer, http)
        if not meta:
            continue
        found = from_metadata(meta)
        problems = check_endpoints(found, service)
        if problems:
            return {"ok": False, "tried": tried, "error": "; ".join(problems)}
        return {"ok": True, **found, "source": meta.get("_source", "")}
    return {"ok": False, "tried": tried,
            "error": "no OAuth metadata published; look the endpoints up in the developer docs"}


def from_metadata(meta: dict) -> dict:
    methods = meta.get("code_challenge_methods_supported") or []
    auth_methods = meta.get("token_endpoint_auth_methods_supported") or []
    client_auth = "none"
    if auth_methods and "none" not in auth_methods:
        client_auth = "client_secret_basic" if "client_secret_basic" in auth_methods \
            else "client_secret_post"
    return {
        "issuer": meta.get("issuer", ""),
        "authorize_url": meta.get("authorization_endpoint", ""),
        "token_url": meta.get("token_endpoint", ""),
        "revoke_url": meta.get("revocation_endpoint", ""),
        "device_url": meta.get("device_authorization_endpoint", ""),
        "registration_url": meta.get("registration_endpoint", ""),
        "scopes_supported": list(meta.get("scopes_supported") or [])[:60],
        "pkce": (not methods) or ("S256" in methods),
        "client_auth": client_auth,
    }


def check_endpoints(values: dict, service: str, *, allow_hosts: tuple = ()) -> list[str]:
    """Every endpoint must be HTTPS and on the service's registrable domain (or a
    host the caller explicitly allows). Returns the problems, empty when fine."""
    want = registrable_domain(host_of(service)) or host_of(service)
    problems = []
    for key in ("authorize_url", "token_url", "revoke_url", "device_url", "registration_url",
                "api_base"):
        url = str(values.get(key) or "")
        if not url:
            continue
        if not _https(url):
            problems.append(f"{key} {url} isn't HTTPS")
            continue
        host = urlparse(url).hostname or ""
        if host in allow_hosts:
            continue
        if host in ("127.0.0.1", "localhost", "::1"):
            continue
        if (registrable_domain(host) or host) != want:
            problems.append(f"{key} is on {host}, not {want}")
    return problems


def review(values: dict, service: str, *, from_docs: bool) -> dict:
    """The gate for a custom connector's endpoints (18.13 step 3): refuse off-domain
    or plain-HTTP ones; anything read from docs needs the user's confirmation."""
    problems = check_endpoints(values, service)
    if problems:
        return {"ok": False, "problems": problems}
    return {"ok": True, "needs_confirmation": bool(from_docs),
            "show": {k: values.get(k) for k in ("authorize_url", "token_url", "device_url",
                                                 "revoke_url", "api_base") if values.get(k)}}


def register_client(registration_url: str, redirect_uris: list[str], client_name: str,
                    http: Optional[Http] = None, scope: str = "",
                    public: bool = True) -> dict:
    """RFC 7591. Returns {client_id, client_secret?, token_endpoint_auth_method}."""
    http = http or urllib_http
    body = {"client_name": client_name, "redirect_uris": redirect_uris,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none" if public else "client_secret_basic"}
    if scope:
        body["scope"] = scope
    status, headers, raw = http("POST", registration_url, None,
                                {"Content-Type": "application/json"}, body, 20.0)
    data = parse_body(raw, headers)
    if status >= 400 or not data.get("client_id"):
        msg = data.get("error_description") or data.get("error") or f"HTTP {status}"
        raise OAuthError(f"client registration was refused ({str(msg)[:160]})")
    return {"client_id": str(data["client_id"]),
            "client_secret": str(data.get("client_secret") or ""),
            "token_endpoint_auth_method": str(data.get("token_endpoint_auth_method") or
                                              body["token_endpoint_auth_method"])}


_RM_RE = re.compile(r'resource_metadata="([^"]+)"')
_SCOPE_RE = re.compile(r'scope="([^"]+)"')


def protected_resource(resource_url: str, www_authenticate: str = "",
                       http: Optional[Http] = None) -> Optional[dict]:
    """RFC 9728: the protected resource's metadata (authorization_servers, scopes).
    Tries the header's ``resource_metadata`` first, then the well-known paths."""
    http = http or urllib_http
    urls = []
    m = _RM_RE.search(www_authenticate or "")
    if m and _https(m.group(1)):
        urls.append(m.group(1))
    p = urlparse(resource_url)
    base = f"{p.scheme}://{p.netloc}"
    path = p.path.rstrip("/")
    if path:
        urls.append(f"{base}/.well-known/oauth-protected-resource{path}")
    urls.append(f"{base}/.well-known/oauth-protected-resource")
    for url in urls:
        data = _get_json(http, url)
        if data and data.get("authorization_servers"):
            hint = _SCOPE_RE.search(www_authenticate or "")
            if hint and not data.get("scopes_supported"):
                data["scopes_supported"] = hint.group(1).split()
            data["_source"] = url
            return data
    return None


def dumps_safe(values: dict) -> str:
    return json.dumps({k: v for k, v in values.items() if not k.startswith("_")}, indent=1)
