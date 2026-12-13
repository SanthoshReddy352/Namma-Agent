"""Phase 8 — the multi-device gateway: pairing codes, device keys, the auth
decision (local / remote / proxied), device restrictions, the app inbox."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from namma_agent.core.devices import (
    AppInboxChannel,
    DeviceStore,
    format_code,
    normalize_code,
    pairing_link,
)
from namma_agent.core.memory import Database
from namma_agent.core.providers.base import LLMResponse, Provider
from namma_agent.core.tools import ToolRegistry
from namma_agent.server.api import create_app
from namma_agent.server.gateway_api import authorize, is_remote
from namma_agent.service import NammaAgentService

REMOTE = {"X-Forwarded-For": "203.0.113.9"}   # what a reverse proxy adds


class _Provider(Provider):
    name = "scripted"

    def __init__(self):
        super().__init__(model="scripted")

    def is_available(self):
        return True

    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        return LLMResponse(content="hi")


@pytest.fixture
def store(tmp_path):
    s = DeviceStore(tmp_path / "devices.sqlite3")
    yield s
    s.close()


def _client(store, monkeypatch, extra: dict | None = None):
    monkeypatch.delenv("NAMMA_AUTH_TOKEN", raising=False)
    cfg = {"persona": "core", "conversation": {}}
    cfg.update(extra or {})
    svc = NammaAgentService(config=cfg, provider=_Provider(), registry=ToolRegistry(),
                            db=Database(":memory:"))
    svc.__dict__["_devices"] = store
    return TestClient(create_app(svc)), svc


# ── store ───────────────────────────────────────────────────────────────────

def test_code_format_and_normalize():
    assert normalize_code(" k7qm-3xpd ") == "K7QM3XPD"
    assert format_code("k7qm3xpd") == "K7QM-3XPD"
    assert pairing_link("https://a.example", "k7qm-3xpd") == \
        "namma://pair?url=https%3A%2F%2Fa.example&code=K7QM3XPD"


def test_pair_redeem_is_single_use_and_key_is_hashed(store):
    code = store.create_code("Phone")["code"]
    res, err = store.redeem(code.lower(), "Pixel 9", "android", "1.2.3.4")
    assert not err and res["token"].startswith("nmd_")
    assert res["device"]["name"] == "Pixel 9" and res["device"]["platform"] == "android"
    # Single use.
    again, err2 = store.redeem(code, "x", "android")
    assert again is None and "expired" in err2
    # Only the hash is on disk.
    raw = store.path.read_bytes()
    assert res["token"].encode() not in raw
    assert store.authenticate(res["token"])["id"] == res["device"]["id"]


def test_revoke_kills_key_immediately(store):
    code = store.create_code()["code"]
    res, _ = store.redeem(code, "Tab", "android")
    assert store.authenticate(res["token"])          # cached now
    assert store.revoke(res["device"]["id"])
    assert store.authenticate(res["token"]) is None
    assert store.count() == 0


def test_expired_code_rejected(store, monkeypatch):
    import namma_agent.core.devices as d
    code = store.create_code()["code"]
    real = d.time.time
    monkeypatch.setattr(d.time, "time", lambda: real() + d.CODE_TTL_S + 1)
    res, err = store.redeem(code, "x")
    assert res is None and err


def test_pairing_is_rate_limited(store):
    for _ in range(8):
        store.redeem("WRONGCOD", "x", address="9.9.9.9")
    good = store.create_code()["code"]
    res, err = store.redeem(good, "x", address="9.9.9.9")
    assert res is None and "Too many" in err
    # Another address is unaffected.
    res2, _ = store.redeem(good, "x", address="8.8.8.8")
    assert res2


def test_inbox_push_splits_title_and_trims(store):
    nid = store.push("\U0001F4CB Morning brief\n\nRain at 4pm.")
    items = store.inbox()
    assert items[0]["id"] == nid
    assert items[0]["title"].endswith("Morning brief") and items[0]["body"] == "Rain at 4pm."
    assert store.inbox(after=nid) == []


def test_app_channel_only_available_with_devices(store):
    ch = AppInboxChannel(store)
    assert not ch.available and not ch.send("hello")
    store.redeem(store.create_code()["code"], "P", "android")
    assert ch.available and ch.send("hello")
    assert store.inbox()[0]["body"] == "hello"


# ── auth decision ───────────────────────────────────────────────────────────

class _Svc:
    def __init__(self, store):
        self.devices = store


def test_authorize_matrix(store):
    svc = _Svc(store)
    # No master token, no devices: local and remote both open (legacy).
    assert authorize(svc, "", "", remote=False)["kind"] == "local"
    assert authorize(svc, "", "", remote=True)["kind"] == "open"
    res, _ = store.redeem(store.create_code()["code"], "P", "android")
    # After the first link, remote callers need a key; local still passes.
    assert authorize(svc, "", "", remote=True) is None
    assert authorize(svc, "", "", remote=False)["kind"] == "local"
    assert authorize(svc, "", res["token"], remote=True)["kind"] == "device"
    # With a master token nobody gets in without a credential.
    assert authorize(svc, "m", "", remote=False) is None
    assert authorize(svc, "m", "m", remote=True)["kind"] == "owner"
    assert authorize(svc, "m", res["token"], remote=True)["kind"] == "device"


def test_proxied_loopback_counts_as_remote():
    class C:
        host = "127.0.0.1"
    assert not is_remote(C(), {})
    assert is_remote(C(), {"x-forwarded-for": "1.2.3.4"})


# ── HTTP + WebSocket ────────────────────────────────────────────────────────

def test_full_pairing_flow_over_http(store, monkeypatch):
    client, _ = _client(store, monkeypatch, {"server": {"public_url": "https://namma.example"}})
    info = client.get("/api/gateway/info", headers=REMOTE).json()
    assert info["product"] == "namma-agent" and info["auth_required"] is False
    made = client.post("/api/devices/pairing", json={"label": "Phone"}).json()
    assert made["url"] == "https://namma.example"
    assert made["link"].startswith("namma://pair?url=https%3A%2F%2Fnamma.example&code=")
    r = client.post("/api/devices/pair", headers=REMOTE,
                    json={"code": made["display"], "name": "Pixel", "platform": "android"})
    assert r.status_code == 200
    token = r.json()["token"]
    # The remote side is locked now…
    assert client.get("/api/config", headers=REMOTE).status_code == 401
    assert client.get("/api/gateway/info", headers=REMOTE).json()["auth_required"] is True
    # …and opens with the device key (Bearer, header or ?token=).
    auth = {**REMOTE, "Authorization": f"Bearer {token}"}
    assert client.get("/api/config", headers=auth).status_code == 200
    assert client.get(f"/api/config?token={token}", headers=REMOTE).status_code == 200
    me = client.get("/api/devices/me", headers=auth).json()
    assert me["kind"] == "device" and me["device"]["name"] == "Pixel"
    # A device may not shut the instance down.
    assert client.post("/api/shutdown", headers=auth).status_code == 403
    # Revoke → 401.
    did = me["device"]["id"]
    assert client.delete(f"/api/devices/{did}").json()["ok"]
    assert client.get("/api/config", headers=auth).status_code == 401


def test_bad_code_is_400(store, monkeypatch):
    client, _ = _client(store, monkeypatch)
    r = client.post("/api/devices/pair", json={"code": "NOPE1234", "name": "x"})
    assert r.status_code == 400 and not r.json()["ok"]


def test_websocket_accepts_device_key_and_refuses_without(store, monkeypatch):
    client, _ = _client(store, monkeypatch)
    res, _ = store.redeem(store.create_code()["code"], "P", "android")
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws", headers=REMOTE) as ws:
            ws.receive_json()
    with client.websocket_connect(f"/ws?token={res['token']}", headers=REMOTE) as ws:
        assert ws.receive_json()["type"] == "hello"


def test_inbox_and_settings_routes(store, monkeypatch):
    client, svc = _client(store, monkeypatch)
    store.push("hello phone")
    assert client.get("/api/devices/inbox").json()["notifications"][0]["body"] == "hello phone"
    bad = client.post("/api/gateway/settings", json={"public_url": "namma.example"}).json()
    assert not bad["ok"]
    ok = client.post("/api/gateway/settings", json={"public_url": "https://n.example/"}).json()
    assert ok["ok"] and ok["urls"]["public"] == "https://n.example"
    assert svc.config["server"]["public_url"] == "https://n.example"


# ── testing from source: --lan / --tunnel ───────────────────────────────────

def test_remote_requires_key_flag_closes_the_open_window(store, monkeypatch):
    svc = _Svc(store)
    assert authorize(svc, "", "", remote=True)["kind"] == "open"
    monkeypatch.setenv("NAMMA_REMOTE_REQUIRES_KEY", "1")
    assert authorize(svc, "", "", remote=True) is None          # no key, no entry
    assert authorize(svc, "", "", remote=False)["kind"] == "local"
    res, _ = store.redeem(store.create_code()["code"], "P", "android")
    assert authorize(svc, "", res["token"], remote=True)["kind"] == "device"


def test_config_can_require_keys_for_remote(store, monkeypatch):
    monkeypatch.delenv("NAMMA_REMOTE_REQUIRES_KEY", raising=False)
    svc = _Svc(store)
    svc.config = {"server": {"require_key_for_remote": True}}
    assert authorize(svc, "", "", remote=True) is None


def test_public_url_env_wins(monkeypatch):
    from namma_agent.core.devices import gateway_urls
    monkeypatch.setenv("NAMMA_PUBLIC_URL", "https://abc.trycloudflare.com/")
    urls = gateway_urls({"server": {"public_url": "https://other.example"}})
    assert urls["public"] == urls["best"] == "https://abc.trycloudflare.com"


def test_tunnel_url_parsing_and_missing_binary(monkeypatch):
    from namma_agent.core import tunnel
    line = "2026-11-28 INF |  https://quiet-lake-1234.trycloudflare.com  |"
    assert tunnel.parse_cloudflared_line(line) == "https://quiet-lake-1234.trycloudflare.com"
    assert tunnel.parse_ngrok_api({"tunnels": [{"public_url": "http://x"}, {"public_url": "https://y.ngrok.app"}]}) == "https://y.ngrok.app"
    monkeypatch.setattr(tunnel, "find_tunnel_binary", lambda kind: None)
    t, err = tunnel.start_tunnel("cloudflared", 8000)
    assert t is None and "isn't installed" in err and "winget" in err
    assert tunnel.start_tunnel("frp", 8000)[0] is None


# ── "Allow phones on this Wi-Fi": the desktop engine's LAN listener + discovery ──

def _free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _free_udp_port():
    """A UDP port the OS hands out on 0.0.0.0 — exactly how discovery binds. A free *TCP*
    port on 127.0.0.1 can still be in a reserved/excluded UDP range on Windows (CI,
    2026-11-29: WinError 10013, discovery off, the test failed)."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", 0))  # noqa: S104 — test-only probe for a bindable port
    p = s.getsockname()[1]
    s.close()
    return p


