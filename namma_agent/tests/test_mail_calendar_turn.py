"""Owner report 2026-12-13: "Summarize my mails / what was on my calendar last week"
took 9 minutes, named a calendar event, place and times that weren't on the
calendar, and the follow-up hung. Causes: a 32k context guess for Mistral Large
(results cleared mid-turn, then made up), CSS-and-padding mail bodies, raw API
JSON, a slow one-by-one mail list, a setup note that hid the Google connector, and
an unbounded history summary."""
from __future__ import annotations

import time

from namma_agent.core import context_budget as cb
from namma_agent.core.connectors.google import clean_text, html_to_text
from namma_agent.core.connectors.toolkit import slim
from namma_agent.core.setup_tools import setup_brief


class _P:
    context_window = 0

    def __init__(self, model):
        self.model = model


def test_current_open_models_get_their_real_context_window():
    assert cb.context_window(_P("mistralai/mistral-large-4-1t-a52b")) == 128_000
    assert cb.context_window(_P("qwen/qwen3.8-27b")) == 128_000
    assert cb.context_window(_P("meta/llama-3.3-70b-instruct")) == 128_000
    assert cb.context_window(_P("openai/gpt-oss-120b")) == 128_000
    assert cb.context_window(_P("mistralai/mistral-7b-instruct")) == 32_768
    assert cb.context_window(_P("mixtral-8x7b")) == 32_768


def test_cleared_results_tell_the_model_not_to_fill_them_in():
    assert "Do NOT quote" in cb.CLEARED and "call the tool again" in cb.CLEARED


def test_newsletter_padding_and_css_are_removed():
    raw = ("G.santhosh, apply for free\r\n" + "&nbsp;&zwnj;" * 200 + "\r\n"
           "p, span {\r\n font-size: 13px;\r\n font-family: 'Segoe UI';\r\n}\r\n"
           "Mariox Software: Full Stack internship\r\n"
           "<https://github.com/notifications/unsubscribe-auth/" + "A" * 200 + ">")
    out = clean_text(raw)
    assert "&nbsp;" not in out and "\u200c" not in out and "font-size" not in out
    assert "Mariox Software: Full Stack internship" in out
    assert "<github.com link>" in out and len(out) < 200


def test_html_only_mail_loses_style_blocks_and_comments():
    html = ("<html><head><style>p{color:red}</style></head><body><!--[if mso]>x<![endif]-->"
            "<p>Your application was received.</p><br><p>Thanks</p></body></html>")
    out = clean_text(html_to_text(html))
    assert [ln for ln in out.splitlines() if ln] == ["Your application was received.", "Thanks"]


def test_connector_json_drops_bookkeeping_but_keeps_the_event():
    events = {"kind": "calendar#events", "etag": "x", "summary": "me", "items": [
        {"kind": "calendar#event", "etag": "y", "iCalUID": "z", "htmlLink": "https://g.co/x",
         "creator": {"email": "me@example.com", "self": True},
         "organizer": {"email": "me@example.com", "self": True},
         "reminders": {"useDefault": True}, "summary": "Movie night",
         "location": "Cinema 1", "start": {"dateTime": "2026-12-03T22:15:00+05:30"},
         "attendees": []}]}
    item = slim(events)["items"][0]
    assert item == {"summary": "Movie night", "location": "Cinema 1",
                    "start": {"dateTime": "2026-12-03T22:15:00+05:30"}}


class _Svc:
    def setup_status(self, check_gws=False):
        return {"default_model": "m", "providers": [], "mcp_servers": [],
                "integrations": [{"id": "google", "state": "unchecked"},
                                 {"id": "mail", "label": "Email (IMAP/SMTP)", "state": "not_configured"}],
                "connectors": [{"id": "google", "title": "Google", "read": True, "write": False,
                                "accounts": [{"id": "a"}]}]}


def test_setup_note_shows_the_signed_in_google_connector():
    brief = setup_brief(_Svc())
    assert "Connectors signed in" in brief and "Google (1 account; read on, write off)" in brief
    assert "gmail_list" in brief
    assert "google: unchecked" not in brief           # the gws fallback isn't shown then
    assert "Email (IMAP/SMTP): not_configured" in brief


def test_a_slow_history_summary_doesnt_stall_the_turn(monkeypatch):
    from namma_agent.core import agent as agent_mod
    from namma_agent.core.agent import Agent
    from namma_agent.core.memory import Database
    from namma_agent.core.persona import load_persona
    from namma_agent.core.providers.base import LLMResponse, Provider
    from namma_agent.core.tools import ToolRegistry

    class Slow(Provider):
        name = "slow"
        context_window = 1000

        def __init__(self):
            super().__init__(model="slow")

        def is_available(self):
            return True

        def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
            time.sleep(3)
            return LLMResponse(content="summary")

    monkeypatch.setattr(agent_mod, "_COMPACTION_TIMEOUT_S", 0.3)
    prov = Slow()
    agent = Agent(prov, ToolRegistry(), Database(":memory:"), load_persona())
    agent.context_fraction = 0.6
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "x" * 4000},
            {"role": "assistant", "content": "y" * 4000}, {"role": "user", "content": "now"}]
    t0 = time.monotonic()
    out, end = agent._fit_context(msgs, 3, prov, [], lambda *a: None, "s1")
    assert time.monotonic() - t0 < 2.0
    assert out is msgs and end == 3                    # went on without the summary
