"""Multi-device gateway routes (Phase 8).

Linked devices — the Android app, another desktop pointing at this instance,
a browser on the LAN — authenticate with their own revocable device key.

Public (no key):
  GET  /api/gateway/info     — name / version / whether a key is required
  POST /api/devices/pair     — redeem a pairing code for a device key

Keyed:
  POST   /api/devices/pairing  — mint a pairing code (+ QR + namma:// link)
  GET    /api/devices          — linked devices, gateway URLs
  GET    /api/devices/me       — the calling device
  PATCH  /api/devices/{id}     — rename
  DELETE /api/devices/{id}     — revoke (the key stops working at once)
  GET    /api/devices/inbox    — proactive messages queued for the app
  GET    /api/gateway/settings — public URL + reachability
  POST   /api/gateway/settings — set server.public_url

The auth decision itself lives in :func:`authorize`, shared by the HTTP
middleware and the WebSocket upgrade in ``api.py``.
"""
from __future__ import annotations

import hmac
import time
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from namma_agent.core.logger import logger

# Paths anyone may call: health checks, the app's "is this a Namma server?"
# probe, and the pairing redemption (rate-limited, single-use codes).
PUBLIC_PATHS = ("/api/health", "/api/gateway/info", "/api/devices/pair")
# What a linked device may NOT do even with a valid key: stop, update or
# uninstall the instance (a phone can't restart an OCI VM's service), or drive
# the desktop shell's window hooks.
# Updating is allowed from a linked device: it is how the desktop app (linked to a
# hosted agent) updates that agent, and it only ever installs an official release.
DEVICE_DENIED_PREFIXES = ("/api/shutdown", "/api/uninstall",
                          "/api/desktop/", "/api/autostart")
_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}
_FORWARD_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "cf-connecting-ip")


def client_address(scope_client, headers) -> str:
    """The caller's address — the first X-Forwarded-For hop when proxied."""
    fwd = headers.get("x-forwarded-for") or headers.get("x-real-ip") or \
        headers.get("cf-connecting-ip") or ""
    if fwd:
        return fwd.split(",")[0].strip()[:64]
    return (getattr(scope_client, "host", "") or "")[:64]


def is_remote(scope_client, headers) -> bool:
    """True unless the request came straight from this machine. A request
    relayed by a reverse proxy (Caddy / nginx / a tunnel on the same box) is
    remote even though its socket peer is 127.0.0.1."""
    if any(headers.get(h) for h in _FORWARD_HEADERS):
        return True
    host = getattr(scope_client, "host", "") or ""
    return not (host in _LOCAL_HOSTS or host.startswith("127."))


def supplied_token(headers, query) -> str:
    tok = headers.get("x-namma-token") or query.get("token") or ""
    authz = headers.get("authorization", "")
    if not tok and authz.lower().startswith("bearer "):
        tok = authz[7:]
    return (tok or "").strip()


def authorize(service, master: str, token: str, remote: bool,
              address: str = "") -> Optional[dict]:
    """Decide one request. Returns the principal or None (refuse).

    * the master token (``server.auth_token`` / ``NAMMA_AUTH_TOKEN``) → owner
    * a live device key → that device
    * no master token configured: local callers are let in (the desktop app);
      remote callers too *until the first device is ever linked* — from then on
      a remote caller needs a key, even after every device is revoked. (Set a master token on any public server.)
    """
    if master and token and hmac.compare_digest(token, master):
        return {"kind": "owner"}
    store = _store(service)
    if token and store is not None:
        dev = store.authenticate(token, address)
        if dev:
            return {"kind": "device", "device_id": dev["id"]}
    if master:
        return None
    if not remote:
        return {"kind": "local"}
    if remote_requires_key(getattr(service, "config", None)):
        return None
    try:
        linked = store.ever_linked() if store is not None else False
    except Exception:  # noqa: BLE001
        linked = False
    return None if linked else {"kind": "open"}