def test_lan_listener_serves_app_and_answers_discovery(monkeypatch):
    import json as _json
    import socket
    import time
    import urllib.request

    from fastapi import FastAPI

    from namma_agent.core.lan import LanAccess
    monkeypatch.delenv("NAMMA_REMOTE_REQUIRES_KEY", raising=False)
    app = FastAPI()
    app.get("/ping")(lambda: {"pong": True})
    lan = LanAccess(discovery_port=_free_udp_port())
    port = _free_port()
    st = lan.start(app, port, "Jarvis")
    try:
        assert st["enabled"] and st["port"] == port and st["discovery"]
        import os
        assert os.environ.get("NAMMA_REMOTE_REQUIRES_KEY") == "1"   # LAN never sees an open agent
        for _ in range(50):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/ping", timeout=1) as r:
                    assert _json.load(r) == {"pong": True}
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("LAN listener never answered")
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(3)
        s.sendto(b"NAMMA_DISCOVER", ("127.0.0.1", lan.discovery_port))
        reply = _json.loads(s.recvfrom(1024)[0])
        s.close()
        assert reply["product"] == "namma-agent" and reply["name"] == "Jarvis"
        assert reply["url"].endswith(f":{port}")
    finally:
        lan.stop()
        monkeypatch.delenv("NAMMA_REMOTE_REQUIRES_KEY", raising=False)
    assert not lan.running


