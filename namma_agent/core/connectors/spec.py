"""Connector definitions (Phase 18.1 / 18.13): one format for built-in presets and
the custom connectors a user (or the Setup agent) adds.

A definition says how to sign in (``kind`` + the OAuth endpoints and their quirks)
and what the connector can do (``operations``: declarative HTTP calls that become
tools). It never holds a secret: a client secret is named by ``client_secret_env``
and lives in the vault.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Optional
from urllib.parse import urlparse

KINDS = ("oauth", "api_key", "bearer", "basic", "none")
CLIENT_AUTH = ("none", "client_secret_basic", "client_secret_post")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")
_OP_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
_PATH_PARAM = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class SpecError(ValueError):
    """A connector definition that can't be used (message is shown to the user)."""


@dataclass
class Operation:
    """One HTTP call a connector offers as a tool. ``GET`` operations sit under the
    connector's read toggle; anything else under write, registered destructive."""
    name: str
    method: str = "GET"
    path: str = "/"
    description: str = ""
    params: dict = field(default_factory=dict)       # JSON-schema properties
    required: list = field(default_factory=list)
    query: list = field(default_factory=list)        # params sent as ?query (non-GET)
    safe: bool = False      # a POST that only reads (Notion search, Dropbox list_folder)
    base: str = ""          # a named entry of the connector's api_bases ("" = api_base)

    @property
    def writes(self) -> bool:
        return self.method.upper() != "GET" and not self.safe

    def path_params(self) -> list[str]:
        return _PATH_PARAM.findall(self.path)

    @classmethod
    def from_dict(cls, d: dict) -> "Operation":
        op = cls(name=str(d.get("name") or ""), method=str(d.get("method") or "GET").upper(),
                 path=str(d.get("path") or "/"), description=str(d.get("description") or ""),
                 params=dict(d.get("params") or {}), required=list(d.get("required") or []),
                 query=list(d.get("query") or []), safe=bool(d.get("safe")),
                 base=str(d.get("base") or ""))
        if not _OP_RE.match(op.name):
            raise SpecError(f"operation name {op.name!r}: use lower_snake_case")
        if op.method not in METHODS:
            raise SpecError(f"operation {op.name}: method must be one of {', '.join(METHODS)}")
        if not op.path.startswith("/") or "://" in op.path or ".." in op.path:
            raise SpecError(f"operation {op.name}: path must be relative to the API base (start with /)")
        for p in op.path_params():
            op.params.setdefault(p, {"type": "string"})
            if p not in op.required:
                op.required.append(p)
        return op


