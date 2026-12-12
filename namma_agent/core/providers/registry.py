"""Provider registry + fallback chain.

Builds the active provider(s) from config. ``provider.type`` selects the adapter;
an optional ``provider.fallback`` list provides ordered alternates that are tried
when the primary is unavailable or errors.

    provider:
      type: anthropic
      model: claude-sonnet-4-6
      max_tokens: 4096
      temperature: 0.3
      fallback:
        - type: openai
          model: gpt-4o-mini
        - type: openai_compat
          model: llama3.1
          base_url: http://localhost:11434/v1

Credential pools: a provider may carry several API keys for the SAME
provider. Set ``OPENAI_API_KEY_2``, ``OPENAI_API_KEY_3``, ... next to the
usual key var (or a comma-separated list in the var itself, or an
``api_keys:`` list in config) and the registry builds one provider instance
per key behind :class:`CredentialPool`. When a key is rate-limited (429) or
rejected (quota/auth), the pool cools that key down and retries the same
turn with the next one. A single key behaves exactly as before.
"""
from __future__ import annotations

import os
import re
import threading
import time
from typing import Callable, Optional

from namma_agent.core.logger import logger

from .anthropic_provider import AnthropicProvider
from .base import LLMResponse, Provider, ProviderError, ThinkingCallback, TokenCallback
from .bedrock_provider import BedrockProvider
from .catalog import CATALOG, get_entry, is_strict
from .cloud_compat import AzureProvider, VertexProvider
from .google_provider import GoogleProvider
from .openai_compat import OpenAICompatProvider
from .openai_provider import OpenAIProvider

#: catalogue ``adapter`` -> the class that speaks that wire format.
ADAPTERS: dict[str, type[Provider]] = {
    "openai": OpenAIProvider,
    "anthropic": AnthropicProvider,
    "google": GoogleProvider,
    "openai_compat": OpenAICompatProvider,
    "bedrock": BedrockProvider,
    "vertex": VertexProvider,
    "azure": AzureProvider,
}

#: type string (catalogue id or alias) -> provider class. DERIVED from the
#: catalogue (core/providers/catalog.py) — add a provider there, not here.
PROVIDER_TYPES: dict[str, type[Provider]] = {
    t: ADAPTERS[p["adapter"]] for p in CATALOG for t in (p["id"], *p["aliases"])
}

#: Per-type defaults so a bare ``type: groq`` just works: the catalogue's
#: base_url and key env var (DERIVED from the catalogue, aliases included).
_TYPE_DEFAULTS: dict[str, dict] = {
    t: {k: v for k, v in (("base_url", p["base_url"]), ("api_key_env", p["key_env"])) if v}
    for p in CATALOG for t in (p["id"], *p["aliases"])
}


def build_provider(cfg: dict) -> Provider:
    """Instantiate a single provider from one config block."""
    cfg = dict(cfg)
    ptype = (cfg.pop("type", None) or "").lower()
    if ptype not in PROVIDER_TYPES:
        raise ValueError(
            f"Unknown provider type {ptype!r}. Known: {sorted(set(PROVIDER_TYPES))}"
        )
    cfg.pop("fallback", None)
    _explicit_api_keys = cfg.get("api_keys")
    for key, val in _TYPE_DEFAULTS.get(ptype, {}).items():
        if not cfg.get(key):        # "" / None from a profile still gets the default
            cfg[key] = val
    if is_strict(ptype):
        # Borrowed adapter: read only this provider's own key var, never the
        # adapter's conventional one (OPENAI_API_KEY / ANTHROPIC_API_KEY).
        cfg.setdefault("key_fallback", False)
    cooldown_s = cfg.pop("key_cooldown_s", DEFAULT_KEY_COOLDOWN_S)
    cfg.pop("api_keys", None)  # consumed by _pool_keys below, not the adapter
    cls = PROVIDER_TYPES[ptype]
    # Credential pool: several keys for this one provider. Cloud-SDK adapters
    # (Bedrock / Vertex) authenticate through their SDK credential chain, not
    # a single API key, so pooling does not apply to them.
    entry = get_entry(ptype) or {}
    keys = [] if entry.get("adapter") in ("bedrock", "vertex") else _pool_keys(
        {**cfg, "api_keys": _explicit_api_keys})
    if len(keys) > 1:
        # One attempt per key: the pool itself is the retry, so a limited
        # key fails over at once instead of sleeping through its own
        # max_retries backoff first.
        members = [cls(**{**cfg, "api_key": key, "max_retries": 1})
                   for key in keys]
        return CredentialPool(members, cooldown_s=cooldown_s)
    if len(keys) == 1 and keys[0] != cfg.get("api_key"):
        # e.g. only <VAR>_2 is set, or the var held "key," — use the clean key.
        cfg["api_key"] = keys[0]
    return cls(**cfg)


# ---------------------------------------------------------------------------
# Credential pools — several API keys for ONE provider
# ---------------------------------------------------------------------------

#: How long a rate-limited / rejected key sits out before it is tried again.
DEFAULT_KEY_COOLDOWN_S = 60.0