def test_lan_port_in_use_is_reported():
    import socket

    from fastapi import FastAPI

    from namma_agent.core.lan import LanAccess
    busy = socket.socket()
    busy.bind(("0.0.0.0", 0))
    busy.listen(1)
    port = busy.getsockname()[1]
    try:
        st = LanAccess(discovery_port=_free_udp_port()).start(FastAPI(), port)
        assert not st["enabled"] and "in use" in st["error"]
    finally:
        busy.close()


def test_lan_routes_toggle_and_persist(store, monkeypatch):
    import namma_agent.core.lan as lanmod
    from namma_agent.core.lan import LanAccess
    monkeypatch.setattr(lanmod, "_LAN", LanAccess(discovery_port=_free_udp_port()))
    client, svc = _client(store, monkeypatch)
    port = _free_port()
    try:
        st = client.post("/api/gateway/lan", json={"enabled": True, "port": port}).json()
        assert st["enabled"] and st["port"] == port
        assert svc.config["server"]["lan_access"] is True and svc.config["server"]["lan_port"] == port
        assert client.get("/api/gateway/settings").json()["lan"]["enabled"]
        # The pairing QR now carries a LAN address.
        desk = {"host": "127.0.0.1:8000"}               # the desktop window asks via loopback
        assert client.post("/api/devices/pairing", json={}, headers=desk).json()["url"].endswith(f":{port}")
        st = client.post("/api/gateway/lan", json={"enabled": False, "port": port}).json()
        assert not st["enabled"] and svc.config["server"]["lan_access"] is False
    finally:
        lanmod._LAN.stop()
        monkeypatch.delenv("NAMMA_REMOTE_REQUIRES_KEY", raising=False)


