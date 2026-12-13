"""MCP authorization (Phase 18.2): sign in to a remote MCP server that uses OAuth.

The MCP spec's flow, end to end:

1. the server answers 401 with ``WWW-Authenticate: Bearer resource_metadata="…"``;
2. its protected-resource metadata (RFC 9728) names the authorization server;
3. that server's metadata (RFC 8414 / OpenID) gives the endpoints;
4. dynamic client registration (RFC 7591) gets a client where offered;
5. authorization code + PKCE with ``resource=<server URL>`` (RFC 8707);
6. the token goes to the Connector Hub; the HTTP client asks the hub for it and
   refreshes on 401.

The authorization server may live on another domain than the MCP server (the MCP
server's own metadata is the authority that names it), so it isn't domain-bound the
way a custom connector is — but it must be HTTPS, and the sign-in card shows its host.
"""
from __future__ import annotations

import re
import urllib.error
import urllib.request
from typing import Optional
from urllib.parse import urlparse

from namma_agent.core.connectors import discovery
from namma_agent.core.connectors.broker import Http, OAuthError, urllib_http
from namma_agent.core.connectors.spec import AuthSpec, _https


def connector_id(server: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", (server or "").lower()).strip("-")[:30] or "server"
    if not slug[0].isalpha():
        slug = "s" + slug
    return f"mcp-{slug}"


def probe_challenge(url: str, timeout: float = 10.0) -> str:
    """POST an unauthenticated initialize and return the 401's WWW-Authenticate
    header ("" when the server didn't ask for sign-in)."""
    body = (b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":'
            b'"2025-03-26","capabilities":{},"clientInfo":{"name":"Namma Agent","version":"2.0"}}}')
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    try:
        urllib.request.urlopen(req, timeout=timeout).close()  # noqa: S310
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return (exc.headers.get("WWW-Authenticate", "") if exc.headers else "") or "Bearer"
    except urllib.error.URLError:
        return ""
    return ""


def sign_in_spec(server: str, url: str, *, www_authenticate: str = "",
                 http: Optional[Http] = None, title: str = "") -> AuthSpec:
    """Discover how ``url`` signs in and return a connector spec for it."""
    http = http or urllib_http
    if not _https(url):
        raise OAuthError("MCP sign-in needs an https:// server URL")
    prm = discovery.protected_resource(url, www_authenticate, http)
    if prm:
        issuers = [s for s in prm.get("authorization_servers") or [] if _https(str(s))]
        if not issuers:
            raise OAuthError(f"{server} named no HTTPS authorization server")
        issuer = str(issuers[0])
        scopes = [str(s) for s in prm.get("scopes_supported") or []][:20]
    else:
        # Older servers (2025-03-26 spec): the MCP server's own origin is the issuer.
        p = urlparse(url)
        issuer = f"{p.scheme}://{p.netloc}"
        scopes = []
    meta = discovery.metadata_for_issuer(issuer, http)
    if not meta:
        raise OAuthError(f"couldn't find {server}'s sign-in endpoints (no OAuth metadata at {issuer})")
    found = discovery.from_metadata(meta)
    for key in ("authorize_url", "token_url", "registration_url", "revoke_url"):
        if found.get(key) and not _https(found[key]):
            raise OAuthError(f"{server}'s {key} isn't HTTPS; refusing to sign in")
    if not found.get("token_url") or not found.get("authorize_url"):
        raise OAuthError(f"{server}'s metadata is missing its authorize or token endpoint")
    host = urlparse(found["authorize_url"]).hostname or ""
    return AuthSpec.from_dict({
        "id": connector_id(server), "title": title or server, "kind": "oauth",
        "category": "mcp",
        "description": f"Remote MCP server {url} (signs in at {host}).",
        "authorize_url": found["authorize_url"], "token_url": found["token_url"],
        "revoke_url": found.get("revoke_url", ""),
        "registration_url": found.get("registration_url", ""),
        "scopes": scopes or [s for s in found.get("scopes_supported", []) if s in
                             ("openid", "offline_access")],
        "client_auth": "none", "pkce": True, "resource": url,
        "domain": host,
    })
