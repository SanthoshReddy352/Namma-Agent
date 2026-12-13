"""vault_list — the handles of saved logins, cards, one-time codes and cookies
(Phase 17.5). The model sees handles only; browser_fill resolves them on the
right site after the action gate approves."""
from __future__ import annotations

import json

from namma_agent.core.tools import ToolRegistry, ToolResult


def _vault_list(args: dict) -> ToolResult:
    from namma_agent.core.vault import get_vault
    site = (args.get("site") or "").strip().lower()
    items = get_vault().handles()
    if site:
        items = [i for i in items if any(site in d or d in site for d in i.get("domains", []))]
    if not items:
        return ToolResult(ok=True, content=(
            "No saved entries" + (f" for {site}" if site else "") + ". The user can add a "
            "login, card or one-time code in Settings → Vault; never ask them to paste a "
            "password into the chat."), data={"items": []})
    return ToolResult(ok=True, content=json.dumps(items, ensure_ascii=False), data={"items": items})


def register(registry: ToolRegistry) -> None:
    registry.register(
        "vault_list",
        "List saved vault entries (logins, cards, one-time codes, cookies) as handles "
        "like vault://amazon.in/login with their fields — never the secrets. Pass a "
        "handle with a field to browser_fill.",
        {"type": "object", "properties": {
            "site": {"type": "string", "description": "only entries for this site"}}},
        _vault_list)
