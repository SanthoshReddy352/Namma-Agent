"""Phase 20.2: every proactive source goes through ``attention.submit()`` — routines,
watchers, reminders and Learning Room nudges — and a reminder the user set always
goes out now, outside the budget."""
from __future__ import annotations

from namma_agent.core.attention import Candidate
from namma_agent.core.memory import Database


def _svc(tmp_path, **cfg):
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_server import ScriptedProvider

    config = {"persona": "core", "conversation": {},
              "routines": {"store_path": str(tmp_path / "routines.json")},
              "watchers": {"store_path": str(tmp_path / "watchers.json")},
              "proactivity": {"quiet_hours": {"start": "00:00", "end": "00:00"}}, **cfg}
    svc = NammaAgentService(config=config, provider=ScriptedProvider([]),
                            registry=ToolRegistry(), db=Database(":memory:"))
    submitted, sent = [], []
    real_submit = svc.attention.submit

    def spy(cand: Candidate):
        submitted.append(cand)
        return real_submit(cand)
    svc.attention.submit = spy
    real_deliver = svc.attention._deliver

    def deliver(cand):
        if cand.source == "reminder":
            return real_deliver(cand)                   # voice path, exercised for real
        sent.append((cand.icon, cand.title))
        return [{"channel": "desktop", "ok": True, "error": ""}]
    svc.attention._deliver = deliver
    svc._attention_context = lambda: {}
    svc.attention._context = lambda: {}
    return svc, submitted, sent


def test_routines_and_watchers_are_scored_not_sent_directly(tmp_path):
    svc, submitted, sent = _svc(tmp_path)
    out = svc._deliver_routine("Morning news", "headlines")
    assert out[0]["channel"] == "desktop" and sent == [("📋", "Morning news")]
    svc._deliver_watcher("Price drop", "₹1,999 now")
    assert [(c.source, c.category) for c in submitted] == [("routine", "routine"),
                                                          ("watcher", "watcher")]
    rows = svc.db.list_nudges()
    assert {r["source"] for r in rows} == {"routine", "watcher"}
    assert all(r["why"] for r in rows)


def test_a_held_routine_isnt_reported_as_a_failed_delivery(tmp_path):
    from namma_agent.core.automation_runs import delivery_failed_everywhere

    svc, _, sent = _svc(tmp_path, proactivity={"daily_budget": 0,
                                               "quiet_hours": {"start": "00:00", "end": "00:00"}})
    out = svc._deliver_routine("Morning news", "headlines")
    assert not sent and out[0]["channel"] == "brief"
    assert not delivery_failed_everywhere(out)


def test_learning_nudges_go_through_the_budget(tmp_path):
    svc, submitted, sent = _svc(tmp_path)
    # Not urgent (0.4 × 0.7 × 0.9 = 0.25 < 0.30): held for the brief, and the nudger
    # still counts it as handled so it doesn't ask again tomorrow.
    assert svc._submit_learning_nudge("It's been a while since Neural networks") is True
    assert submitted[-1].category == "learning" and not sent
    assert svc.db.list_nudges(limit=1)[0]["status"] == "batched"


def test_reminders_bypass_the_budget(tmp_path):
    svc, submitted, _ = _svc(tmp_path, proactivity={"daily_budget": 0,
                                                    "quiet_hours": {"start": "00:00", "end": "23:59"}})
    svc._speak = lambda text: None
    runner = svc._build_reminder_runner()
    out = runner._on_fire({"text": "call amma"})
    assert submitted[-1].explicit and submitted[-1].source == "reminder"
    assert out[0]["channel"] == "voice" and out[0]["ok"]
    assert svc.db.list_nudges(limit=1)[0]["decision"] == "explicit"
