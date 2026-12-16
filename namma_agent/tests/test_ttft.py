"""Phase 15.5 (BUG-28) — time to first token is measured from when the prompt
arrived to the first token the MODEL produced.

Owner report, 2026-12-12: TTFT "is not proper". The clock started inside the agent
loop (missing queueing and setup), and any text the app wrote itself — a setup
card, a planner fence — stopped it before the model had said anything.
"""
from __future__ import annotations

import time

from namma_agent.core.agent import Agent
from namma_agent.core.memory import Database
from namma_agent.core.persona import load_persona
from namma_agent.core.providers.base import LLMResponse, Provider

# Windows clocks tick every ~16 ms, so a measured wait can read just under what was slept.
TICK = 0.02


class SlowStreamer(Provider):
    """Waits ``delay`` seconds, then streams its answer."""

    name = "slow"

    def __init__(self, text="Hello there", delay=0.05, stream_tokens=True, usage=None):
        super().__init__(model="claude-sonnet-5-5")
        self.text, self.delay, self.stream_tokens = text, delay, stream_tokens
        self.usage = usage if usage is not None else {"input_tokens": 10, "output_tokens": 3}

    def is_available(self):
        return True

    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        time.sleep(self.delay)
        if stream and on_token and self.stream_tokens:
            on_token(self.text)
        return LLMResponse(content=self.text, usage=dict(self.usage))


def _agent(provider):
    return Agent(provider, __import__("namma_agent.core.tools", fromlist=["ToolRegistry"])
                 .ToolRegistry(), Database(":memory:"), load_persona())


def test_ttft_counts_time_before_the_turn_started():
    agent = _agent(SlowStreamer(delay=0.02))
    received = time.monotonic() - 0.5       # the prompt waited half a second in a queue
    result = agent.process_turn("hi", on_token=lambda t: None, started_at=received)
    assert result.ttft is not None and result.ttft >= 0.5 - TICK


def test_ttft_is_the_models_first_token_not_app_text():
    """A tool's image is pasted into the stream by the app before the model has
    written a word; that must not stop the clock."""
    from namma_agent.core.providers.base import ToolCall
    from namma_agent.core.tools import ToolRegistry, ToolResult

    class TwoStep(Provider):
        name = "two"

        def __init__(self):
            super().__init__(model="claude-sonnet-5-5")
            self.n = 0

        def is_available(self):
            return True

        def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
            self.n += 1
            if self.n == 1:
                return LLMResponse(content="", usage={"input_tokens": 5, "output_tokens": 1},
                                   tool_calls=[ToolCall(id="i", name="make_image", args={})])
            time.sleep(0.4)
            if stream and on_token:
                on_token("Here it is.")
            return LLMResponse(content="Here it is.", usage={"input_tokens": 5, "output_tokens": 3})

    reg = ToolRegistry()
    reg.register("make_image", "draw", {"type": "object", "properties": {}},
                 lambda a: ToolResult(ok=True, content="![chart](/api/media/c.png)",
                                      data={"url": "/api/media/c.png"}))
    seen = []
    agent = Agent(TwoStep(), reg, Database(":memory:"), load_persona())
    t0 = time.monotonic()
    result = agent.process_turn("draw it", on_token=lambda t: seen.append(
        (time.monotonic() - t0, t)), started_at=t0)
    media_at = next((at for at, t in seen if "/api/media/" in t), None)
    # Wide margins: Windows timers can be ~16 ms coarse (this flaked once at 0.2 s).
    assert media_at is not None and media_at < 0.2      # the app's text came first
    assert result.ttft >= 0.3 - TICK                           # ...but TTFT waited for the model


def test_future_or_missing_start_falls_back_to_now():
    agent = _agent(SlowStreamer(delay=0.01))
    result = agent.process_turn("hi", on_token=lambda t: None,
                                started_at=time.monotonic() + 100)
    assert result.ttft is not None and 0 <= result.ttft < 5


def test_non_streaming_model_uses_first_visible_text():
    agent = _agent(SlowStreamer(delay=0.05, stream_tokens=False))
    result = agent.process_turn("hi", on_token=lambda t: None)
    # No streamed delta: the first visible text of the answer is used instead.
    assert result.ttft is not None and result.ttft >= 0.05 - TICK


def test_ttft_saved_with_the_reply():
    agent = _agent(SlowStreamer(delay=0.01))
    result = agent.process_turn("hi", on_token=lambda t: None)
    meta = agent.db.session_turns(result.session_id)[-1]["meta"]
    assert meta["ttft"] == result.ttft


