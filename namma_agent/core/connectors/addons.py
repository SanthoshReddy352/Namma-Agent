"""Aggregator add-ons (Phase 18.7, decision D-4: core in the app, aggregators optional).

Composio, Pipedream Connect and Nango each hold sign-ins to hundreds of apps. A user
who already has an account there can switch one on: its apps then appear as one more
connector group, behind the same action gate and read/write toggles as everything else.

Rules:
* off by default; switched on in Setup mode or Settings → Connectors with the user's
  own key (kept in the vault, named by ``key_env``);
* the app warns that the credentials for those apps live with the third party;
* switching an add-on off removes its tools;
* core connectors never depend on an add-on, and when a service is connected directly
  (Notion, GitHub…) the add-on refuses to call it: the core connector wins.

The add-ons' proxy endpoints are written from their public docs and tested against
mocks; they haven't been run against the live services yet.
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib.parse import quote, urlencode, urlparse

from namma_agent.core.tools import ToolRegistry, ToolResult

CATEGORY = "connectors"
WARNING = ("The sign-ins for apps reached through {title} are stored by {title}, not in "
           "this app's vault. Anyone with your {title} key can use them.")
_MAX_BODY = 60_000


@dataclass(frozen=True)
class Addon:
    id: str
    title: str
    key_env: str
    api_base: str
    docs_url: str
    needs_project: bool = False      # Pipedream: a project id

    def headers(self, key: str) -> dict:
        if self.id == "composio":
            return {"x-api-key": key, "Accept": "application/json"}
        return {"Authorization": f"Bearer {key}", "Accept": "application/json"}


ADDONS: dict[str, Addon] = {a.id: a for a in (
    Addon("composio", "Composio", "COMPOSIO_API_KEY", "https://backend.composio.dev",
          "https://app.composio.dev/developers"),
    Addon("pipedream", "Pipedream Connect", "PIPEDREAM_ACCESS_TOKEN", "https://api.pipedream.com",
          "https://pipedream.com/settings/api", needs_project=True),
    Addon("nango", "Nango", "NANGO_SECRET_KEY", "https://api.nango.dev",
          "https://app.nango.dev/environment-settings"),
)}


class AddonError(RuntimeError):
    pass


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


class AddonHub:
    """Runs the enabled add-ons. ``config()`` returns the app config; ``env(name)``
    reads a vault secret; ``http`` is the hub's HTTP function (mockable)."""

    def __init__(self, config: Callable[[], dict], env: Callable[[str], str], http,
                 core_connected: Callable[[], dict]):
        self._config, self._env, self.http = config, env, http
        self._core_connected = core_connected     # {connector id: title} connected directly

    # -- settings ----------------------------------------------------------------

    def settings(self, aid: str) -> dict:
        raw = ((self._config() or {}).get("connectors") or {}).get("addons") or {}
        s = dict(raw.get(aid) or {})
        return {"enabled": bool(s.get("enabled", False)), "read": bool(s.get("read", True)),
                "write": bool(s.get("write", False)), "project_id": str(s.get("project_id") or ""),
                "external_user_id": str(s.get("external_user_id") or "namma-owner")}

    def overview(self) -> list[dict]:
        out = []
        for a in ADDONS.values():
            s = self.settings(a.id)
            out.append({"id": a.id, "title": a.title, "key_env": a.key_env, "docs_url": a.docs_url,
                        "key_set": bool(self._env(a.key_env)), "needs_project": a.needs_project,
                        "warning": WARNING.format(title=a.title), "verified_live": False, **s})
        return out

    def enabled(self) -> list[Addon]:
        return [a for a in ADDONS.values() if self.settings(a.id)["enabled"] and self._env(a.key_env)]

    # -- calls -------------------------------------------------------------------

    def _send(self, method: str, url: str, headers: dict, body: Any = None) -> tuple[int, Any, str]:
        status, _rh, raw = self.http(method, url, None, headers, body, 30.0)
        text = (raw or b"").decode("utf-8", errors="replace")
        try:
            parsed = json.loads(text) if text.strip()[:1] in ("{", "[") else None
        except ValueError:
            parsed = None
        return status, parsed, text[:_MAX_BODY]

    def _key(self, a: Addon) -> str:
        key = self._env(a.key_env)
        if not key:
            raise AddonError(f"{a.title} needs its key ({a.key_env}) — save it with request_secret "
                             "or in Settings → Connectors")
        return key

    def apps(self, aid: str) -> list[dict]:
        """The user's apps connected through the add-on, each with the core connector
        that takes precedence when one is connected directly."""
        a = ADDONS[aid]
        s, key = self.settings(aid), self._key(a)
        if a.id == "nango":
            status, data, text = self._send("GET", f"{a.api_base}/connection", a.headers(key))
            rows = [{"app": c.get("provider") or c.get("provider_config_key"),
                     "account": c.get("connection_id"), "config": c.get("provider_config_key")}
                    for c in (data or {}).get("connections") or []]
        elif a.id == "composio":
            status, data, text = self._send("GET", f"{a.api_base}/api/v1/connectedAccounts",
                                            a.headers(key))
            rows = [{"app": c.get("appName") or c.get("appUniqueId"), "account": c.get("id"),
                     "status": c.get("status")} for c in (data or {}).get("items") or []]
        else:
            if not s["project_id"]:
                raise AddonError("Pipedream Connect needs its project id (Settings → Connectors)")
            q = urlencode({"external_user_id": s["external_user_id"]})
            status, data, text = self._send(
                "GET", f"{a.api_base}/v1/connect/{quote(s['project_id'], safe='')}/accounts?{q}",
                a.headers(key))
            rows = [{"app": (c.get("app") or {}).get("name_slug") or c.get("name"), "account": c.get("id")}
                    for c in (data or {}).get("data") or []]
        if status >= 400:
            raise AddonError(f"{a.title} answered HTTP {status}: {text[:200]}")
        core = self._core_connected()
        for r in rows:
            r["core"] = self.core_for(str(r.get("app") or ""), core)
        return rows

    @staticmethod
    def core_for(app: str, core: dict) -> str:
        """The directly connected core connector covering ``app`` ("" when none)."""
        n = _norm(app)
        for cid, title in core.items():
            for name in {cid, title, *(_ALIASES.get(cid, ()))}:
                k = _norm(name)
                if k and (n == k or n.startswith(k)):
                    return cid
        return ""

    def call(self, aid: str, method: str, app: str, account: str, path: str,
             query: Optional[dict] = None, body: Any = None) -> dict:
        a = ADDONS[aid]
        method = (method or "GET").upper()
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            raise AddonError("method must be GET, POST, PUT, PATCH or DELETE")
        winner = self.core_for(app, self._core_connected())
        if winner:
            raise AddonError(f"{app} is connected directly — use the {winner}_* tools (the core "
                             "connector wins over the add-on)")
        if not account:
            raise AddonError("give the account id from the add-on's apps list")
        raw_path = str(path or "")
        if (not raw_path.startswith("/") or "://" in raw_path or ".." in raw_path or "\\" in raw_path
                or any(ord(c) < 33 for c in raw_path)):
            raise AddonError("path must be the app's API path, starting with /")
        s, key = self.settings(aid), self._key(a)
        qs = ("?" + urlencode({k: v for k, v in (query or {}).items() if v not in (None, "")})
              if query else "")
        send_body = body if method != "GET" else None
        if a.id == "nango":
            headers = {**a.headers(key), "Connection-Id": account, "Provider-Config-Key": app}
            url = f"{a.api_base}/proxy{raw_path}{qs}"
        elif a.id == "composio":
            headers = a.headers(key)
            url = f"{a.api_base}/api/v2/actions/proxy"
            send_body = {"connectedAccountId": account, "endpoint": raw_path + qs,
                         "method": method, "body": body if method != "GET" else None}
            method = "POST"
        else:
            if not s["project_id"]:
                raise AddonError("Pipedream Connect needs its project id")
            target = str((query or {}).pop("_url", "")) if isinstance(query, dict) else ""
            if not target.startswith("https://"):
                raise AddonError("Pipedream needs the app's full https URL in query._url")
            enc = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
            q = urlencode({"external_user_id": s["external_user_id"], "account_id": account})
            url = f"{a.api_base}/v1/connect/{quote(s['project_id'], safe='')}/proxy/{enc}?{q}"
            headers = a.headers(key)
        if urlparse(url).hostname != urlparse(a.api_base).hostname:
            raise AddonError("refused: the call would leave the add-on's API")
        status, data, text = self._send(method, url, headers, send_body)
        return {"ok": status < 400, "status": status, "json": data, "text": text}


