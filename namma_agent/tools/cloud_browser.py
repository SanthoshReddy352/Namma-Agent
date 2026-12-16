"""Phase 24.4 (Lab: cloud_browser): ``browser_hand_over`` — ask the user to take the
agent's browser for one step (a sign-in, a captcha, a code the agent must not see),
then carry on once they hand it back."""
from __future__ import annotations

from namma_agent.core import lab
from namma_agent.core.cloud_browser import get_live
from namma_agent.core.tools import ToolRegistry, ToolResult


def _hand_over(args: dict) -> ToolResult:
    reason = str(args.get("reason") or "").strip()
    if not reason:
        return ToolResult(ok=False, content="", error="Say what the user should do, e.g. 'Sign in to your bank'.")
    try:
        minutes = float(args.get("minutes") or 5)
    except (TypeError, ValueError):
        minutes = 5.0
    out = get_live().hand_over(reason, timeout=minutes * 60)
    if out.get("ok"):
        return ToolResult(ok=True, content="The user handed the browser back"
                          + (f" (now at {out['url']})" if out.get("url") else "")
                          + ". Read the page again before the next step.")
    return ToolResult(ok=False, content="", error=out.get("error") or "No answer.")


def register(registry: ToolRegistry) -> None:
    registry.register(
        "browser_hand_over",
        "Hand the agent's browser to the user for a step you can't or mustn't do yourself: signing "
        "in, a captcha, a 2-step code, choosing something only they can choose. Their desktop and "
        "phone show the live page with a Take over button; this waits until they hand it back (or "
        "the minutes run out). Never solve captchas or type passwords yourself.",
        {"type": "object", "properties": {
            "reason": {"type": "string", "description": "What the user should do, in a few words."},
            "minutes": {"type": "number", "description": "How long to wait (default 5, at most 10)."}},
         "required": ["reason"]},
        lab.guard("cloud_browser", _hand_over), category="browser", requires=lab.requires("cloud_browser"))
