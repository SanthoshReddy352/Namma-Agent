"""Phase 18.7: aggregator add-ons (Composio, Pipedream Connect, Nango). Off by
default; their own connector group; writes gated; the core connector wins; mocked."""
from __future__ import annotations

import json

import pytest

from namma_agent.core.connectors.addons import ADDONS, AddonError, AddonHub, AddonTools
from namma_agent.core.tools import ToolRegistry
from namma_agent.tests.test_connectors import env  # noqa: F401, F811 — shared fixture


class FakeHTTP:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, params, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "body": body})
        if url.endswith("/connection"):
            return 200, {}, json.dumps({"connections": [
                {"provider": "notion", "connection_id": "c-1", "provider_config_key": "notion"},
                {"provider": "hubspot", "connection_id": "c-2", "provider_config_key": "hubspot"}]}).encode()
        if "connectedAccounts" in url:
            return 200, {}, json.dumps({"items": [{"appName": "gmail", "id": "ca-1"},
                                                  {"appName": "linear", "id": "ca-2"}]}).encode()
        if "/accounts?" in url:
            return 200, {}, json.dumps({"data": [{"app": {"name_slug": "airtable"}, "id": "apn_1"}]}).encode()
        return 200, {}, b'{"results": [1, 2]}'


def make(cfg=None, keys=None, core=None):
    state = {"cfg": cfg or {}}
    keys = {"NANGO_SECRET_KEY": "nk", "COMPOSIO_API_KEY": "ck", "PIPEDREAM_ACCESS_TOKEN": "pk",
            **(keys or {})}
    http = FakeHTTP()
    hub = AddonHub(config=lambda: state["cfg"], env=lambda n: keys.get(n, ""), http=http,
                   core_connected=lambda: dict(core or {}))
    return hub, http, state


def on(aid, **kw):
    return {"connectors": {"addons": {aid: {"enabled": True, **kw}}}}


def test_off_by_default_and_no_tools():
    hub, _http, _ = make()
    reg = ToolRegistry()
    assert AddonTools(hub, reg).refresh() == []
    assert all(not a["enabled"] and not a["verified_live"] for a in hub.overview())
    assert all("not in this app's vault" in a["warning"] for a in hub.overview())


def test_enabled_without_a_key_registers_nothing():
    hub, _http, _ = make(on("nango"), keys={"NANGO_SECRET_KEY": ""})
    assert AddonTools(hub, ToolRegistry()).refresh() == []


def test_enabling_registers_read_tools_in_their_own_group_and_write_is_gated():
    hub, _http, state = make(on("nango"))
    reg = ToolRegistry()
    tools = AddonTools(hub, reg)
    assert tools.refresh() == ["addon_nango_apps", "addon_nango_get"]
    assert not reg.get("addon_nango_get").destructive
    state["cfg"] = on("nango", write=True)
    assert "addon_nango_call" in tools.refresh()
    assert reg.get("addon_nango_call").destructive
    state["cfg"] = {}
    assert tools.refresh() == [] and reg.get("addon_nango_apps") is None


def test_nango_lists_apps_and_proxies_with_its_headers():
    hub, http, _ = make(on("nango"))
    apps = hub.apps("nango")
    assert [a["app"] for a in apps] == ["notion", "hubspot"]
    res = hub.call("nango", "GET", "hubspot", "c-2", "/crm/v3/objects/contacts", {"limit": 5})
    assert res["ok"] and res["json"] == {"results": [1, 2]}
    last = http.calls[-1]
    assert last["url"] == "https://api.nango.dev/proxy/crm/v3/objects/contacts?limit=5"
    assert last["headers"]["Connection-Id"] == "c-2" and last["headers"]["Authorization"] == "Bearer nk"


