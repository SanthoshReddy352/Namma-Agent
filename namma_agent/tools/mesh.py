"""Phase 24.2: ``plan_devices`` — which device should run each step (Lab: mesh).

Pure routing: it reads the device adverts (this instance + the linked phone) and
answers with a device and a reason per step. It runs nothing itself; the model
then uses that device's tools (``phone_*`` for the phone).
"""
from __future__ import annotations

import json

from namma_agent.core import lab
from namma_agent.core.mesh import NEEDS, get_mesh, plan
from namma_agent.core.tools import ToolRegistry, ToolResult


def register(registry: ToolRegistry) -> None:
    def _local_caps() -> set:
        names = set(getattr(registry, "_tools", {}) or {})
        return {"mail"} if any(n.startswith(("gmail_", "email_", "mail_", "outlook_"))
                               for n in names) else set()
    get_mesh().local_caps = _local_caps

    def plan_devices(args: dict) -> ToolResult:
        steps = args.get("steps") or []
        if not isinstance(steps, list) or not steps:
            return ToolResult(ok=False, content="", error="Give steps: [{step, needs}].")
        out = plan([s for s in steps if isinstance(s, dict)][:20], get_mesh().devices())
        return ToolResult(ok=True, content=json.dumps({"plan": out}, ensure_ascii=False),
                          data={"plan": out})

    registry.register(
        "plan_devices",
        "Decide which device runs each step of a task: this instance (desktop or always-on "
        "server) or the linked phone. Use it before multi-step work that involves the phone "
        "(UPI payment, a bank's SMS code, camera, location, a fingerprint) or must keep "
        "running. Returns a device and a reason per step; then call that device's tools "
        "(`phone_*` for the phone). Needs: " + ", ".join(NEEDS) + ".",
        {
            "type": "object",
            "properties": {
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "step": {"type": "string", "description": "What this step does."},
                            "needs": {"type": "array", "items": {"type": "string", "enum": list(NEEDS)}},
                        },
                        "required": ["step", "needs"],
                    },
                },
            },
            "required": ["steps"],
        },
        lab.guard("mesh", plan_devices),
        category="devices",
        requires=lab.requires("mesh"),
    )