@dataclass
class AuthSpec:
    id: str
    title: str
    kind: str = "oauth"
    description: str = ""
    category: str = "apps"
    # OAuth endpoints and quirks
    authorize_url: str = ""
    token_url: str = ""
    revoke_url: str = ""
    device_url: str = ""            # RFC 8628 device_authorization_endpoint
    registration_url: str = ""      # RFC 7591 dynamic client registration
    scopes: list = field(default_factory=list)
    scope_sep: str = " "
    client_auth: str = "none"
    pkce: bool = True
    extra_authorize: dict = field(default_factory=dict)
    audience: str = ""
    resource: str = ""
    token_path: str = ""            # dotted path to the token object (Slack: authed_user)
    client_id_env: str = ""
    client_secret_env: str = ""
    # calling the API
    api_base: str = ""
    # Extra API hosts by name, for services split across hosts (Google Docs, Sheets,
    # People). Each must share api_base's registrable domain; operations pick one by name.
    api_bases: dict = field(default_factory=dict)
    test_path: str = ""             # path that proves the sign-in works ("me")
    test_method: str = "GET"
    api_headers: dict = field(default_factory=dict)  # fixed headers (Notion-Version …)
    identity_fields: list = field(default_factory=lambda: ["email", "login", "username", "name"])
    header: str = "Authorization"   # api_key / bearer: which header carries it
    header_format: str = "Bearer {token}"
    docs_url: str = ""
    domain: str = ""                # the service's registrable domain (endpoint binding)
    operations: list = field(default_factory=list)
    custom: bool = False
    scope_notes: dict = field(default_factory=dict)  # scope -> plain words, for the sign-in card

    # -- serialization -------------------------------------------------------

    def to_dict(self, *, public: bool = False) -> dict:
        d = asdict(self)
        d["operations"] = [asdict(o) if isinstance(o, Operation) else dict(o)
                           for o in self.operations]
        if public:
            d["read_ops"] = [o.name for o in self.operations if not o.writes]
            d["write_ops"] = [o.name for o in self.operations if o.writes]
        return d

    @classmethod
    def from_dict(cls, d: dict, *, custom: bool = False) -> "AuthSpec":
        if not isinstance(d, dict):
            raise SpecError("a connector definition must be an object")
        known = set(cls.__dataclass_fields__)
        extra = sorted(set(d) - known - {"read_ops", "write_ops"})
        secrets = [k for k in extra if re.search(r"secret|token|password", k, re.I)]
        if secrets:
            raise SpecError(f"definitions never hold secrets ({', '.join(secrets)}); "
                            "save them with request_secret and name them in client_secret_env")
        kw = {k: v for k, v in d.items() if k in known}
        spec = cls(**kw)
        spec.custom = custom or bool(d.get("custom"))
        spec.operations = [o if isinstance(o, Operation) else Operation.from_dict(o)
                           for o in (spec.operations or [])]
        spec.scopes = [str(s) for s in (spec.scopes or [])]
        spec.validate()
        return spec

    # -- checks --------------------------------------------------------------

    def validate(self) -> None:
        if not _ID_RE.match(self.id or ""):
            raise SpecError(f"connector id {self.id!r}: 2-40 chars, lowercase, starting with a letter")
        if not self.title:
            raise SpecError("a connector needs a title")
        if self.kind not in KINDS:
            raise SpecError(f"kind must be one of {', '.join(KINDS)}")
        if self.client_auth not in CLIENT_AUTH:
            raise SpecError(f"client_auth must be one of {', '.join(CLIENT_AUTH)}")
        for env in (self.client_id_env, self.client_secret_env):
            if env and not _ENV_RE.match(env):
                raise SpecError(f"{env!r} isn't a valid variable name")
        if self.kind == "oauth":
            if not (self.token_url and (self.authorize_url or self.device_url)):
                raise SpecError("an OAuth connector needs a token URL and an authorize or device URL")
            if self.client_auth != "none" and not self.client_secret_env:
                raise SpecError(f"client_auth {self.client_auth} needs client_secret_env")
        for name in ("authorize_url", "token_url", "revoke_url", "device_url",
                     "registration_url", "api_base"):
            url = getattr(self, name)
            if url and not _https(url):
                raise SpecError(f"{name} must be an https:// URL (got {url!r})")
        if self.operations and not self.api_base:
            raise SpecError("operations need an api_base")
        root = _registrable(urlparse(self.api_base).hostname or "") if self.api_base else ""
        for alias, url in (self.api_bases or {}).items():
            if not re.match(r"^[a-z][a-z0-9_]{0,23}$", str(alias)):
                raise SpecError(f"api_bases name {alias!r}: lowercase letters, digits and _")
            if not _https(str(url)):
                raise SpecError(f"api_bases.{alias} must be an https:// URL (got {url!r})")
            if _registrable(urlparse(str(url)).hostname or "") != root:
                raise SpecError(f"api_bases.{alias} must be on {root or 'the api_base domain'}")
        for o in self.operations:
            if o.base and o.base not in (self.api_bases or {}):
                raise SpecError(f"operation {o.name}: base {o.base!r} isn't in api_bases")
        if self.test_method.upper() not in METHODS:
            raise SpecError("test_method must be an HTTP method")
        if self.test_path and (not self.test_path.startswith("/") or "://" in self.test_path):
            raise SpecError("test_path must be a path under the API base, starting with /")
        names = [o.name for o in self.operations]
        if len(names) != len(set(names)):
            raise SpecError("operation names must be unique")

    def op(self, name: str) -> Optional[Operation]:
        return next((o for o in self.operations if o.name == name), None)

    def endpoint_hosts(self) -> list[str]:
        return [urlparse(u).hostname or "" for u in
                (self.authorize_url, self.token_url, self.revoke_url, self.device_url,
                 self.registration_url, self.api_base, *(self.api_bases or {}).values()) if u]


def _https(url: str) -> bool:
    try:
        p = urlparse(url)
    except ValueError:
        return False
    if p.scheme == "https" and p.hostname:
        return True
    # loopback http is allowed for local test servers only
    return p.scheme == "http" and (p.hostname or "") in ("127.0.0.1", "localhost", "::1")


def _registrable(host: str) -> str:
    """Last two labels of a host ("docs.googleapis.com" -> "googleapis.com"); loopback as is."""
    parts = [p for p in (host or "").lower().split(".") if p]
    return ".".join(parts[-2:]) if len(parts) > 2 else ".".join(parts)


def dig(obj: Any, path: str) -> Any:
    """``dig({"a": {"b": 1}}, "a.b") == 1``; ``""`` returns obj."""
    for part in [p for p in (path or "").split(".") if p]:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(part)
    return obj
