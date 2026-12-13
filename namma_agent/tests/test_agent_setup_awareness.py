"""Phase 15.1 (BUG-24) — Agent mode knows about Setup mode.

Owner report, 2026-12-12: asked to set something up in Agent mode, the agent gave
wrong information and claimed changes it never made.
"""
from __future__ import annotations

import pytest

from namma_agent.core import reflexes
from namma_agent.core.agent import Agent
from namma_agent.core.memory import Database
from namma_agent.core.persona import load_persona
from namma_agent.core.providers.base import LLMResponse, Provider
from namma_agent.core.setup_tools import known_service, setup_brief
from namma_agent.core.tool_search import DEFAULT_CORE
from namma_agent.core.tools import ToolRegistry


class Scripted(Provider):
    name = "scripted"

    def __init__(self, responses):
        super().__init__(model="scripted")
        self._r = list(responses)
        self.seen = []

    def is_available(self):
        return True

    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        self.seen.append(list(messages))
        return self._r.pop(0)


class FakeService:
    def mcp_catalog(self):
        return {"presets": [{"id": "github", "title": "GitHub"}]}

    def setup_status(self, check_gws=False):
        return {"default_model": "gpt-5", "providers": [
            {"label": "OpenAI", "key_set": True, "needs_key": True},
            {"label": "Anthropic", "key_set": False, "needs_key": True}],
            "mcp_servers": [{"name": "github", "status": "connected"}],
            "integrations": [{"label": "Telegram", "state": "not set up"}]}


def _agent(responses, *, finder=True):
    reg = ToolRegistry()
    svc = FakeService()
    reg.setup_brief = lambda: setup_brief(svc)
    if finder:
        reg.setup_service_finder = lambda text: known_service(svc, text)
    prov = Scripted(responses)
    return Agent(prov, reg, Database(":memory:"), load_persona()), prov


def test_preamble_has_setup_guidance():
    prompt = load_persona().system_prompt()
    assert "SETUP QUESTIONS" in prompt and "Setup mode" in prompt
    assert "Never say you added, configured, connected or saved anything" in prompt


def test_agent_mode_prompt_carries_the_live_setup_status_without_secrets():
    agent, prov = _agent([LLMResponse(content="Your Telegram isn't set up yet.")])
    agent.process_turn("is my telegram connected?")
    system = prov.seen[0][0]["content"]
    assert "CURRENT SETUP" in system and "Telegram: not set up" in system
    assert "Anthropic (no key)" in system and "github (connected)" in system


def test_setup_tools_are_always_loaded():
    for name in ("setup_status", "setup_catalog", "request_secret", "verify_provider"):
        assert name in DEFAULT_CORE


@pytest.mark.parametrize("text,label", [
    ("set up Telegram", "Telegram"),
    ("connect the GitHub MCP server", "GitHub"),
    ("how do I set up a React app", None),
    ("add my Anthropic key", "Anthropic"),
    ("add an MCP server for Notion", "an MCP server"),
])
def test_switch_card_fires_only_for_known_services(text, label):
    svc = FakeService()
    card = reflexes.setup_switch_card(text, mode="agent", remote_channel=False,
                                      finder=lambda t: known_service(svc, t))
    got = (card or {}).get("service")
    assert (got is None) if label is None else got.startswith(label)


def test_switch_card_never_in_setup_mode_remote_channels_or_after_setup():
    svc = FakeService()
    finder = lambda t: known_service(svc, t)  # noqa: E731
    assert reflexes.setup_switch_card("set up Telegram", mode="setup", remote_channel=False,
                                      finder=finder) is None
    assert reflexes.setup_switch_card("set up Telegram", mode="agent", remote_channel=True,
                                      finder=finder) is None
    assert reflexes.setup_switch_card("set up Telegram", mode="agent", remote_channel=False,
                                      finder=finder, tools_used=["mcp_add_server"]) is None


def test_agent_turn_offers_the_setup_switch_card():
    agent, _ = _agent([LLMResponse(content="Setup mode can walk you through it.")])
    result = agent.process_turn("set up Telegram")
    assert "```setup-switch" in result.content and '"service": "Telegram"' in result.content


