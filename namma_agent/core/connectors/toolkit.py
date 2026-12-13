"""Connector tools (Phase 18.3, 18.8, 18.13 step 6).

* Each connected connector's operations become tools named ``<connector>_<op>``.
  Reads sit behind the connector's **read** toggle; writes behind **write** (off by
  default) and are registered ``destructive=True``, so the action gate decides.
* ``connector_get`` (read) and ``connector_call`` (any method, destructive) reach any
  path under a connector's API base — locked there by :meth:`ConnectorHub.url_for`.
  The server attaches the token; the model never sees it.
* Every tool takes an optional ``account``; with none the default is used, and the
  result says which account answered.
* Results are outside content: the ``connectors`` category is untrusted (17.4).
"""
from __future__ import annotations

import json
from typing import Optional

from namma_agent.core.connectors.hub import ConnectorError, ConnectorHub
from namma_agent.core.connectors.spec import AuthSpec, Operation
from namma_agent.core.tools import ToolRegistry, ToolResult

CATEGORY = "connectors"
_ACCOUNT = {"type": "string", "description": "Which linked account to use (label or email). "
                                             "Omit for the default account."}


#: API bookkeeping that tells the model nothing (Google/Microsoft/most REST APIs).
_NOISE_KEYS = frozenset({
    "etag", "kind", "iCalUID", "sequence", "htmlLink", "reminders", "defaultReminders",
    "accessRole", "nextSyncToken", "nextPageToken", "selfLink", "eventType",
    "@odata.etag", "@odata.context", "@odata.nextLink", "conferenceSolution", "signature",
})


def slim(value, _depth: int = 0):
    """``value`` without bookkeeping keys and empty values, and without the user's
    own creator/organizer stamps: two calendar events were 3.7k characters of
    this, which pushed real results out of the model's context (2026-12-13)."""
    if _depth > 12:
        return value
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in _NOISE_KEYS:
                continue
            if k in ("creator", "organizer") and isinstance(v, dict) and v.get("self"):
                continue
            v = slim(v, _depth + 1)
            if v in (None, "", [], {}):
                continue
            out[k] = v
        return out
    if isinstance(value, list):
        return [slim(v, _depth + 1) for v in value]
    return value


def _render(spec: AuthSpec, res: dict, hub: ConnectorHub, named: str) -> ToolResult:
    acct = hub.tokens.account(spec.id, res.get("account", "")) or {}
    who = acct.get("label") or res.get("account") or "default"
    head = f"[{spec.title} · account: {who}{'' if named else ' (default)'} · HTTP {res['status']}]"
    body = json.dumps(slim(res["json"]), ensure_ascii=False,
                      separators=(",", ":"))[:12_000] if res["json"] is not None \
        else res["text"]
    if res.get("truncated"):
        body += "\n…(truncated)"
    if not res["ok"]:
        return ToolResult(ok=False, content="", error=f"{head} {body[:1500]}")
    return ToolResult(ok=True, content=f"{head}\n{body}", data={"account": res.get("account")})


def _who(hub: ConnectorHub, spec: AuthSpec, account: str) -> str:
    try:
        aid = hub.tokens.resolve(spec.id, account)
    except LookupError:
        return account or "no account"
    acct = hub.tokens.account(spec.id, aid) or {}
    return f"account: {acct.get('label') or aid}{'' if account else ' (default)'}"


