"""Tool registry for Namma Agent.

A tool is ``{name, description, parameters(JSON Schema), handler}``. The registry
emits provider-neutral tool definitions (the agent passes them straight to any
provider) and executes handlers, normalizing the result into a string the model
can read.

This replaces the legacy stack — no YAML catalog, no embedding router, no intent
recognizer. The model picks the tool from the schema; the registry just runs it.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Optional

from namma_agent.core.logger import logger

#: A handler takes the parsed argument dict and returns anything stringifiable.
Handler = Callable[[dict], Any]


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict  # JSON Schema (object)
    handler: Handler
    destructive: bool = False  # gated behind approval when True
    category: str = "general"  # toolset grouping (the Toolsets tab)
    enabled: bool = True  # set from the persisted disabled-set (Toolsets tab)
    # Optional availability check: returns "" when the tool can work, else the
    # reason it can't (lab mode off, Home Assistant not configured, …). An
    # unavailable tool stays registered (and listed in the Toolsets tab) but is
    # never shown to the model, so it costs no prompt tokens. Re-checked per
    # turn, so enabling the feature in config makes it appear live.
    requires: Optional[Callable[[], str]] = None
    # Phase 17: optional "where is this happening" for the action gate — the
    # browser tools return the open page's URL so domain rules and hard blocks
    # see the site a click or fill lands on.
    gate_context: Optional[Callable[[], str]] = None
    # Phase 23: a tool that moves money returns the capability Request for a call
    # (tool, merchant, amount, currency). The executor then runs it only when a
    # capability token covers that request and the spending caps allow it.
    money: Optional[Callable[[dict], Any]] = None
    # Phase 23.5: a reason to ask even where the gate would allow (an amount above
    # "always ask above"); "" = no extra ask.
    ask_if: Optional[Callable[[dict], str]] = None
    # Phase 23.1: this tool's approvals must be fingerprint-signed on the phone when
    # one is paired ("risky"); it is never covered by "allow for this chat".
    risky: bool = False
    # Phase 23.6: what the approval card shows before a browser submit ("this is the
    # form I'm about to submit"); returns a dict or None.
    preview: Optional[Callable[[dict], Any]] = None
    # "Allow for this chat" normally covers the whole tool. A tool with a scope
    # covers one part of it per answer (desktop actions: one app); "" means this
    # call can't be covered (a send, a delete) and always asks.
    session_scope: Optional[Callable[[dict], str]] = None
    # Owner's choice 2026-12-17: browser and desktop actions run on their own and ask
    # only for a payment / a risky step. With this set, a destructive tool asks only
    # when it returns True for the call. The static flag still keeps the tool from
    # untrusted senders and sub-agents, and still counts for the taint check.
    destructive_if: Optional[Callable[[dict], bool]] = None

    def asks_for(self, args: dict) -> bool:
        """Whether this call is the kind that needs the owner's yes."""
        if not self.destructive:
            return False
        if self.destructive_if is None:
            return True
        try:
            return bool(self.destructive_if(args if isinstance(args, dict) else {}))
        except Exception:  # noqa: BLE001 — a broken check asks rather than runs
            return True

    def unavailable_reason(self) -> str:
        if self.requires is None:
            return ""
        try:
            return str(self.requires() or "")
        except Exception as exc:  # noqa: BLE001 — a broken check hides the tool
            return f"availability check failed: {exc}"

    def one_line(self, width: int = 200) -> str:
        desc = " ".join((self.description or "").split())
        return desc if len(desc) <= width else desc[: width - 1] + "…"

    def definition(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters or {"type": "object", "properties": {}},
        }


@dataclass
class ToolResult:
    ok: bool
    content: str  # what the model sees
    data: Any = None
    error: str = ""
    #: Phase 17.4: where the content came from. "" = decided by the tool's category
    #: (the agent fills it in); a handler may set "untrusted" itself when it returns
    #: outside content (a fetched page, a file it downloaded), or "trusted".
    provenance: str = ""

    def as_message_content(self) -> str:
        if self.ok:
            return self.content
        return f"ERROR: {self.error}"


def _coerce_content(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, ToolResult):
        return value.as_message_content()
    try:
        return json.dumps(value, default=str)
    except (TypeError, ValueError):
        return str(value)