#: Error text that means "this key is the problem", not the request: a rate
#: limit, an exhausted quota, or a rejected credential. Anything else (a 400
#: from a bad request, a network blip) must NOT burn the other keys.
_KEY_ERROR_MARKERS = (
    "rate limit", "rate_limit", "ratelimit", "quota",
    "freeusagelimit", "too many requests",
    "invalid api key", "invalid_api_key", "incorrect api key",
    "api key not valid", "authentication failed", "authentication error",
)

#: Status codes match as whole numbers only: "140129 tokens" contains
#: "401" but is a context-length 400, not a rejected key.
_KEY_ERROR_STATUS = re.compile(r"\b(401|403|429)\b")


def _is_key_error(exc: Exception) -> bool:
    blob = str(exc).lower()
    return bool(_KEY_ERROR_STATUS.search(blob)) or any(
        marker in blob for marker in _KEY_ERROR_MARKERS)


def _split_keys(value) -> list[str]:
    """One config/env value -> clean key list (comma-separated allowed)."""
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            out.extend(_split_keys(item))
        return out
    return [part.strip() for part in str(value).split(",") if part.strip()]


def _pool_keys(cfg: dict) -> list[str]:
    """Every key configured for this provider, in order, de-duplicated.

    Sources, first match wins: an explicit ``api_keys:`` list or ``api_key:``
    value in config (either may be comma-separated); otherwise the key env
    var itself (comma-separated allowed) plus its numbered siblings
    ``<VAR>_2``, ``<VAR>_3``, ... up to ``<VAR>_20``.
    """
    keys = _split_keys(cfg.get("api_keys")) or _split_keys(cfg.get("api_key"))
    if not keys:
        env = (cfg.get("api_key_env") or "").strip()
        if env:
            keys = _split_keys(os.environ.get(env))
            for n in range(2, 21):
                keys.extend(_split_keys(os.environ.get(f"{env}_{n}")))
    seen: set[str] = set()
    unique: list[str] = []
    for key in keys:
        if key not in seen:
            seen.add(key)
            unique.append(key)
    return unique


class CredentialPool(Provider):
    """Several instances of the SAME provider, one per API key.

    Implements the :class:`Provider` interface like :class:`ProviderChain`,
    but the links differ only by credential. A key that answers 429 / quota /
    auth errors is marked cooling down and the same turn is retried with the
    next key; the pool then sticks with the key that worked. Key values are
    never logged — only a key's position ("key 2 of 3").
    """

    # Member providers record their own usage; the pool must not count twice.
    _metered = False

    def __init__(self, providers: list[Provider],
                 cooldown_s: float = DEFAULT_KEY_COOLDOWN_S,
                 clock: Callable[[], float] = time.monotonic):
        if not providers:
            raise ValueError("CredentialPool needs at least one provider")
        # Not _providers: service.info() reads that name on a chain to
        # list its links, and a pool is ONE provider with several keys.
        self._members = providers
        self._lock = threading.Lock()
        self._cooldown_s = max(0.0, float(cooldown_s))
        self._clock = clock
        self._cooling_until = [0.0] * len(providers)
        self._cursor = 0  # index of the key to try first (last one that worked)
        primary = providers[0]
        self.name = primary.name
        self.model = primary.model

    @property
    def active(self) -> Provider:
        with self._lock:
            return self._members[self._cursor]

    @property
    def key_count(self) -> int:
        return len(self._members)

    @property
    def timeout_s(self) -> float:
        return float(sum(float(getattr(p, "timeout_s", 60.0) or 60.0)
                         for p in self._members))

    @property
    def max_retries(self) -> int:
        return max(int(getattr(p, "max_retries", 1) or 1) for p in self._members)

    def is_available(self) -> bool:
        return any(p.is_available() for p in self._members)

    def unavailable_reason(self) -> str:
        if self.is_available():
            return ""
        return self._members[0].unavailable_reason()

    def _order(self) -> list[int]:
        """Indices to try: from the cursor, skipping keys still cooling down.

        If every key is cooling down, fall back to the one whose cooldown
        ends soonest — a soft cooldown must not turn into a hard outage.
        """
        with self._lock:
            now = self._clock()
            rotated = [(self._cursor + i) % len(self._members)
                       for i in range(len(self._members))]
            ready = [i for i in rotated if self._cooling_until[i] <= now]
            if ready:
                return ready
            return [min(rotated, key=lambda i: self._cooling_until[i])]

    def generate(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        stream: bool = False,
        on_token: Optional[TokenCallback] = None,
        on_thinking: Optional[ThinkingCallback] = None,
    ) -> LLMResponse:
        last_exc: Optional[Exception] = None
        total = len(self._members)
        for idx in self._order():
            provider = self._members[idx]
            if not provider.is_available():
                continue
            try:
                resp = provider.generate(messages, tools=tools, stream=stream,
                                         on_token=on_token, on_thinking=on_thinking)
            except ProviderError as exc:
                if not _is_key_error(exc):
                    raise
                last_exc = exc
                with self._lock:
                    self._cooling_until[idx] = self._clock() + self._cooldown_s
                # Position only — never the key value, never the raw error
                # (provider error bodies can echo request details).
                logger.warning(
                    "[pool] %s key %d of %d was rate-limited or rejected; "
                    "cooling it down for %.0fs and trying the next key",
                    provider.name, idx + 1, total, self._cooldown_s)
                continue
            with self._lock:
                self._cursor = idx
            return resp
        if last_exc is not None:
            raise last_exc
        raise ProviderError(
            f"No {self.name} API key is available. {self.unavailable_reason()}")

    def test_connection(self) -> bool:
        return any(p.is_available() and p.test_connection() for p in self._members)


