"""Credential pools (issue #26): several API keys for one provider.

A rate-limited or rejected key cools down and the same turn retries with the
next key. Single-key setups behave exactly as before, and key values never
reach the logs. All offline — fake providers, no real keys.
"""
from __future__ import annotations

import logging

import pytest

from namma_agent.core.providers import (
    CredentialPool,
    LLMResponse,
    OpenAIProvider,
    Provider,
    ProviderError,
    build_provider,
)

KEY_1 = "sk-test-key-one-1111"
KEY_2 = "sk-test-key-two-2222"
KEY_3 = "sk-test-key-three-3333"


class KeyedFake(Provider):
    """A provider that fails for specific keys, succeeds for the rest."""

    name = "fake"

    def __init__(self, *, fail_with=None, **kw):
        super().__init__(model=kw.pop("model", "fake-model"), **kw)
        self._fail_with = fail_with  # error message, or None to succeed
        self.calls = 0

    def is_available(self) -> bool:
        return bool(self._api_key)

    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        self.calls += 1
        if self._fail_with:
            raise ProviderError(self._fail_with)
        return LLMResponse(content=f"ok from {self._api_key[-4:]}",
                           provider=self.name, model=self.model)


def _pool(*fakes, **kw):
    return CredentialPool(list(fakes), **kw)


# --------------------------------------------------------------------------
# Rotation
# --------------------------------------------------------------------------

def test_rate_limited_key_falls_over_to_next_key_same_turn():
    limited = KeyedFake(api_key=KEY_1, fail_with="Error code: 429 - rate limit exceeded")
    good = KeyedFake(api_key=KEY_2)
    pool = _pool(limited, good)
    resp = pool.generate([{"role": "user", "content": "hi"}])
    assert resp.content == "ok from 2222"
    assert limited.calls == 1 and good.calls == 1
    # The pool sticks with the key that worked: no second hit on the 429 key.
    pool.generate([{"role": "user", "content": "again"}])
    assert limited.calls == 1 and good.calls == 2


def test_auth_error_also_rotates():
    rejected = KeyedFake(api_key=KEY_1, fail_with="401 Unauthorized: invalid api key")
    good = KeyedFake(api_key=KEY_2)
    resp = _pool(rejected, good).generate([{"role": "user", "content": "hi"}])
    assert resp.content == "ok from 2222"


def test_non_key_error_does_not_burn_other_keys():
    bad_request = KeyedFake(api_key=KEY_1, fail_with="400 invalid request: bad tool schema")
    good = KeyedFake(api_key=KEY_2)
    with pytest.raises(ProviderError, match="400"):
        _pool(bad_request, good).generate([{"role": "user", "content": "hi"}])
    assert good.calls == 0


def test_all_keys_exhausted_surfaces_the_error():
    first = KeyedFake(api_key=KEY_1, fail_with="429 quota exceeded for key one")
    second = KeyedFake(api_key=KEY_2, fail_with="429 quota exceeded for key two")
    with pytest.raises(ProviderError, match="key two"):
        _pool(first, second).generate([{"role": "user", "content": "hi"}])
    assert first.calls == 1 and second.calls == 1


def test_cooled_down_key_is_tried_again_after_cooldown():
    now = [1000.0]
    limited = KeyedFake(api_key=KEY_1, fail_with="429 rate limit")
    good = KeyedFake(api_key=KEY_2)
    pool = _pool(limited, good, cooldown_s=60.0, clock=lambda: now[0])
    pool.generate([{"role": "user", "content": "hi"}])
    assert limited.calls == 1
    # Still cooling down and the cursor sits on the good key.
    pool.generate([{"role": "user", "content": "hi"}])
    assert limited.calls == 1
    # After the cooldown the first key is eligible again; make the good key
    # fail so the pool wraps back around to it.
    now[0] += 61.0
    good._fail_with = "429 rate limit"
    limited._fail_with = None
    resp = pool.generate([{"role": "user", "content": "hi"}])
    assert resp.content == "ok from 1111"
    assert limited.calls == 2