class ToolRegistry:
    """Holds tools and runs them. Optionally gated by an approval callback."""

    def __init__(
        self,
        approval: Optional[Callable[[Tool, dict], bool]] = None,
        disabled: Optional[list[str]] = None,
    ):
        self._tools: dict[str, Tool] = {}
        # approval(tool, args) -> True to proceed. Default: allow.
        self._approval = approval
        # Tools the user turned off in the Toolsets tab — excluded from the
        # definitions the agent sees and refused by execute(), but still listed
        # in the UI so they can be re-enabled. Persisted by the caller
        # (user_config.yaml: tools.disabled).
        self._disabled: set[str] = {str(n).strip() for n in (disabled or []) if str(n).strip()}
        # Toolset assigned to tools registered while no explicit category is given;
        # load_tools() flips this per module so each tool inherits its module name.
        self._default_category = "general"

    # -- registration ------------------------------------------------------

    @contextmanager
    def categorize(self, category: str) -> Iterator["ToolRegistry"]:
        """Tag every tool registered inside the block with ``category`` (unless it
        passes its own). Lets service/load_tools group tools into toolsets without
        editing each ``register`` call."""
        previous = self._default_category
        self._default_category = category or previous
        try:
            yield self
        finally:
            self._default_category = previous

    def register(
        self,
        name: str,
        description: str,
        parameters: dict,
        handler: Handler,
        destructive: bool = False,
        category: str = "",
        requires: Optional[Callable[[], str]] = None,
    ) -> Tool:
        if not name:
            raise ValueError("tool name is required")
        tool = Tool(name=name, description=description, parameters=parameters,
                    handler=handler, destructive=destructive,
                    category=category or self._default_category,
                    enabled=name not in self._disabled, requires=requires)
        self._tools[name] = tool
        logger.debug("[tools] registered %s", name)
        return tool

    def add(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def unregister(self, name: str) -> bool:
        """Drop a tool from the registry. Used when MCP servers are reloaded so a
        removed server's tools don't linger. Returns True if a tool was removed."""
        return self._tools.pop(name, None) is not None

    def register_function(self, fn: Callable) -> Tool:
        """Register a function decorated with :func:`tool`."""
        spec = getattr(fn, "_tool_spec", None)
        if not spec:
            raise ValueError(f"{fn!r} is not a @tool function")
        return self.register(handler=fn, **spec)

    # -- introspection -----------------------------------------------------

    def names(self) -> list[str]:
        return sorted(self._tools)

    def all(self) -> list[Tool]:
        """Every registered tool (enabled or not), sorted by name — for the UI."""
        return sorted(self._tools.values(), key=lambda t: t.name)

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def __len__(self) -> int:
        return len(self._tools)

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def definitions(self, only: Optional[set[str]] = None) -> list[dict]:
        """Provider-neutral tool defs for the agent loop. Pass ``only`` (a set of
        tool names) to expose just a scoped subset — fewer, more relevant tools sharpen
        the model's tool selection and shrink the prompt. Unknown names in ``only`` are
        ignored; the registration order is preserved. Tools the user disabled in the
        Toolsets tab are always excluded — the model never sees them — and so are
        tools whose ``requires`` check says they can't work right now."""
        tools = [t for t in self._tools.values() if t.enabled and not t.unavailable_reason()]
        if only is not None:
            tools = [t for t in tools if t.name in only]
        return [t.definition() for t in tools]

    def cap_definitions(self, defs: list[dict], limit: int) -> tuple[list[dict], list[str]]:
        """Trim ``defs`` to at most ``limit`` tools for ONE provider request.

        OpenAI (and Gemini/Vertex) reject a request with more than 128 tools
        ("array too long … maximum length 128") — a large MCP server such as
        GitHub's pushes Namma's ~110 native tools over that line and every call
        fails. Trimming keeps the native tools and drops MCP tools first (the
        most recently registered first), then anything else from the end.
        Returns ``(kept, dropped_names)``; ``limit <= 0`` disables the cap.
        Stopgap until tool search lands (PROGRESS.md, Phase 2)."""
        if limit <= 0 or len(defs) <= limit:
            return defs, []
        excess = len(defs) - limit

        def _is_mcp(d: dict) -> bool:
            tool = self._tools.get(d.get("name", ""))
            return (tool is not None and tool.category == "mcp") or d.get("name", "").startswith("mcp_")

        drop: set[int] = set()
        for i in range(len(defs) - 1, -1, -1):  # MCP tools first, newest first
            if len(drop) >= excess:
                break
            if _is_mcp(defs[i]):
                drop.add(i)
        for i in range(len(defs) - 1, -1, -1):  # then anything, from the end
            if len(drop) >= excess:
                break
            drop.add(i)
        kept = [d for i, d in enumerate(defs) if i not in drop]
        dropped = [defs[i]["name"] for i in sorted(drop)]
        return kept, dropped

    # -- enable / disable (the Toolsets tab) -------------------------------

    def set_enabled(self, name: str, enabled: bool) -> Optional[Tool]:
        """Turn a tool on/off in memory and return it. Persistence (the
        ``tools.disabled`` list in config) is the caller's job."""
        tool = self._tools.get(name)
        if not tool:
            return None
        if enabled:
            self._disabled.discard(name)
        else:
            self._disabled.add(name)
        tool.enabled = enabled
        return tool

    def set_category_enabled(self, category: str, enabled: bool) -> list[Tool]:
        """Toggle every tool in a toolset at once; returns the affected tools."""
        changed = []
        for tool in self._tools.values():
            if tool.category == category:
                self.set_enabled(tool.name, enabled)
                changed.append(tool)
        return changed

    def disabled_names(self) -> list[str]:
        """The current disabled-set, sorted — what the caller persists to config.
        Only names that still exist as tools are kept (drops stale entries)."""
        return sorted(n for n in self._disabled if n in self._tools)

    def detail(self) -> list[dict]:
        """Every tool with toolset/enabled/destructive info, for the Toolsets tab."""
        return [
            {
                "name": t.name,
                "description": t.one_line(220),
                "category": t.category or "general",
                "destructive": t.destructive,
                "enabled": t.enabled,
                "unavailable": t.unavailable_reason(),
            }
            for t in self.all()
        ]

    # -- execution ---------------------------------------------------------

    def execute(self, name: str, args: Optional[dict] = None) -> ToolResult:
        args = args or {}
        if "_json_error" in args:
            return ToolResult(
                ok=False,
                content="",
                error=(
                    f"Failed to parse tool call arguments as valid JSON. "
                    f"Error: {args['_json_error']}. "
                    f"Raw arguments sent: {args.get('_raw_args') or ''}. "
                    f"Please make sure your arguments match the JSON schema, escape backslashes on Windows "
                    f"(use \\\\ instead of \\), and ensure all quotes and JSON syntax are valid."
                )
            )
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(ok=False, content="", error=f"Unknown tool: {name}")
        if not tool.enabled:
            return ToolResult(ok=False, content="",
                              error=f"Tool '{name}' is disabled in the Toolsets settings.")
        # Phase 7e: user hooks may VETO a call (and only veto — rewriting args
        # or faking results would make the audit trail lie about what ran).
        from namma_agent.core.hooks import registry as _hooks

        hooks = _hooks()
        veto = hooks.pre_tool(name, args)
        if veto:
            return ToolResult(ok=False, content="", error=veto)
        if tool.destructive and self._approval:
            approved = bool(self._approval(tool, args))
            hooks.on_approval(name, args, approved)
            if not approved:
                return ToolResult(ok=False, content="", error=(
                    f"User declined the action. {name} did NOT run and nothing changed — "
                    "don't say it ran; tell the user it was declined."))
        # Phase 23.2: money moves only under a capability token that covers this
        # exact request, and only inside the spending caps — checked here, in code,
        # so no path (sub-agent, routine, channel, prompt) can skip it.
        if tool.money is not None:
            refusal = _money_refusal(tool, args)
            if refusal:
                hooks.post_tool(name, args, ToolResult(ok=False, content="", error=refusal))
                return ToolResult(ok=False, content="", error=refusal)
        # Phase 1d: known secret values are masked in everything the model (and
        # the Activity strip / persisted steps, which render the same content)
        # gets back — a `cat .env` never hands the model a live credential.
        from namma_agent.core.secrets import redact

        try:
            result = tool.handler(args)
            if not isinstance(result, ToolResult):
                result = ToolResult(ok=True, content=_coerce_content(result), data=result)
            result.content = redact(result.content)
            result.error = redact(result.error)
            hooks.post_tool(name, args, result)
            return result
        except Exception as exc:  # noqa: BLE001 - surfaced back to the model
            logger.warning("[tools] %s raised: %s", name, exc)
            failed = ToolResult(ok=False, content="", error=redact(str(exc)))
            hooks.post_tool(name, args, failed)
            return failed


def _money_refusal(tool: Tool, args: dict) -> str:
    """Why a money tool may not run now ("" = it may): its request must fit the
    spending caps and be covered by a capability token (core/capabilities.py)."""
    from namma_agent.core import capabilities as caps
    from namma_agent.core.money import get_money
    try:
        req = tool.money(args)
    except Exception as exc:  # noqa: BLE001 — a malformed request never runs
        return f"Not run: {exc}"
    if req is None:
        return ""
    why = get_money().refuse(float(req.amount or 0), req.merchant,
                             kind=getattr(req, "kind", "") or ("card" if tool.name == "card_checkout" else "upi"),
                             currency=req.currency or "INR")
    if why:
        return f"Not run — the spending caps don't allow it: {why}"
    ok, audit = caps.enforce(tool.name, req, args)
    logger.info("[capability] %s", audit)
    if not ok:
        return f"Not run — no capability for this payment: {audit.get('reason')}"
    return ""


def tool(name: str, description: str, parameters: dict, destructive: bool = False):
    """Decorator that tags a function with a tool spec for later registration."""

    def decorator(fn: Callable) -> Callable:
        fn._tool_spec = {  # type: ignore[attr-defined]
            "name": name,
            "description": description,
            "parameters": parameters,
            "destructive": destructive,
        }
        return fn

    return decorator
