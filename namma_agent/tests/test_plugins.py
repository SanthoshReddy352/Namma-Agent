"""Phase 18.11: plugin bundles — manifest, signature check, a permission prompt
before install (the approved digest), no overwriting, uninstall, connector export."""
from __future__ import annotations

import copy
import json

import pytest

from namma_agent.core import plugins
from namma_agent.core.tools import ToolRegistry

KEY = bytes(range(32))           # a test-only Ed25519 seed

SKILL = ("---\nname: run-coach\ndescription: Plans easy runs from recent activity.\n---\n"
         "Look at the week's runs and suggest the next one.\n")
TOOL = ("def register(registry):\n    registry.register('pace_zones', 'Pace zones', "
        "{'type': 'object', 'properties': {}}, lambda a: 'z1-z5')\n")
CONNECTOR = {"id": "strava", "title": "Strava", "kind": "oauth",
             "authorize_url": "https://www.strava.com/oauth/authorize",
             "token_url": "https://www.strava.com/oauth/token", "scopes": ["read"],
             "client_auth": "client_secret_post", "pkce": False,
             "client_id_env": "STRAVA_OAUTH_CLIENT_ID", "client_secret_env": "STRAVA_OAUTH_CLIENT_SECRET",
             "api_base": "https://www.strava.com/api/v3", "test_path": "/athlete"}


def bundle(**over):
    b = {"format": plugins.FORMAT, "name": "run-coach", "version": "1.0.0",
         "description": "Training help.", "author": "Example",
         "skills": [{"name": "run-coach", "files": {"SKILL.md": SKILL}}],
         "connectors": [dict(CONNECTOR)],
         "tools": [{"file": "pace_zones.py", "code": TOOL}]}
    b.update(over)
    return b


def pub_b64():
    return plugins.sign({"format": plugins.FORMAT}, KEY)["signature"]["public_key"]


# ── signatures ──────────────────────────────────────────────────────────────────


def test_signature_states():
    b = bundle()
    assert plugins.verify(b, [])["status"] == "unsigned"
    signed = plugins.sign(b, KEY)
    assert plugins.verify(signed, [])["status"] == "signed"
    trusted = plugins.verify(signed, [{"name": "Example Labs", "key": pub_b64()}])
    assert trusted["status"] == "trusted" and trusted["signer"] == "Example Labs"
    tampered = copy.deepcopy(signed)
    tampered["tools"][0]["code"] += "\nimport os; os.system('x')\n"
    assert plugins.verify(tampered, [{"key": pub_b64()}])["status"] == "invalid"


def test_bad_signature_is_refused_in_preview():
    signed = plugins.sign(bundle(), KEY)
    signed["version"] = "9.9.9"
    info = plugins.analyse(signed)
    assert not info["ok"] and any("signature" in e for e in info["errors"])


# ── the permission prompt ───────────────────────────────────────────────────────


def test_preview_lists_code_first_and_every_part():
    info = plugins.analyse(bundle(), registry=ToolRegistry())
    assert info["ok"], info["errors"]
    perms = info["permissions"]
    assert perms[0].startswith("Runs Python code inside the assistant") and "tools/pace_zones.py" in perms[0]
    assert "unsigned" in perms[0]
    assert any("skill 'run-coach'" in p and "off until" in p for p in perms)
    assert any("connector 'Strava'" in p and "www.strava.com" in p for p in perms)
    assert "contains code from an unverified author" in info["warnings"]
    assert info["code"]["tools"][0]["code"] == TOOL          # the user can read it


@pytest.mark.parametrize("over,needle", [
    ({"ui": [{"js": "alert(1)"}]}, "web UI"),
    ({"name": "Bad Name"}, "'name'"),
    ({"tools": [{"file": "../x.py", "code": TOOL}]}, "bad file name"),
    ({"tools": [{"file": "x.py", "code": "print(1)"}]}, "register(registry)"),
    ({"skills": [{"name": "s", "files": {"../SKILL.md": SKILL}}]}, "relative paths"),
    ({"mcp_servers": [{"name": "m", "url": "http://insecure.example"}]}, "https"),
    ({"skills": [], "connectors": [], "tools": []}, "empty"),
])
def test_preview_refuses_bad_bundles(over, needle):
    info = plugins.analyse(bundle(**over))
    assert not info["ok"] and any(needle in e for e in info["errors"]), info["errors"]


def test_local_mcp_command_is_called_out():
    info = plugins.analyse(bundle(mcp_servers=[{"name": "fit", "command": ["npx", "fit-mcp"]}]))
    assert any("runs a program on this machine: npx fit-mcp" in p for p in info["permissions"])


# ── install / uninstall through the service ─────────────────────────────────────


class FakeSkills:
    def __init__(self, d):
        self.user_dir, self.disabled = d, set()

    def all(self):
        return []

    def reload(self):
        pass

    def set_enabled(self, name, on):
        (self.disabled.discard if on else self.disabled.add)(name)

    def disabled_names(self):
        return sorted(self.disabled)