def test_tunnel_route_reports_missing_binary(store, monkeypatch):
    import namma_agent.core.lan as lanmod
    from namma_agent.core import tunnel
    from namma_agent.core.lan import LanAccess
    monkeypatch.setattr(lanmod, "_LAN", LanAccess(discovery_port=_free_udp_port()))
    monkeypatch.setattr(tunnel, "find_tunnel_binary", lambda kind: None)
    client, _ = _client(store, monkeypatch)
    st = client.post("/api/gateway/tunnel", json={"kind": "cloudflared"}).json()
    assert st["tunnel"]["url"] == "" and "isn't installed" in st["tunnel"]["error"]
    monkeypatch.delenv("NAMMA_REMOTE_REQUIRES_KEY", raising=False)


def test_access_key_echoes_only_the_callers_own_key(store, monkeypatch):
    client, _svc = _client(store, monkeypatch)
    monkeypatch.setenv("NAMMA_AUTH_TOKEN", "master-secret")
    owner = client.get("/api/devices/access-key", headers={"Authorization": "Bearer master-secret"})
    assert owner.json()["kind"] == "owner" and owner.json()["key"] == "master-secret"
    assert owner.headers["cache-control"] == "no-store"
    code = store.create_code("Laptop")["code"]
    dev = client.post("/api/devices/pair", json={"code": code, "name": "Browser", "platform": "web"}).json()
    mine = client.get("/api/devices/access-key", headers={"Authorization": f"Bearer {dev['token']}"}).json()
    assert mine["kind"] == "device" and mine["key"] == dev["token"] and "master-secret" not in str(mine)
    assert mine["device"]["name"] == "Browser"
    assert client.get("/api/devices/access-key").status_code == 401


def test_the_standalone_desktop_never_shows_its_launch_key(store, monkeypatch):
    client, _svc = _client(store, monkeypatch)
    monkeypatch.setenv("NAMMA_AUTH_TOKEN", "per-launch-key")
    monkeypatch.setattr("namma_agent.core.desktop.enabled", lambda: True)
    r = client.get("/api/devices/access-key", headers={"X-Namma-Token": "per-launch-key"}).json()
    assert r["kind"] == "desktop" and r["key"] == "" and "per-launch-key" not in str(r)
