"""The service side of the Connector Hub (Phase 18): boot wiring and the methods the
API, Settings → Connectors and the Setup agent call. Mixed into NammaAgentService."""
from __future__ import annotations

import os
from typing import Optional

from namma_agent.core.logger import logger


class ConnectorsMixin:
    hub = None
    connector_tools = None
    addons = None
    addon_tools = None

    # -- boot ------------------------------------------------------------------

    def _init_connectors(self) -> None:
        from namma_agent.core.connectors.hub import ConnectorHub, set_hub
        from namma_agent.core.connectors.tokens import TokenStore, set_tokens
        from namma_agent.core.connectors.toolkit import ConnectorTools

        tokens = TokenStore()
        set_tokens(tokens)
        self.hub = ConnectorHub(tokens=tokens, config=lambda: self.config,
                                persist=self._persist_custom_connectors,
                                emit=self._connector_event, env=_env_or_store)
        set_hub(self.hub)
        self.hub.restore_mcp()
        self.connector_tools = ConnectorTools(self.hub, self.registry)
        self.connector_tools.register_generic()
        self.connector_tools.refresh()
        self.hub.on_change = self._connectors_changed
        from namma_agent.core.connectors.addons import AddonHub, AddonTools
        self.addons = AddonHub(config=lambda: self.config, env=_env_or_store, http=self.hub.http,
                               core_connected=self._core_connected)
        self.addon_tools = AddonTools(self.addons, self.registry)
        self.addon_tools.refresh()
        try:
            from namma_agent.mcp.manager import set_token_provider
            from namma_agent.mcp.oauth import connector_id
            set_token_provider(lambda server, force: self.hub.access_token(
                connector_id(server), force_refresh=force))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[connectors] MCP sign-in not wired: %s", exc)

    def _connectors_changed(self) -> None:
        self.connector_tools.refresh()

    def _core_connected(self) -> dict:
        """Connectors signed in directly: {id: title} (they win over add-ons)."""
        hub = self.hub
        return {s.id: s.title for s in hub.specs().values() if hub.tokens.accounts(s.id)}

    # -- aggregator add-ons (18.7) ---------------------------------------------

    def connector_addons(self) -> dict:
        return {"addons": self.addons.overview() if self.addons else [],
                "tools": self.addon_tools.names() if self.addon_tools else []}

    def connector_addon_update(self, aid: str, enabled: Optional[bool] = None,
                               read: Optional[bool] = None, write: Optional[bool] = None,
                               project_id: Optional[str] = None) -> dict:
        from namma_agent.config import update_config
        from namma_agent.core.connectors.addons import ADDONS
        if aid not in ADDONS:
            return {"ok": False, "error": f"no add-on {aid!r} (choose {', '.join(ADDONS)})"}
        patch = {k: v for k, v in (("enabled", enabled), ("read", read), ("write", write),
                                   ("project_id", project_id)) if v is not None}
        if patch:
            self._replace_config(update_config({"connectors": {"addons": {aid: patch}}}))
        tools = self.addon_tools.refresh() if self.addon_tools else []
        row = next(a for a in self.addons.overview() if a["id"] == aid)
        return {"ok": True, "addon": row, "tools": [t for t in tools if t.startswith(f"addon_{aid}_")]}

    def _persist_custom_connectors(self, custom: list) -> None:
        from namma_agent.config import update_config
        self._replace_config(update_config({"connectors": {"custom": custom}}))

    def _connector_event(self, kind: str, payload: dict) -> None:
        self.broadcast.publish(kind, payload)
        if kind == "connector_connected" and str(payload.get("connector", "")).startswith("mcp-"):
            self._reconnect_mcp_for(payload["connector"])

    def _reconnect_mcp_for(self, cid: str) -> None:
        from namma_agent.mcp.oauth import connector_id
        for s in self._mcp_servers_cfg():
            if connector_id(s.get("name") or "") == cid and s.get("enabled", True):
                with self._mcp_lock:
                    self._apply_one_mcp_server(s, True)

    # -- what Settings → Connectors shows ---------------------------------------

    def _redirect_base(self, request_base: str = "") -> str:
        public = str((self.config.get("server") or {}).get("public_url") or "").strip()
        if public or request_base:
            return (public or request_base).rstrip("/")
        # No HTTP request in hand (the Setup agent's connector_connect tool): use the
        # port this server actually listens on. The desktop shell picks a free port, so
        # a fixed :8000 sent Google's callback to nothing (ERR_CONNECTION_REFUSED).
        from namma_agent.config import server_bind
        _host, port = server_bind(self.config)
        return f"http://127.0.0.1:{port}"

    def _relay_url(self) -> str:
        return str((self.config.get("connectors") or {}).get("relay_url") or "").strip()

    def connectors_overview(self, request_base: str = "") -> dict:
        base = self._redirect_base(request_base)
        return {"ok": True, "connectors": self.hub.catalog(base), "redirect_base": base,
                "relay_url": self._relay_url()}

    def connector_connect(self, cid: str, label: str = "", request_base: str = "",
                          device: bool = False) -> dict:
        from namma_agent.core.connectors.broker import OAuthError
        from namma_agent.core.connectors.hub import ConnectorError
        try:
            return self.hub.connect(cid, redirect_base=self._redirect_base(request_base),
                                    label=label, relay_url=self._relay_url(), device=device)
        except (OAuthError, ConnectorError) as exc:
            return {"ok": False, "error": str(exc)}

    def connector_finish(self, cid: str, state: str, code: str, error: str = "") -> dict:
        from namma_agent.core.connectors.broker import OAuthError
        from namma_agent.core.connectors.hub import ConnectorError
        try:
            return {"ok": True, "account": self.hub.finish(cid, state, code, error)}
        except (OAuthError, ConnectorError) as exc:
            return {"ok": False, "error": str(exc)}

    def connector_device_poll(self, cid: str, flow_id: str) -> dict:
        from namma_agent.core.connectors.broker import OAuthError
        from namma_agent.core.connectors.hub import ConnectorError
        try:
            return self.hub.device_poll(cid, flow_id)
        except (OAuthError, ConnectorError) as exc:
            return {"ok": False, "status": "error", "error": str(exc)}

    def connector_device_watch(self, cid: str, flow_id: str, interval: float = 5.0,
                               expires_in: float = 600.0) -> None:
        """Poll a device-code sign-in in the background until it's approved, denied or
        expired (messaging channels have no card to poll it). Events fire as usual."""
        import threading
        import time

        def run() -> None:
            deadline = time.time() + min(max(expires_in, 30.0), 1800.0)
            wait = max(interval, 2.0)
            while time.time() < deadline:
                time.sleep(wait)
                r = self.connector_device_poll(cid, flow_id)
                status = r.get("status")
                if status == "slow_down":
                    wait += 5
                elif status != "pending":
                    return

        threading.Thread(target=run, name=f"connector-device-{cid}", daemon=True).start()

    def connector_set_credential(self, cid: str, value: str, label: str = "") -> dict:
        from namma_agent.core.connectors.hub import ConnectorError
        try:
            return {"ok": True, "account": self.hub.set_credential(cid, value, label)}
        except ConnectorError as exc:
            return {"ok": False, "error": str(exc)}

    def connector_update(self, cid: str, read: Optional[bool] = None, write: Optional[bool] = None,
                         default_account: str = "", client_id: str = "") -> dict:
        from namma_agent.core.connectors.hub import ConnectorError
        try:
            if client_id:
                self.hub.set_client_id(cid, client_id)
            if read is not None or write is not None:
                self.hub.set_toggles(cid, read, write)
            if default_account:
                self.hub.set_default(cid, default_account)
        except (ConnectorError, LookupError) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "connector": self.hub.describe(self.hub.spec(cid))}

    def connector_test(self, cid: str, account: str = "") -> dict:
        from namma_agent.core.connectors.hub import ConnectorError
        try:
            return self.hub.test(cid, account)
        except ConnectorError as exc:
            return {"ok": False, "detail": str(exc)}

    def connector_disconnect(self, cid: str, account: str = "") -> dict:
        from namma_agent.core.connectors.hub import ConnectorError
        try:
            return self.hub.disconnect(cid, account)
        except (ConnectorError, LookupError) as exc:
            return {"ok": False, "error": str(exc)}

    def connector_save_custom(self, definition: dict, from_docs: bool = False,
                              confirmed: bool = False, service: str = "") -> dict:
        return self.hub.save_custom(definition, from_docs=from_docs, confirmed=confirmed,
                                    service=service)

    def connector_delete_custom(self, cid: str) -> dict:
        return self.hub.delete_custom(cid)

    def connector_export(self, cid: str, as_plugin: bool = False) -> dict:
        """The definition without secrets; ``as_plugin`` wraps it as a plugin bundle
        (18.13 step 8) that installs through the plugin permission prompt."""
        from namma_agent.core.connectors.hub import ConnectorError
        try:
            bundle = self.hub.export(cid)
        except ConnectorError as exc:
            return {"ok": False, "error": str(exc)}
        if as_plugin:
            from namma_agent.core.plugins import connector_bundle
            bundle = connector_bundle(bundle["connector"])
        return {"ok": True, "bundle": bundle}

    def connector_import(self, bundle: dict, confirmed: bool = False) -> dict:
        return self.hub.import_bundle(bundle, confirmed=confirmed)

    def connector_discover(self, service: str) -> dict:
        from namma_agent.core.connectors import discovery
        return discovery.discover(service, self.hub.http)

    # -- MCP servers that sign in with OAuth (18.2) -----------------------------

    def mcp_sign_in(self, name: str, request_base: str = "") -> dict:
        """Discover a configured remote MCP server's sign-in and start it."""
        from namma_agent.core.connectors.broker import OAuthError
        from namma_agent.core.connectors.hub import ConnectorError
        from namma_agent.mcp.oauth import probe_challenge, sign_in_spec
        server = next((s for s in self._mcp_servers_cfg() if s.get("name") == name), None)
        if server is None or not server.get("url"):
            return {"ok": False, "error": f"no remote MCP server named {name!r}"}
        status = self.mcp.status_of(name) if self.mcp else {}
        www = str(status.get("www_authenticate") or "") or probe_challenge(server["url"])
        try:
            spec = sign_in_spec(name, server["url"], www_authenticate=www, http=self.hub.http)
            self.hub.add_mcp(name, spec)
            if server.get("auth") != "oauth":
                server = {**server, "auth": "oauth"}
                self.mcp_add_server(server, replace=True)
            return self.hub.connect(spec.id, redirect_base=self._redirect_base(request_base),
                                    relay_url=self._relay_url())
        except (OAuthError, ConnectorError) as exc:
            return {"ok": False, "error": str(exc)}


def _env_or_store(name: str) -> str:
    """A client ID/secret from the environment, else straight from the vault (one
    saved this session through the secure field may not be bridged yet)."""
    if not name:
        return ""
    val = os.environ.get(name, "").strip()
    if val:
        return val
    try:
        from namma_agent.core.secrets import get_store
        return (get_store().get(name) or "").strip()
    except Exception:  # noqa: BLE001
        return ""