# Same aliases the setup planner uses, so "gmail" on an add-on yields to Google.
_ALIASES = {"google": ("gmail", "googlecalendar", "googledrive", "googlesheets", "googledocs",
                       "google-mail", "google-calendar"),
            "microsoft": ("outlook", "onedrive", "microsoftteams", "office365")}


class AddonTools:
    """Registers ``addon_<id>_apps`` / ``_get`` (read) and ``_call`` (write,
    destructive) for each enabled add-on; ``refresh()`` follows the settings."""

    def __init__(self, hub: AddonHub, registry: ToolRegistry):
        self.hub, self.registry = hub, registry
        self._names: set[str] = set()

    def refresh(self) -> list[str]:
        for n in list(self._names):
            self.registry.unregister(n)
        self._names.clear()
        for a in self.hub.enabled():
            s = self.hub.settings(a.id)
            if s["read"]:
                self._register(a, "apps", False)
                self._register(a, "get", False)
            if s["write"]:
                self._register(a, "call", True)
        return sorted(self._names)

    def _register(self, a: Addon, kind: str, destructive: bool) -> None:
        hub, name = self.hub, f"addon_{a.id}_{kind}"
        warn = f" (via {a.title}: a third-party service holds these sign-ins)"

        def handler(args: dict, _a=a, _kind=kind) -> ToolResult:
            try:
                if _kind == "apps":
                    rows = hub.apps(_a.id)
                    return ToolResult(True, json.dumps(rows, ensure_ascii=False) if rows else
                                      f"No apps are connected in {_a.title} yet.", data=rows)
                res = hub.call(_a.id, "GET" if _kind == "get" else str(args.get("method") or "POST"),
                               str(args.get("app") or ""), str(args.get("account") or ""),
                               str(args.get("path") or ""), dict(args.get("query") or {}),
                               args.get("body"))
            except AddonError as exc:
                return ToolResult(False, "", error=f"{_a.title}: {exc}")
            body = json.dumps(res["json"], ensure_ascii=False)[:_MAX_BODY] if res["json"] is not None else res["text"]
            if not res["ok"]:
                return ToolResult(False, "", error=f"{_a.title} answered HTTP {res['status']}: {body[:300]}")
            return ToolResult(True, body, data={"status": res["status"]})

        target = {"app": {"type": "string", "description": "the app id from the apps list"},
                  "account": {"type": "string", "description": "the account/connection id from the apps list"},
                  "path": {"type": "string", "description": "the app's API path, starting with /"},
                  "query": {"type": "object"}}
        if kind == "apps":
            desc, params, req = f"List the apps connected in {a.title}.{warn}", {}, []
        elif kind == "get":
            desc, params, req = (f"Read from an app connected in {a.title} (GET).{warn}", target,
                                 ["app", "account", "path"])
        else:
            desc = f"Change something in an app connected in {a.title} (POST/PUT/PATCH/DELETE).{warn}"
            params = {**target, "method": {"type": "string", "enum": ["POST", "PUT", "PATCH", "DELETE"]},
                      "body": {"type": "object"}}
            req = ["app", "account", "path", "method"]
        with self.registry.categorize(CATEGORY):
            self.registry.register(name, desc, {"type": "object", "properties": params, "required": req},
                                   handler, destructive=destructive)
        self._names.add(name)

    def names(self) -> list[str]:
        return sorted(self._names)