def test_core_connector_wins_over_the_addon():
    hub, http, _ = make(on("nango"), core={"notion": "Notion"})
    apps = {a["app"]: a["core"] for a in hub.apps("nango")}
    assert apps == {"notion": "notion", "hubspot": ""}
    n = len(http.calls)
    with pytest.raises(AddonError, match="notion_\\* tools"):
        hub.call("nango", "GET", "notion", "c-1", "/v1/search")
    assert len(http.calls) == n                         # nothing was sent


def test_gmail_on_composio_yields_to_the_google_connector():
    hub, _http, _ = make(on("composio"), core={"google": "Google"})
    apps = {a["app"]: a["core"] for a in hub.apps("composio")}
    assert apps["gmail"] == "google" and apps["linear"] == ""


def test_composio_proxy_shape():
    hub, http, _ = make(on("composio", write=True))
    hub.call("composio", "POST", "linear", "ca-2", "/graphql", None, {"query": "{viewer{id}}"})
    last = http.calls[-1]
    assert last["url"] == "https://backend.composio.dev/api/v2/actions/proxy"
    assert last["headers"]["x-api-key"] == "ck"
    assert last["body"] == {"connectedAccountId": "ca-2", "endpoint": "/graphql", "method": "POST",
                            "body": {"query": "{viewer{id}}"}}


def test_pipedream_needs_a_project_and_proxies_through_its_own_host():
    hub, http, state = make(on("pipedream"))
    with pytest.raises(AddonError, match="project id"):
        hub.apps("pipedream")
    state["cfg"] = on("pipedream", project_id="proj_1")
    assert hub.apps("pipedream")[0]["app"] == "airtable"
    hub.call("pipedream", "GET", "airtable", "apn_1", "/v0/meta/bases",
             {"_url": "https://api.airtable.com/v0/meta/bases"})
    last = http.calls[-1]
    assert last["url"].startswith("https://api.pipedream.com/v1/connect/proj_1/proxy/")
    assert "account_id=apn_1" in last["url"]


@pytest.mark.parametrize("path", ["v1/x", "https://evil.example/x", "/a/../b", "/a\\b", "/a b"])
def test_bad_paths_are_refused(path):
    hub, _http, _ = make(on("nango"))
    with pytest.raises(AddonError):
        hub.call("nango", "GET", "hubspot", "c-2", path)


def test_tools_report_errors_without_crashing():
    hub, _http, _ = make(on("nango"), core={"notion": "Notion"})
    reg = ToolRegistry()
    AddonTools(hub, reg).refresh()
    res = reg.execute("addon_nango_get", {"app": "notion", "account": "c-1", "path": "/v1/search"})
    assert not res.ok and "Nango" in res.error and "notion_" in res.error
    res = reg.execute("addon_nango_apps", {})
    assert res.ok and "hubspot" in res.content


def test_catalog_lists_three_addons():
    assert set(ADDONS) == {"composio", "pipedream", "nango"}
    assert all(a.api_base.startswith("https://") for a in ADDONS.values())


def test_setup_tool_switches_an_addon_on_and_warns(env, monkeypatch):  # noqa: F811
    """Setup mode turns an add-on on only when asked, and says who holds the sign-ins."""
    from namma_agent.tests.test_connectors import _setup_service
    svc, reg = _setup_service(env)
    hub, _http, _ = make()
    hub._config = lambda: svc.config          # follows the service's config
    svc.addons, svc.addon_tools = hub, AddonTools(hub, svc.registry)
    assert "connector_addon" in __import__("namma_agent.core.setup_tools", fromlist=["x"]).SETUP_TOOLS
    tool = reg.get("connector_addon")
    assert tool.destructive
    r = tool.handler({"addon": "nango", "action": "enable"})
    assert r.ok and "Nango: on" in r.content and "not in this app's vault" in r.content
    assert svc.registry.get("addon_nango_get") is not None
    r = tool.handler({"addon": "nango", "action": "disable"})
    assert r.ok and svc.registry.get("addon_nango_get") is None
    assert not tool.handler({"addon": "zapier", "action": "enable"}).ok