class ConnectorTools:
    def __init__(self, hub: ConnectorHub, registry: ToolRegistry):
        self.hub = hub
        self.registry = registry
        self._names: set[str] = set()

    # -- the two generic tools (always present) ---------------------------------

    def register_generic(self) -> None:
        hub = self.hub

        def connected_ids() -> list[str]:
            return [s["id"] for s in hub.status()]

        def get(args: dict) -> ToolResult:
            cid = str(args.get("connector") or "")
            try:
                spec = hub.spec(cid)
                if not hub.tokens.toggles(cid)["read"]:
                    return ToolResult(False, "", error=f"{spec.title} reads are turned off in Settings → Connectors")
                res = hub.request(cid, "GET", str(args.get("path") or "/"),
                                  query=args.get("query") or {}, account=str(args.get("account") or ""))
            except (ConnectorError, LookupError) as exc:
                return ToolResult(False, "", error=f"{exc} (connected: {', '.join(connected_ids()) or 'none'})")
            return _render(spec, res, hub, str(args.get("account") or ""))

        def call(args: dict) -> ToolResult:
            cid = str(args.get("connector") or "")
            method = str(args.get("method") or "POST").upper()
            try:
                spec = hub.spec(cid)
                if method != "GET" and not hub.tokens.toggles(cid)["write"]:
                    return ToolResult(False, "", error=f"{spec.title} writes are turned off in Settings → "
                                                       "Connectors; ask the user to turn them on")
                res = hub.request(cid, method, str(args.get("path") or "/"),
                                  query=args.get("query") or {}, body=args.get("body"),
                                  account=str(args.get("account") or ""))
            except (ConnectorError, LookupError) as exc:
                return ToolResult(False, "", error=str(exc))
            return _render(spec, res, hub, str(args.get("account") or ""))

        base = {"connector": {"type": "string", "description": "Connector id, e.g. github"},
                "path": {"type": "string", "description": "Path under the connector's API base, "
                                                          "starting with /"},
                "query": {"type": "object", "description": "Query-string parameters"},
                "account": _ACCOUNT}
        with self.registry.categorize(CATEGORY):
            self.registry.register(
                "connector_get",
                "Read from a connected service's API (GET under its API base; the server signs "
                "the call). Use the connector's own tools first when one fits.",
                {"type": "object", "properties": base, "required": ["connector", "path"]}, get)
            self.registry.register(
                "connector_call",
                "Change something through a connected service's API (POST/PUT/PATCH/DELETE under "
                "its API base). Needs the connector's write toggle; asks for approval.",
                {"type": "object", "properties": {
                    **base, "method": {"type": "string", "enum": ["POST", "PUT", "PATCH", "DELETE"]},
                    "body": {"type": "object", "description": "JSON body"}},
                 "required": ["connector", "method", "path"]}, call, destructive=True)

    # -- per-connector operation tools ---------------------------------------------

    def tool_name(self, spec: AuthSpec, op: Operation) -> str:
        name = f"{spec.id.replace('-', '_')}_{op.name}"
        existing = self.registry.get(name)
        if existing is not None and name not in self._names:
            name = f"conn_{name}"
        return name[:64]

    def refresh(self) -> list[str]:
        """Re-register operation tools to match connections and toggles."""
        for name in list(self._names):
            self.registry.unregister(name)
        self._names.clear()
        for spec in self.hub.specs().values():
            if not spec.operations or not self.hub.tokens.accounts(spec.id):
                continue
            tog = self.hub.tokens.toggles(spec.id)
            for op in spec.operations:
                if (op.writes and not tog["write"]) or (not op.writes and not tog["read"]):
                    continue
                self._register_op(spec, op)
        return sorted(self._names)

    def _register_op(self, spec: AuthSpec, op: Operation) -> None:
        hub = self.hub
        name = self.tool_name(spec, op)
        path_params = op.path_params()

        def handler(args: dict, _spec=spec, _op=op) -> ToolResult:
            args = dict(args or {})
            account = str(args.pop("account", "") or "")
            path = _op.path
            for p in path_params:
                val = str(args.pop(p, "") or "")
                if not val or "/" in val or ".." in val:
                    return ToolResult(False, "", error=f"{p} is required (one path segment)")
                from urllib.parse import quote
                path = path.replace("{" + p + "}", quote(val, safe="@:"))
            if _op.method == "GET":
                query, body = args, None
            else:
                query = {k: args.pop(k) for k in list(args) if k in _op.query}
                body = args
            try:
                res = hub.request(_spec.id, _op.method, path, query=query, body=body, account=account,
                                  base=_op.base)
            except (ConnectorError, LookupError) as exc:
                return ToolResult(False, "", error=f"{_spec.title} ({_who(hub, _spec, account)}): {exc}")
            return _render(_spec, res, hub, account)

        props = {**op.params, "account": _ACCOUNT}
        desc = f"{spec.title}: {op.description or op.name}"
        with self.registry.categorize(CATEGORY):
            self.registry.register(name, desc, {"type": "object", "properties": props,
                                                "required": list(op.required)},
                                   handler, destructive=op.writes)
        self._names.add(name)

    def names(self) -> list[str]:
        return sorted(self._names)


def operations_from_openapi(doc: dict, picks: Optional[list[str]] = None, limit: int = 40) -> list[dict]:
    """Turn an OpenAPI 3 document's operations into connector operation dicts.
    ``picks`` is a list of operationIds (or "METHOD /path") the user chose; with none,
    every GET is taken (reads only — writes must be picked). Bodies come from a JSON
    ``requestBody`` schema's top-level properties."""
    import re

    out: list[dict] = []
    seen: set[str] = set()
    want = {p.strip() for p in (picks or []) if str(p).strip()}
    comps = (doc.get("components") or {}) if isinstance(doc, dict) else {}

    def resolve(obj):
        ref = obj.get("$ref") if isinstance(obj, dict) else None
        if ref and ref.startswith("#/components/"):
            node = comps
            for part in ref.split("/")[2:]:
                node = (node or {}).get(part, {})
            return node or {}
        return obj or {}

    for path, item in ((doc or {}).get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        shared = [resolve(p) for p in item.get("parameters") or []]
        for method, opd in item.items():
            m = method.upper()
            if m not in ("GET", "POST", "PUT", "PATCH", "DELETE") or not isinstance(opd, dict):
                continue
            op_id = str(opd.get("operationId") or "")
            key = f"{m} {path}"
            if want and op_id not in want and key not in want:
                continue
            if not want and m != "GET":
                continue
            name = re.sub(r"[^a-z0-9]+", "_", (op_id or f"{m}_{path}").lower()).strip("_")[:47]
            if not name or not name[0].isalpha():
                name = "op_" + name
            if name in seen:
                continue
            seen.add(name)
            params, required, query = {}, [], []
            for p in shared + [resolve(p) for p in opd.get("parameters") or []]:
                if p.get("in") not in ("path", "query") or not p.get("name"):
                    continue
                pname = re.sub(r"[^A-Za-z0-9_]", "_", str(p["name"]))
                sch = resolve(p.get("schema") or {})
                params[pname] = {"type": sch.get("type", "string"),
                                 "description": str(p.get("description") or "")[:200]}
                if p.get("required") or p.get("in") == "path":
                    required.append(pname)
                if p.get("in") == "query" and m != "GET":
                    query.append(pname)
                if p.get("in") == "path" and pname != p["name"]:
                    path = path.replace("{" + p["name"] + "}", "{" + pname + "}")
            body = resolve(((resolve(opd.get("requestBody") or {}).get("content") or {})
                            .get("application/json") or {}).get("schema") or {})
            for bname, bsch in (body.get("properties") or {}).items():
                params.setdefault(bname, {"type": resolve(bsch).get("type", "string")})
            for bname in body.get("required") or []:
                if bname not in required:
                    required.append(bname)
            out.append({"name": name, "method": m, "path": path,
                        "description": str(opd.get("summary") or opd.get("description") or "")[:240],
                        "params": params, "required": required, "query": query})
            if len(out) >= limit:
                return out
    return out