class ProviderChain(Provider):
    """A primary provider plus ordered fallbacks.

    Implements the :class:`Provider` interface so the agent loop can treat a
    chain exactly like a single provider. On :class:`ProviderError` (or an
    unavailable provider) it advances to the next link.
    """

    name = "chain"
    # Member providers record their own usage; the chain must not count twice.
    _metered = False

    def __init__(self, providers: list[Provider]):
        if not providers:
            raise ValueError("ProviderChain needs at least one provider")
        self._providers = providers
        primary = providers[0]
        self.model = primary.model

    @property
    def active(self) -> Provider:
        return self._providers[0]

    # The agent's hard wall-clock ceiling (agent._generate_timeout) reads these;
    # a chain may try every link, so its budget covers all of them.
    @property
    def timeout_s(self) -> float:
        return float(sum(float(getattr(p, "timeout_s", 60.0) or 60.0) for p in self._providers))

    @property
    def max_retries(self) -> int:
        return max(int(getattr(p, "max_retries", 1) or 1) for p in self._providers)

    def is_available(self) -> bool:
        """A chain is usable when ANY link is. The base implementation reads
        ``self._api_key``, which a chain never has (it holds providers, not
        credentials) — inheriting it raised AttributeError on every caller."""
        return any(p.is_available() for p in self._providers)

    def unavailable_reason(self) -> str:
        if self.is_available():
            return ""
        return "; ".join(f"{p.name}: {p.unavailable_reason()}" for p in self._providers)

    def generate(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        stream: bool = False,
        on_token: Optional[TokenCallback] = None,
        on_thinking: Optional[ThinkingCallback] = None,
    ) -> LLMResponse:
        last_exc: Optional[Exception] = None
        any_available = False
        for provider in self._providers:
            if not provider.is_available():
                logger.info("[chain] skipping unavailable provider: %s (%s)",
                            provider.name, provider.unavailable_reason())
                continue
            any_available = True
            try:
                return provider.generate(messages, tools=tools, stream=stream,
                                         on_token=on_token, on_thinking=on_thinking)
            except ProviderError as exc:
                last_exc = exc
                logger.warning("[chain] %s failed, trying next: %s", provider.name, exc)
        if not any_available:
            reasons = "; ".join(f"{p.name}: {p.unavailable_reason()}" for p in self._providers)
            raise ProviderError(
                "No LLM provider is available. " + reasons + ". "
                "If you launched with the system Python, start with the project venv "
                "(.venv/bin/python -m namma_agent) so the provider SDK is installed.")
        # A rate-limited free tier is the most common reason the whole chain falls
        # over — surface it in plain language (the raw 429 JSON is opaque to a user)
        # so they know it's a quota, not a crash, and what to do about it.
        blob = str(last_exc).lower()
        if "429" in blob or "rate limit" in blob or "freeusagelimit" in blob or "quota" in blob:
            raise ProviderError(
                "Every configured model is rate-limited right now (free-tier usage "
                "limit). This isn't a bug in the assistant — the brain (the LLM) is "
                "temporarily refusing requests. Wait a minute and retry, or set a more "
                "reliable model in namma_agent/config.yaml (e.g. an Anthropic/OpenAI key). "
                f"[detail: {last_exc}]")
        raise ProviderError(f"All providers failed. Last error: {last_exc}")

    def test_connection(self) -> bool:
        return any(p.is_available() and p.test_connection() for p in self._providers)


def from_config(config: dict) -> Provider:
    """Build the active provider (single or chain) from the full config dict.

    ``config`` is expected to contain a ``provider`` block.
    """
    pcfg = config.get("provider") or config
    primary = build_provider(pcfg)
    fallbacks = [build_provider(fc) for fc in (pcfg.get("fallback") or [])]
    if not fallbacks:
        return primary
    return ProviderChain([primary, *fallbacks])


def _cli_test() -> int:  # pragma: no cover - manual smoke test
    """`python -m namma_agent.core.providers.registry --test` — verify configured providers."""
    from namma_agent.config import load_config

    config = load_config()
    provider = from_config(config)
    names = (
        [p.name for p in provider._providers]  # type: ignore[attr-defined]
        if isinstance(provider, ProviderChain)
        else [provider.name]
    )
    print(f"Configured provider(s): {names}")
    ok = provider.test_connection()
    print("Connection test:", "OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover
    import sys

    if "--test" in sys.argv:
        raise SystemExit(_cli_test())
    print("Usage: python -m namma_agent.core.providers.registry --test")