# -- the breakdown and the browser's own measure (2026-12-13) ------------------

class ThinkThenAnswer(SlowStreamer):
    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        if on_thinking:
            on_thinking("hmm")
        time.sleep(self.delay)
        if stream and on_token:
            on_token(self.text)
        return LLMResponse(content=self.text, usage=dict(self.usage))


def test_breakdown_splits_queue_preparation_and_model():
    agent = _agent(SlowStreamer(delay=0.2))
    received = time.monotonic() - 0.4        # waited behind an earlier turn
    result = agent.process_turn("hi", on_token=lambda t: None, started_at=received)
    t = result.stats["timing"]
    assert t["queue"] >= 0.4 - TICK
    assert t["model"] >= 0.2 - TICK
    assert t["prep"] >= 0
    assert abs(t["queue"] + t["prep"] + t["model"] - result.ttft) < 0.01


def test_first_token_event_is_sent_once_at_the_models_first_text():
    events = []
    agent = _agent(SlowStreamer(text="Hello there", delay=0.01))
    agent.process_turn("hi", on_token=lambda t: None, emit=lambda e, p: events.append(e))
    assert events.count("first_token") == 1
    assert events.index("first_token") < events.index("turn_result") if "turn_result" in events \
        else True


def test_no_first_token_event_without_model_text():
    events = []
    agent = _agent(SlowStreamer(text="Hi", delay=0.01, stream_tokens=False))
    agent.process_turn("hi", on_token=lambda t: None, emit=lambda e, p: events.append(e))
    assert "first_token" not in events


def test_breakdown_notes_when_thinking_started():
    agent = _agent(ThinkThenAnswer(delay=0.1))
    result = agent.process_turn("hi", on_token=lambda t: None)
    t = result.stats["timing"]
    assert 0 <= t["thinking_at"] < result.ttft


def test_an_approval_wait_is_its_own_part_of_the_breakdown():
    """Live check: an approval card waited ~50 s for a click and it all showed as
    model time. The wait is split out and left out of the headline (owner
    decision D-8); the other parts add up to it, and the browser is told how
    long the wait was so its own measure leaves it out too."""
    from namma_agent.core.providers.base import ToolCall
    from namma_agent.core.tools import ToolRegistry

    class AskThenAnswer(Provider):
        name = "ask"

        def __init__(self):
            super().__init__(model="m")
            self.n = 0

        def is_available(self):
            return True

        def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
            self.n += 1
            if self.n == 1:
                return LLMResponse(content="", tool_calls=[ToolCall(id="a", name="wipe", args={})])
            if on_token:
                on_token("Done.")
            return LLMResponse(content="Done.")

    reg = ToolRegistry()
    reg.register("wipe", "Delete things.", {"type": "object", "properties": {}},
                 lambda a: "wiped", destructive=True)
    agent = Agent(AskThenAnswer(), reg, Database(":memory:"), load_persona())

    def approve(name, args):
        time.sleep(0.3)
        return False

    events = []
    result = agent.process_turn("clean up", on_token=lambda t: None, approval=approve,
                                emit=lambda e, p: events.append((e, p)))
    t = result.stats["timing"]
    assert t["approval"] >= 0.3 - TICK
    assert t["model"] < 0.2
    assert result.ttft < 0.2
    assert abs(t["queue"] + t["prep"] + t["model"] - result.ttft) < 0.01
    first = [p for e, p in events if e == "first_token"]
    assert len(first) == 1 and first[0]["approval"] >= 0.3 - TICK


def test_an_approval_the_setup_planner_raises_is_not_preparation_time(monkeypatch):
    """Live check: "set up the GitHub MCP server" — the setup planner asked to run
    mcp_add_server before the first model call, and the click wait (57.7 s) showed
    as preparation."""
    from namma_agent.core import setup_tree

    def planner(*, approval, **_kw):
        approval("mcp_add_server", {"name": "github"})
        return None
    monkeypatch.setattr(setup_tree, "plan_turn", planner)
    agent = _agent(SlowStreamer(delay=0.05))

    def approve(name, args):
        time.sleep(0.3)
        return False

    result = agent.process_turn("set up the github mcp server", on_token=lambda t: None,
                                approval=approve)
    t = result.stats["timing"]
    assert t["approval"] >= 0.3 - TICK and t["prep"] < 0.2
    assert result.ttft < 0.3
    assert abs(t["queue"] + t["prep"] + t["model"] - result.ttft) < 0.01