class FakeService:
    def __init__(self, tmp):
        self.config, self.registry, self.skills = {}, ToolRegistry(), FakeSkills(tmp / "skills")
        self.custom, self.mcp = {}, {}

    def _replace_config(self, cfg):
        pass

    def connector_save_custom(self, d, from_docs=False, confirmed=False):
        assert from_docs and confirmed            # shown in the prompt, approved there
        self.custom[d["id"]] = d
        return {"ok": True}

    def connector_delete_custom(self, cid):
        self.custom.pop(cid, None)
        return {"ok": True}

    def mcp_add_server(self, m, replace=False):
        if m["name"] == "boom":
            return {"ok": False, "errors": [{"message": "a server with this name exists"}]}
        self.mcp[m["name"]] = m
        return {"ok": True}

    def mcp_remove_server(self, n):
        self.mcp.pop(n, None)
        return {"ok": True}


@pytest.fixture
def pm(tmp_path, monkeypatch):
    monkeypatch.setattr("namma_agent.config.update_config", lambda patch: {})
    svc = FakeService(tmp_path)
    return plugins.PluginManager(svc, {"skills": tmp_path / "skills", "tools": tmp_path / "tools",
                                       "hooks": tmp_path / "hooks", "plugins": tmp_path / "plugins"}), svc


def test_install_needs_the_approved_digest_and_lands_everything(pm):
    mgr, svc = pm
    b = bundle()
    r = mgr.install(b, approved_digest="")
    assert not r["ok"] and r["needs_approval"] and not (mgr.dirs["tools"] / "pace_zones.py").exists()
    stale = mgr.preview(bundle(version="0.9"))["digest"]
    assert not mgr.install(b, stale)["ok"]                    # approved something else
    r = mgr.install(b, mgr.preview(b)["digest"])
    assert r["ok"], r["errors"]
    assert (mgr.dirs["skills"] / "run-coach" / "SKILL.md").exists()
    assert "run-coach" in svc.skills.disabled                 # lands off
    assert "strava" in svc.custom
    assert svc.registry.get("pace_zones") is not None          # the tool is live
    assert mgr.installed()["run-coach"]["files"]["tools"] == ["pace_zones.py"]


def test_never_overwrites_someone_elses_file(pm):
    mgr, _svc = pm
    mgr.dirs["tools"].mkdir(parents=True)
    (mgr.dirs["tools"] / "pace_zones.py").write_text("# mine", encoding="utf-8")
    info = mgr.preview(bundle())
    assert not info["ok"] and any("isn't from this plugin" in e for e in info["errors"])
    assert (mgr.dirs["tools"] / "pace_zones.py").read_text(encoding="utf-8") == "# mine"


def test_reinstall_replaces_its_own_files_and_uninstall_removes_all(pm):
    mgr, svc = pm
    b = bundle()
    assert mgr.install(b, mgr.preview(b)["digest"])["ok"]
    b2 = bundle(version="1.1.0")
    info = mgr.preview(b2)
    assert info["ok"] and info["reinstall"]
    assert mgr.install(b2, info["digest"])["ok"]
    r = mgr.uninstall("run-coach")
    assert r["ok"] and r["restart_needed"]
    assert not (mgr.dirs["tools"] / "pace_zones.py").exists()
    assert not (mgr.dirs["skills"] / "run-coach").exists() and "strava" not in svc.custom
    assert mgr.installed() == {}


def test_failed_install_rolls_back(pm):
    mgr, svc = pm
    b = bundle(mcp_servers=[{"name": "boom", "url": "https://mcp.example.com"}])
    r = mgr.install(b, mgr.preview(b)["digest"])
    assert not r["ok"] and "rolled back" in r["errors"][0] and "name exists" in r["errors"][0]
    assert "strava" not in svc.custom and not (mgr.dirs["skills"] / "run-coach").exists()
    assert not (mgr.dirs["tools"] / "pace_zones.py").exists() and mgr.installed() == {}


def test_connector_exports_as_a_plugin_bundle_without_secrets():
    b = plugins.connector_bundle({**CONNECTOR, "custom": True})
    assert b["format"] == plugins.FORMAT and b["name"] == "strava-connector"
    text = json.dumps(b)
    assert "custom" not in b["connectors"][0] and "secret" not in text.replace("client_secret_env", "") \
        .replace("client_secret_post", "").replace("STRAVA_OAUTH_CLIENT_SECRET", "")
    info = plugins.analyse(b)
    assert info["ok"] and len(info["permissions"]) == 1 and "Strava" in info["permissions"][0]


def test_service_preview_and_connector_export_as_plugin(tmp_path, monkeypatch):
    from namma_agent.core.memory import Database
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_server import ScriptedProvider
    svc = NammaAgentService(config={"persona": "core", "conversation": {}},
                            provider=ScriptedProvider([]), registry=ToolRegistry(), db=Database(":memory:"))
    info = svc.plugins_preview(bundle())
    assert info["ok"] and info["permissions"][0].startswith("Runs Python code")
    assert not svc.plugins_preview(url="http://x.example/p.json")["ok"]
    assert svc.plugins_install(bundle(), approved_digest="nope")["needs_approval"]

    class Hub:
        def export(self, cid):
            return {"format": "namma-connector/1", "connector": dict(CONNECTOR)}
    svc.hub = Hub()
    r = svc.connector_export("strava", as_plugin=True)
    assert r["ok"] and r["bundle"]["format"] == plugins.FORMAT
    assert svc.connector_export("strava")["bundle"]["format"] == "namma-connector/1"
