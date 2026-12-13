"""Connector accounts and their sealed tokens (Phase 18.1 / 18.8).

* Each (connector, account) grant is one blob in the secret store under
  ``NAMMA_CONN_<24 hex>`` — the OS credential vault or the encrypted file vault,
  like the typed vault. Never bridged into the environment, never listed as a
  secret, and masked in every tool result and log as ``connector:<id>/<account>``.
* ``connectors.index.json`` next to the store holds only what the UI may show:
  account label, identity (email/login), granted scopes, expiry, health, which
  account is the default, and the connector's read/write toggles.
* A dynamically registered client (RFC 7591) keeps its secret as the reserved
  account ``__client__``.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Optional

from namma_agent.core.connectors.broker import TokenSet
from namma_agent.core.secrets import CONN_PREFIX

CLIENT_ACCOUNT = "__client__"
_ACCOUNT_RE = re.compile(r"[^a-z0-9._@+-]+")


def account_id(label: str) -> str:
    """``"Work Gmail"`` → ``"work-gmail"``. Blank → ``"default"``."""
    out = _ACCOUNT_RE.sub("-", str(label or "").strip().lower()).strip("-.")[:48]
    return out or "default"


class TokenStore:
    def __init__(self, store=None, index_path: Optional[Path] = None):
        if store is None:
            from namma_agent.core.secrets import get_store
            store = get_store()
        self.store = store
        if index_path is None:
            index_path = Path(getattr(store, "_dir", ".")) / "connectors.index.json"
        self.index_path = Path(index_path)
        self._lock = threading.RLock()

    # -- index -----------------------------------------------------------------

    def _load(self) -> dict:
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        tmp.replace(self.index_path)

    @staticmethod
    def _key(connector: str, account: str) -> str:
        h = hashlib.sha256(f"{connector}\0{account}".encode("utf-8")).hexdigest()[:24].upper()
        return CONN_PREFIX + h

    def _node(self, data: dict, connector: str) -> dict:
        node = data.setdefault(connector, {})
        node.setdefault("accounts", {})
        node.setdefault("read", True)
        node.setdefault("write", False)       # writes are opt-in
        return node

    # -- accounts --------------------------------------------------------------

    def save(self, connector: str, account: str, tokens: TokenSet, *, label: str = "",
             identity: str = "", scopes: Optional[list] = None) -> dict:
        with self._lock:
            if not self.store.set(self._key(connector, account), json.dumps(tokens.to_dict())):
                raise RuntimeError("the secret store refused the token")
            data = self._load()
            node = self._node(data, connector)
            prev = node["accounts"].get(account, {})
            first = not node["accounts"]
            node["accounts"][account] = {
                "label": label or prev.get("label") or account,
                "identity": identity or prev.get("identity", ""),
                "scopes": list(scopes if scopes is not None else
                               (tokens.scope.split() if tokens.scope else prev.get("scopes", []))),
                "connected_at": prev.get("connected_at") or time.time(),
                "expires_at": tokens.expires_at,
                "refreshable": bool(tokens.refresh_token),
                "health": prev.get("health", {}),
            }
            if first or not node.get("default"):
                node["default"] = account
            self._save(data)
        self._changed()
        return self.account(connector, account) or {}

    def tokens(self, connector: str, account: str) -> Optional[TokenSet]:
        raw = self.store.get(self._key(connector, account))
        if not raw:
            return None
        try:
            return TokenSet.from_dict(json.loads(raw))
        except (ValueError, TypeError):
            return None

    def update_tokens(self, connector: str, account: str, tokens: TokenSet) -> None:
        with self._lock:
            self.store.set(self._key(connector, account), json.dumps(tokens.to_dict()))
            data = self._load()
            acct = self._node(data, connector)["accounts"].get(account)
            if acct is not None:
                acct["expires_at"] = tokens.expires_at
                acct["refreshable"] = bool(tokens.refresh_token)
                self._save(data)
        self._changed()

    def delete(self, connector: str, account: str) -> bool:
        with self._lock:
            self.store.delete(self._key(connector, account))
            data = self._load()
            node = self._node(data, connector)
            gone = node["accounts"].pop(account, None) is not None
            if node.get("default") == account:
                node["default"] = next(iter(node["accounts"]), "")
            self._save(data)
        self._changed()
        return gone

    def accounts(self, connector: str) -> list[dict]:
        node = self._load().get(connector) or {}
        default = node.get("default", "")
        return [{"id": aid, **a, "default": aid == default}
                for aid, a in (node.get("accounts") or {}).items()]

    def account(self, connector: str, account: str) -> Optional[dict]:
        return next((a for a in self.accounts(connector) if a["id"] == account), None)

    def resolve(self, connector: str, account: str = "") -> str:
        """The account id to use: the one named (by id or label), else the default.
        Raises LookupError with a readable message."""
        accts = self.accounts(connector)
        if not accts:
            raise LookupError(f"{connector} isn't connected yet")
        if account:
            want = account_id(account)
            for a in accts:
                if a["id"] == want or str(a.get("label", "")).lower() == account.lower() \
                        or str(a.get("identity", "")).lower() == account.lower():
                    return a["id"]
            names = ", ".join(a["label"] for a in accts)
            raise LookupError(f"no {connector} account called {account!r} (have: {names})")
        return next((a["id"] for a in accts if a["default"]), accts[0]["id"])

    def set_default(self, connector: str, account: str) -> bool:
        with self._lock:
            data = self._load()
            node = self._node(data, connector)
            if account not in node["accounts"]:
                return False
            node["default"] = account
            self._save(data)
        return True

    def set_health(self, connector: str, account: str, ok: bool, detail: str,
                   identity: str = "") -> None:
        with self._lock:
            data = self._load()
            acct = self._node(data, connector)["accounts"].get(account)
            if acct is None:
                return
            acct["health"] = {"ok": bool(ok), "detail": detail[:200], "at": time.time()}
            if identity:
                acct["identity"] = identity[:120]
            self._save(data)

    # -- toggles -----------------------------------------------------------------

    def toggles(self, connector: str) -> dict:
        node = self._load().get(connector) or {}
        return {"read": node.get("read", True), "write": node.get("write", False)}

    def set_toggles(self, connector: str, read: Optional[bool] = None,
                    write: Optional[bool] = None) -> dict:
        with self._lock:
            data = self._load()
            node = self._node(data, connector)
            if read is not None:
                node["read"] = bool(read)
            if write is not None:
                node["write"] = bool(write)
            self._save(data)
        return self.toggles(connector)

    # -- dynamically registered clients ------------------------------------------

    def save_client(self, connector: str, client_id: str, client_secret: str = "") -> None:
        with self._lock:
            if client_secret:
                self.store.set(self._key(connector, CLIENT_ACCOUNT),
                               json.dumps({"client_secret": client_secret}))
            data = self._load()
            self._node(data, connector)["client_id"] = client_id
            self._save(data)
        self._changed()

    def client(self, connector: str) -> tuple[str, str]:
        node = self._load().get(connector) or {}
        cid = str(node.get("client_id") or "")
        secret = ""
        raw = self.store.get(self._key(connector, CLIENT_ACCOUNT)) if cid else None
        if raw:
            try:
                secret = str(json.loads(raw).get("client_secret") or "")
            except ValueError:
                secret = ""
        return cid, secret

    def forget(self, connector: str) -> None:
        """Remove every account and the registered client (custom connector deleted)."""
        for a in self.accounts(connector):
            self.store.delete(self._key(connector, a["id"]))
        self.store.delete(self._key(connector, CLIENT_ACCOUNT))
        with self._lock:
            data = self._load()
            data.pop(connector, None)
            self._save(data)
        self._changed()

    # -- public metadata (discovered MCP sign-in endpoints) --------------------------

    def save_meta(self, connector: str, key: str, value) -> None:
        with self._lock:
            data = self._load()
            self._node(data, connector).setdefault("meta", {})[key] = value
            self._save(data)

    def all_meta(self, key: str) -> dict:
        return {c: n["meta"][key] for c, n in self._load().items()
                if isinstance(n.get("meta"), dict) and key in n["meta"]}

    # -- masking -------------------------------------------------------------------

    def redaction_pairs(self) -> list[tuple[str, str]]:
        out = []
        for connector, node in self._load().items():
            for aid in (node.get("accounts") or {}):
                t = self.tokens(connector, aid)
                if t is None:
                    continue
                for value in (t.access_token, t.refresh_token, t.id_token):
                    if value and len(value) >= 8:
                        out.append((value, f"connector:{connector}/{aid}"))
            _cid, secret = self.client(connector)
            if secret and len(secret) >= 8:
                out.append((secret, f"connector:{connector}/client"))
        return out

    @staticmethod
    def _changed() -> None:
        from namma_agent.core.secrets import refresh_redaction
        refresh_redaction()


_TOKENS: Optional[TokenStore] = None
_LOCK = threading.Lock()


def get_tokens() -> TokenStore:
    global _TOKENS
    with _LOCK:
        if _TOKENS is None:
            _TOKENS = TokenStore()
        return _TOKENS


def set_tokens(store: Optional[TokenStore]) -> None:
    global _TOKENS
    with _LOCK:
        _TOKENS = store
    TokenStore._changed()


def current_tokens() -> Optional[TokenStore]:
    return _TOKENS