def remote_requires_key(config: Optional[dict] = None) -> bool:
    """Refuse key-less remote callers even before any device is linked: set by
    `namma serve --lan/--tunnel` (NAMMA_REMOTE_REQUIRES_KEY=1) or
    ``server.require_key_for_remote: true``."""
    import os
    if os.environ.get("NAMMA_REMOTE_REQUIRES_KEY", "").strip().lower() in ("1", "true", "yes"):
        return True
    return bool(((config or {}).get("server") or {}).get("require_key_for_remote", False))


def _store(service):
    try:
        return service.devices
    except Exception:  # noqa: BLE001 — test doubles without a device store
        return None


def device_may_call(path: str) -> bool:
    return not any(path.startswith(p) for p in DEVICE_DENIED_PREFIXES)


class PairBody(BaseModel):
    code: str
    name: str = ""
    platform: str = "other"
    app_version: str = ""


class PairingBody(BaseModel):
    label: str = ""
    url: str = ""


class RenameDeviceBody(BaseModel):
    name: str


class GatewaySettingsBody(BaseModel):
    public_url: str = ""


class LanBody(BaseModel):
    enabled: bool = True
    port: int = 8765


class TunnelBody(BaseModel):
    kind: str = ""          # "cloudflared" | "ngrok" | "" (stop)


