"""Model prices → what a turn cost (Phase 15.4).

Prices are US dollars per million tokens for the four usage buckets the providers
report (see ``providers.base.USAGE_KEYS``): fresh input, output, cache reads and
cache writes.

Built-in prices cover only models whose rates were checked (Anthropic's published
list, cached 2026-11-03). Every other model — OpenAI, Gemini, OpenRouter, local —
gets its price from config, so a wrong guess never shows up as a real cost:

    pricing:
      gpt-5:            {input: 1.25, output: 10}
      "gemini-2.5-pro": {input: 1.25, output: 10, cache_read: 0.31}

Keys match a model id by substring, longest key first (so ``claude-opus-5-5`` beats
``claude-opus-5``). A missing ``cache_read`` defaults to 10% of input and a missing
``cache_write`` to 125% of input (the usual 5-minute cache rate). A model with no
price gives ``None`` — the UI then says the cost is unknown instead of showing $0.
Local models can be set to ``{input: 0, output: 0}`` to show a real $0.
"""
from __future__ import annotations

import threading
from typing import Optional

#: Anthropic first-party rates, $/MTok (cached 2026-11-03). ``cache_read`` is given
#: where it differs from 10% of input.
BUILTIN_PRICES: dict[str, dict] = {
    "claude-fable-5-2": {"input": 8.0, "output": 40.0, "cache_read": 0.20},
    "claude-mythos-5-2": {"input": 8.0, "output": 40.0, "cache_read": 0.20},
    "claude-fable-5-1": {"input": 10.0, "output": 50.0},
    "claude-mythos-5-1": {"input": 10.0, "output": 50.0},
    "claude-fable-5": {"input": 10.0, "output": 50.0},
    "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_read": 0.20},
    "claude-opus-5": {"input": 5.0, "output": 25.0},
    "claude-opus-4-8": {"input": 5.0, "output": 25.0},
    "claude-opus-4-7": {"input": 5.0, "output": 25.0},
    "claude-opus-4-6": {"input": 5.0, "output": 25.0},
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.10},
    "claude-sonnet-5": {"input": 2.0, "output": 10.0},
    "claude-sonnet-4-6": {"input": 3.0, "output": 15.0},
    # Haiku 5.5 bills prompts over 100K tokens at the higher rate.
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50,
                         "long_prompt": 100_000, "long_input": 0.50, "long_output": 2.50},
    "claude-haiku-4-5": {"input": 1.0, "output": 5.0},
}

_lock = threading.Lock()
_overrides: dict[str, dict] = {}


def set_overrides(prices: Optional[dict]) -> None:
    """Install the config ``pricing:`` table (replaces any earlier one)."""
    clean: dict[str, dict] = {}
    for key, val in (prices or {}).items():
        if not isinstance(val, dict) or not str(key).strip():
            continue
        try:
            entry = {k: float(v) for k, v in val.items()
                     if k in ("input", "output", "cache_read", "cache_write",
                              "long_prompt", "long_input", "long_output")}
        except (TypeError, ValueError):
            continue
        if "input" in entry and "output" in entry:
            clean[str(key).strip().lower()] = entry
    with _lock:
        _overrides.clear()
        _overrides.update(clean)


def overrides() -> dict:
    """The config ``pricing:`` table as installed (a copy)."""
    with _lock:
        return {k: dict(v) for k, v in _overrides.items()}


def clean_table(prices: Optional[dict]) -> dict:
    """Validate a ``pricing:`` table from the Settings editor: entries need both
    ``input`` and ``output``; numbers must be zero or more."""
    out: dict[str, dict] = {}
    for key, val in (prices or {}).items():
        name = str(key or "").strip()
        if not name or not isinstance(val, dict):
            continue
        entry = {}
        for k in ("input", "output", "cache_read", "cache_write"):
            v = val.get(k)
            if v in (None, ""):
                continue
            try:
                f = float(v)
            except (TypeError, ValueError):
                raise ValueError(f"{name}: {k} must be a number") from None
            if f < 0:
                raise ValueError(f"{name}: {k} cannot be negative")
            entry[k] = f
        if "input" not in entry or "output" not in entry:
            raise ValueError(f"{name}: input and output prices are both needed")
        out[name] = entry
    return out


def price_for(model: str) -> Optional[dict]:
    """The price entry for ``model`` (config first, then built-in), or ``None``."""
    m = str(model or "").lower()
    if not m:
        return None
    with _lock:
        tables = (dict(_overrides), BUILTIN_PRICES)
    for table in tables:
        for key in sorted(table, key=len, reverse=True):
            if key in m:
                return table[key]
    return None


def cost_usd(model: str, usage: Optional[dict]) -> Optional[float]:
    """Dollar cost of ONE model call's usage, or ``None`` when the model has no price."""
    price = price_for(model)
    if price is None:
        return None
    u = usage or {}
    fresh = int(u.get("input_tokens") or 0)
    out = int(u.get("output_tokens") or 0)
    read = int(u.get("cache_read_tokens") or 0)
    write = int(u.get("cache_write_tokens") or 0)
    p_in, p_out = price["input"], price["output"]
    long_at = price.get("long_prompt")
    if long_at and fresh + read + write > long_at:
        p_in = price.get("long_input", p_in)
        p_out = price.get("long_output", p_out)
    p_read = price.get("cache_read", p_in * 0.1)
    p_write = price.get("cache_write", p_in * 1.25)
    return (fresh * p_in + out * p_out + read * p_read + write * p_write) / 1_000_000
