"""Write the Android app's connector catalogue (Phase 25.5) and its remote MCP catalogue
(Phase 25.6) from the server's presets.

One source: ``namma_agent/core/connectors/presets.py``. Google is left out — on the
phone it signs in through Google's own Authorization API (D-9), not this broker.
``namma_agent/tests/test_android_connectors.py`` fails when the asset is stale, so
run this after changing a preset:

    python scripts/gen_android_connectors.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ASSETS = Path(__file__).resolve().parents[1] / "mobile" / "android" / "app" / "src" / "main" / "assets"
ASSET = ASSETS / "connectors.json"
MCP_ASSET = ASSETS / "mcp_catalog.json"


def catalogue() -> list[dict]:
    from namma_agent.core.connectors.presets import PRESETS
    out = []
    for spec in PRESETS.values():
        if spec.id == "google":
            continue
        d = spec.to_dict(public=True)
        d.pop("custom", None)
        out.append(d)
    return out


def render() -> str:
    return json.dumps(catalogue(), indent=1, ensure_ascii=False, sort_keys=True) + "\n"


def mcp_catalogue() -> list[dict]:
    """The remote (https) MCP presets a phone can run: no command, and no key it must have."""
    from namma_agent.mcp.catalog import catalog
    out = []
    for p in catalog():
        spec = p.get("spec") or {}
        url = str(spec.get("url") or "")
        if not url.startswith("https://") or spec.get("command"):
            continue
        if any(s.get("required", True) for s in p.get("secrets") or []):
            continue
        headers = {k: v for k, v in (spec.get("headers") or {}).items() if "${" not in str(v)}
        out.append({"id": p["id"], "title": p["title"], "category": p.get("category", ""),
                    "description": p.get("description", ""), "runtime": "http", "auth": p.get("auth", ""),
                    "params": [], "secrets": [],
                    "spec": {"url": url, **({"auth": spec["auth"]} if spec.get("auth") else {}),
                             **({"headers": headers} if headers else {})}})
    return out


def render_mcp() -> str:
    return json.dumps(mcp_catalogue(), indent=1, ensure_ascii=False, sort_keys=True) + "\n"


if __name__ == "__main__":
    ASSET.parent.mkdir(parents=True, exist_ok=True)
    ASSET.write_text(render(), encoding="utf-8")
    MCP_ASSET.write_text(render_mcp(), encoding="utf-8")
    print(f"wrote {ASSET} ({len(catalogue())} connectors) and {MCP_ASSET} ({len(mcp_catalogue())} MCP servers)")