def register_gateway_routes(app: FastAPI, service, master_token) -> None:
    """``master_token`` is a zero-arg callable returning the current master
    token (it can change at runtime when Settings saves one)."""

    from namma_agent.config import assistant_name as _an
    from namma_agent.config import server_bind
    from namma_agent.core.lan import DEFAULT_LAN_PORT, lan

    srv_cfg = (getattr(service, "config", None) or {}).get("server") or {}
    if srv_cfg.get("lan_access"):
        lan().start(app, int(srv_cfg.get("lan_port") or DEFAULT_LAN_PORT), _an(getattr(service, "config", None)))
    else:
        try:
            host, _p = server_bind(getattr(service, "config", None))
            if host not in ("127.0.0.1", "localhost", "::1"):
                lan().start_discovery(_an(getattr(service, "config", None)))   # `serve --lan`, Docker, VPS
        except Exception:  # noqa: BLE001
            pass

    def store():
        s = _store(service)
        if s is None:
            raise RuntimeError("linked devices are unavailable in this build")
        return s

    def _base(request: Request) -> str:
        proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
        return f"{proto}://{host}" if host else ""

    @app.get("/api/gateway/info")
    def gateway_info(request: Request):
        from namma_agent.config import assistant_name
        from namma_agent.version import __version__

        remote = is_remote(request.client, request.headers)
        token = supplied_token(request.headers, request.query_params)
        principal = authorize(service, master_token(), token, remote,
                              client_address(request.client, request.headers))
        return {"ok": True, "product": "namma-agent", "api": 1,
                "name": assistant_name(getattr(service, "config", None)),
                "version": __version__, "server_time": time.time(),
                # True when THIS caller needs a key (it should pair first).
                "auth_required": principal is None,
                "authenticated": bool(principal and principal["kind"] in ("owner", "device")),
                "pairing": True}

    @app.post("/api/devices/pair")
    def pair(body: PairBody, request: Request):
        addr = client_address(request.client, request.headers)
        result, err = store().redeem(body.code, body.name, body.platform, addr,
                                     body.app_version)
        if err:
            status = 429 if "Too many" in err else 400
            return JSONResponse({"ok": False, "error": err}, status_code=status)
        logger.info("[gateway] linked %s device %r from %s",
                    result["device"]["platform"], result["device"]["name"], addr or "?")
        from namma_agent.config import assistant_name
        from namma_agent.core.devices import gateway_urls
        _publish(service, {"type": "device_linked", "device": result["device"]})
        # The agent's addresses (public URL, LAN): a device linked through one
        # route (the desktop's relay at home) can then reach the same agent on
        # another network with the same key.
        return {"ok": True, "token": result["token"], "device": result["device"],
                "name": assistant_name(getattr(service, "config", None)),
                "urls": gateway_urls(getattr(service, "config", None), _base(request))}

    @app.post("/api/devices/pairing")
    def create_pairing(request: Request, body: Optional[PairingBody] = None):
        from namma_agent.core.devices import (
            gateway_urls,
            pairing_link,
            pairing_qr_link,
            qr_svg_data_uri,
        )
        body = body or PairingBody()
        code = store().create_code(body.label)
        urls = gateway_urls(getattr(service, "config", None), _base(request))
        url = (body.url or "").strip().rstrip("/") or urls["best"]
        link = pairing_link(url, code["code"]) if url else ""
        qr_link = pairing_qr_link(url, code["code"]) if url else ""
        return {"ok": True, **code, "url": url, "urls": urls, "link": link, "qr_link": qr_link,
                "qr": qr_svg_data_uri(qr_link) if qr_link else ""}

    @app.get("/pair", include_in_schema=False)
    def pair_page():
        """Where a pairing QR lands in a phone's camera app: open the app with the code."""
        from fastapi.responses import HTMLResponse

        from namma_agent.config import assistant_name
        name = _html_escape(assistant_name(getattr(service, "config", None)))
        return HTMLResponse(_PAIR_PAGE.replace("{{NAME}}", name),
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    @app.get("/api/devices")
    def list_devices(request: Request):
        from namma_agent.core.devices import gateway_urls
        principal = getattr(request.state, "principal", None) or {}
        return {"devices": store().list(), "pending_codes": store().pending_codes(),
                "me": principal.get("device_id", ""),
                "urls": gateway_urls(getattr(service, "config", None), _base(request)),
                "master_token": bool(master_token())}

    @app.get("/api/devices/me")
    def device_me(request: Request):
        principal = getattr(request.state, "principal", None) or {}
        did = principal.get("device_id")
        return {"kind": principal.get("kind", "local"),
                "device": store().get(did) if did else None}

    @app.get("/api/devices/access-key")
    def access_key(request: Request):
        """The key THIS caller is using, so the owner can see it again later (Settings
        → Devices → Access key). It only echoes the key the request itself carried:
        the server's master token to a caller that sent it, a device its own key —
        a linked device never learns the master token. Local no-token callers get none."""
        from namma_agent.core import desktop
        principal = getattr(request.state, "principal", None) or {}
        kind = principal.get("kind") or "local"
        key = supplied_token(request.headers, request.query_params) if kind in ("owner", "device") else ""
        if kind == "owner" and desktop.enabled():
            # The standalone desktop app's engine: its key is a random one made fresh
            # at every launch, private to the app. It is not an access key and is
            # never shown; other devices link with their own keys.
            kind, key = "desktop", ""
        return JSONResponse({"kind": kind, "key": key or "",
                             "master_token": bool(master_token()),
                             "device": store().get(principal["device_id"])
                             if principal.get("device_id") else None},
                            headers={"Cache-Control": "no-store"})

    @app.patch("/api/devices/{device_id}")
    def rename_device(device_id: str, body: RenameDeviceBody):
        ok = store().rename(device_id, body.name)
        return {"ok": ok, "device": store().get(device_id)}

    @app.delete("/api/devices/{device_id}")
    def revoke_device(device_id: str):
        ok = store().revoke(device_id)
        if ok:
            logger.info("[gateway] revoked device %s", device_id)
            _publish(service, {"type": "device_revoked", "device_id": device_id})
        return {"ok": ok, "devices": store().list()}

    @app.get("/api/devices/inbox")
    def device_inbox(after: int = 0, limit: int = 50):
        return {"notifications": store().inbox(after, limit)}

    @app.get("/api/gateway/settings")
    def gateway_settings(request: Request):
        from namma_agent.core.devices import gateway_urls
        return {"urls": gateway_urls(getattr(service, "config", None), _base(request)), "lan": lan().status(),
                "master_token": bool(master_token()),
                "devices": store().count()}

    @app.get("/api/gateway/lan")
    def lan_status():
        return lan().status()

    @app.post("/api/gateway/lan")
    def set_lan(body: LanBody):
        """Allow phones on this Wi-Fi (a second listener on 0.0.0.0:<port>)."""
        from namma_agent.config import update_config
        port = max(1024, min(int(body.port or DEFAULT_LAN_PORT), 65535))
        st = lan().start(app, port, _an(getattr(service, "config", None))) if body.enabled else lan().stop()
        new_cfg = update_config({"server": {"lan_access": bool(body.enabled and st.get("enabled")), "lan_port": port}})
        replace = getattr(service, "_replace_config", None)
        if callable(replace):
            replace(new_cfg)
        return st

    @app.post("/api/gateway/tunnel")
    def set_tunnel(body: TunnelBody):
        """Share over the internet: start (kind) or stop ("") a tunnel."""
        if not body.kind:
            lan().stop_tunnel()
            return lan().status()
        return lan().start_tunnel(body.kind)

    @app.post("/api/gateway/settings")
    def save_gateway_settings(body: GatewaySettingsBody, request: Request):
        from namma_agent.config import update_config
        from namma_agent.core.devices import gateway_urls

        url = (body.public_url or "").strip().rstrip("/")
        if url and not url.startswith(("http://", "https://")):
            return {"ok": False, "error": "The public URL must start with http:// or https://"}
        new_cfg = update_config({"server": {"public_url": url}})
        replace = getattr(service, "_replace_config", None)
        if callable(replace):
            replace(new_cfg)
        return {"ok": True, "urls": gateway_urls(getattr(service, "config", None), _base(request))}


def _publish(service, event: dict) -> None:
    try:
        payload = {k: v for k, v in event.items() if k != "type"}
        service.broadcast.publish(event["type"], payload)
    except Exception:  # noqa: BLE001 — best-effort UI refresh
        pass


def _html_escape(text: str) -> str:
    import html
    return html.escape(str(text or ""), quote=True)


# The page a pairing QR opens in a camera app. The code is read from the URL
# fragment (never sent to the server) and handed to the app as a namma:// link.
_PAIR_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Link your phone · {{NAME}}</title>
<style>
:root{color-scheme:light dark;--bg:#f6f7fb;--fg:#15171c;--muted:#5d6370;--card:#fff;--line:#e3e6ee;--accent:#2f6df6}
@media (prefers-color-scheme:dark){:root{--bg:#101218;--fg:#e9ebf1;--muted:#a1a7b4;--card:#181b23;--line:#2a2f3a;--accent:#5b8cff}}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:420px;margin:0 auto;padding:40px 20px}
h1{font:600 26px/1.25 Georgia,serif;margin:0 0 8px}
p{color:var(--muted);margin:0 0 20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:20px;margin-bottom:16px}
a.btn{display:block;text-align:center;background:var(--accent);color:#fff;text-decoration:none;font-weight:600;padding:14px;border-radius:12px}
.code{font:600 28px/1 ui-monospace,monospace;letter-spacing:3px;text-align:center;margin:8px 0 4px}
small{color:var(--muted)}
</style></head>
<body><main>
<h1>Link your phone to {{NAME}}</h1>
<p>Open the Namma Agent app to finish. The code works once and expires after 10 minutes.</p>
<div class="card"><a class="btn" id="open" href="#">Open in the Namma Agent app</a></div>
<div class="card"><small>Or type this in the app (Connect &rarr; Pairing code), with this address:</small>
<div class="code" id="code">&mdash;</div><small id="addr"></small></div>
<p><small>No app yet? Get <b>NammaAgent-&lt;version&gt;.apk</b> from the project's GitHub releases.</small></p>
</main>
<script>
(function(){
  var m=/[#&]code=([A-Za-z0-9-]+)/.exec(location.hash||"");
  var code=m?m[1].toUpperCase().replace(/-/g,""):"";
  var base=location.origin+location.pathname.replace(/\/pair\/?$/,"");
  document.getElementById("addr").textContent=base;
  document.getElementById("code").textContent=code?code.slice(0,4)+"-"+code.slice(4):"(missing)";
  var link="namma://pair?url="+encodeURIComponent(base)+"&code="+encodeURIComponent(code);
  document.getElementById("open").href=link;
  if(code){ setTimeout(function(){ location.href=link; }, 300); }
})();
</script></body></html>"""