@pytest.mark.parametrize("answer,claims", [
    ("I've configured your Telegram bot.", True),
    ("Telegram is now connected!", True),
    ("I have saved the API key.", True),
    ("I can set up Telegram for you in Setup mode.", False),
    ("Your OpenAI key is configured.", False),
    ("I added a paragraph to the essay.", False),
])
def test_false_claim_detection(answer, claims):
    assert bool(reflexes.false_setup_claim(answer, [])) is claims


def test_a_claim_backed_by_a_setup_tool_is_fine():
    assert reflexes.false_setup_claim("I've added the GitHub MCP server.",
                                      ["mcp_add_server"]) is None


def test_an_invented_configuration_is_corrected_once():
    agent, prov = _agent([
        LLMResponse(content="Done! I've configured your Telegram bot token."),
        LLMResponse(content="I haven't changed anything yet. Switch to Setup mode to add the bot token."),
    ], finder=False)
    result = agent.process_turn("hook up my telegram bot please")
    assert "configured your Telegram" not in result.content
    assert "haven't changed anything" in result.content
    nudge = prov.seen[1][-1]["content"]
    assert "no setup tool ran" in nudge
    assert len(prov.seen) == 2


def test_the_claim_check_fires_only_once():
    agent, prov = _agent([
        LLMResponse(content="I've configured your Telegram bot."),
        LLMResponse(content="I've configured your Telegram bot."),
    ], finder=False)
    agent.process_turn("hook up my telegram bot")
    assert len(prov.seen) == 2


def test_one_secret_card_per_credential_per_turn():
    """Live gpt-4.1-mini (2026-12-13) called request_secret twice for the same token with
    different wording; the reply showed two secure fields for one key."""
    import json as _json

    from namma_agent.core.providers.base import ToolCall
    from namma_agent.core.tools import ToolResult

    def fake_secret(args):
        card = {"name": args["name"], "label": args.get("label", ""), "set": False}
        return ToolResult(ok=True, content="field shown",
                          data={"inline": "```secret\n" + _json.dumps(card) + "\n```",
                                "secret_request": args["name"]})

    agent, _ = _agent([
        LLMResponse(content="", tool_calls=[
            ToolCall(id="1", name="request_secret",
                     args={"name": "GITHUB_PERSONAL_ACCESS_TOKEN", "label": "GitHub token"}),
            ToolCall(id="2", name="request_secret",
                     args={"name": "GITHUB_PERSONAL_ACCESS_TOKEN", "label": "GitHub PAT"}),
            ToolCall(id="3", name="request_secret",
                     args={"name": "OPENAI_API_KEY", "label": "OpenAI key"})]),
        LLMResponse(content="Paste the token in the field above."),
    ])
    agent.registry.register("request_secret", "secure field",
                            {"type": "object", "properties": {"name": {"type": "string"}}},
                            fake_secret, category="setup")
    res = agent.process_turn("set up the GitHub MCP server", mode="agent")
    assert res.content.count("GITHUB_PERSONAL_ACCESS_TOKEN") == 1
    assert res.content.count("OPENAI_API_KEY") == 1


@pytest.mark.parametrize("answer, caught", [
    ("5. Share that token with me securely so I can configure the Telegram integration.", True),
    ("Paste your OpenAI API key here and I'll save it.", True),
    ("Send me the bot token in your next message.", True),
    ("Paste the token into the secure field above.", False),
    ("Switch to Setup mode and paste your key there.", False),
    ("Never share your token with anyone.", False),
    ("Create a bot with @BotFather to get a token.", False),
])
def test_asking_for_a_credential_in_chat_is_caught(answer, caught):
    assert bool(reflexes.secret_ask_in_chat(answer, [])) is caught


def test_a_secure_field_this_turn_makes_the_ask_fine():
    assert reflexes.secret_ask_in_chat("Paste your API key here.", ["request_secret"]) is None


def test_a_credential_asked_in_chat_is_corrected_once():
    agent, prov = _agent([
        LLMResponse(content="Create a bot with @BotFather. Then share that token with me so "
                            "I can set it up."),
        LLMResponse(content="Create a bot with @BotFather, then switch to Setup mode to add "
                            "the token."),
    ])
    events = []
    res = agent.process_turn("set up Telegram", mode="agent",
                             emit=lambda e, p: events.append((e, p)))
    assert "share that token with me" not in res.content
    assert any(e == "reflex" and p.get("name") == "secret_in_chat" for e, p in events)
    assert "request_secret" in prov.seen[-1][-1]["content"]