def test_no_key_value_reaches_the_logs(caplog):
    limited = KeyedFake(api_key=KEY_1, fail_with=f"429 for key {KEY_1}")
    good = KeyedFake(api_key=KEY_2)
    with caplog.at_level(logging.WARNING, logger="namma_agent"):
        _pool(limited, good).generate([{"role": "user", "content": "hi"}])
    assert KEY_1 not in caplog.text
    assert KEY_2 not in caplog.text
    assert "key 1 of 2" in caplog.text


# --------------------------------------------------------------------------
# Registry construction
# --------------------------------------------------------------------------

def test_single_key_env_builds_plain_provider(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY_1)
    monkeypatch.delenv("OPENAI_API_KEY_2", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY_3", raising=False)
    p = build_provider({"type": "openai", "model": "m"})
    assert isinstance(p, OpenAIProvider)
    assert not isinstance(p, CredentialPool)
    assert p._api_key == KEY_1


def test_numbered_env_keys_build_a_pool(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY_1)
    monkeypatch.setenv("OPENAI_API_KEY_2", KEY_2)
    monkeypatch.setenv("OPENAI_API_KEY_3", KEY_3)
    p = build_provider({"type": "openai", "model": "m"})
    assert isinstance(p, CredentialPool)
    assert [m._api_key for m in p._members] == [KEY_1, KEY_2, KEY_3]
    assert p.is_available()


def test_comma_separated_env_value_builds_a_pool(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", f"{KEY_1}, {KEY_2}")
    monkeypatch.delenv("OPENAI_API_KEY_2", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY_3", raising=False)
    p = build_provider({"type": "openai", "model": "m"})
    assert isinstance(p, CredentialPool)
    assert [m._api_key for m in p._members] == [KEY_1, KEY_2]


def test_api_keys_config_list_builds_a_pool(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    p = build_provider({"type": "openai", "model": "m", "api_keys": [KEY_1, KEY_2]})
    assert isinstance(p, CredentialPool)
    assert [m._api_key for m in p._members] == [KEY_1, KEY_2]


def test_only_second_env_key_set_still_works(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY_2", KEY_2)
    monkeypatch.delenv("OPENAI_API_KEY_3", raising=False)
    p = build_provider({"type": "openai", "model": "m"})
    assert not isinstance(p, CredentialPool)
    assert p._api_key == KEY_2


def test_duplicate_keys_are_deduplicated(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY_1)
    monkeypatch.setenv("OPENAI_API_KEY_2", KEY_1)
    monkeypatch.delenv("OPENAI_API_KEY_3", raising=False)
    p = build_provider({"type": "openai", "model": "m"})
    assert not isinstance(p, CredentialPool)


def test_context_length_400_does_not_burn_other_keys():
    # "140129" contains "401" but is not a 401: whole-number matching only.
    overflow = KeyedFake(
        api_key=KEY_1,
        fail_with="openai failed after 3 attempts: Error code: 400 - "
                  "your messages resulted in 140129 tokens.")
    good = KeyedFake(api_key=KEY_2)
    with pytest.raises(ProviderError, match="140129"):
        _pool(overflow, good).generate([{"role": "user", "content": "hi"}])
    assert good.calls == 0


def test_schema_error_mentioning_authentication_does_not_rotate():
    schema = KeyedFake(
        api_key=KEY_1,
        fail_with="Error code: 400 - Invalid schema for function "
                  "'web_search': 'authentication' is not a valid property")
    good = KeyedFake(api_key=KEY_2)
    with pytest.raises(ProviderError, match="400"):
        _pool(schema, good).generate([{"role": "user", "content": "hi"}])
    assert good.calls == 0


def test_pool_is_one_provider_with_a_key_count():
    # service.info() lists a chain via _providers; a pool must not show
    # up there as duplicate entries.
    pool = _pool(KeyedFake(api_key=KEY_1), KeyedFake(api_key=KEY_2))
    assert not hasattr(pool, "_providers")
    assert pool.key_count == 2


def test_pool_members_try_once(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY_1)
    monkeypatch.setenv("OPENAI_API_KEY_2", KEY_2)
    monkeypatch.delenv("OPENAI_API_KEY_3", raising=False)
    p = build_provider({"type": "openai", "model": "m", "max_retries": 3})
    assert isinstance(p, CredentialPool)
    assert [m.max_retries for m in p._members] == [1, 1]
