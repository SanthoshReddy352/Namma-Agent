"""Phase 25.5: the Android connector catalogue is generated from presets.py and must match it."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _gen():
    spec = importlib.util.spec_from_file_location("gen_android_connectors", ROOT / "scripts" / "gen_android_connectors.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_android_asset_matches_the_presets():
    gen = _gen()
    asset = gen.ASSET.read_text(encoding="utf-8")
    assert asset == gen.render(), "stale: run python scripts/gen_android_connectors.py"


def test_android_mcp_catalogue_matches_and_is_remote_only():
    gen = _gen()
    assert gen.MCP_ASSET.read_text(encoding="utf-8") == gen.render_mcp(), "stale: run python scripts/gen_android_connectors.py"
    items = json.loads(gen.render_mcp())
    ids = {p["id"] for p in items}
    assert {"deepwiki", "linear", "notion-remote"} <= ids
    for p in items:
        assert p["spec"]["url"].startswith("https://") and "command" not in p["spec"], p["id"]
        assert "${" not in json.dumps(p["spec"]), p["id"]


def test_the_phone_gets_every_preset_but_google():
    from namma_agent.core.connectors.presets import PRESETS
    ids = [d["id"] for d in json.loads(_gen().render())]
    assert sorted(ids) == sorted(i for i in PRESETS if i != "google")
    assert "microsoft" in ids and len(ids) == 8
    for d in json.loads(_gen().render()):
        assert not any(k for k in d if "secret" in k and k != "client_secret_env"), d["id"]
        assert set(d["read_ops"]) | set(d["write_ops"]) == {o["name"] for o in d["operations"]}
