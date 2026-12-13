"""Phase 20.1: the attention budget — scoring, the daily budget, batching, quiet
hours, meetings/focus, repeats, and the deterministic per-category learning."""
from __future__ import annotations

from datetime import datetime

import pytest

from namma_agent.core.attention import Attention, Candidate, in_quiet_hours, weight_from
from namma_agent.core.memory import Database


def _at(h, m=0):
    return datetime(2026, 12, 14, h, m).astimezone().timestamp()


def _att(cfg=None, hour=12, ctx=None):
    db = Database(":memory:")
    sent = []
    clock = {"t": _at(hour)}
    att = Attention(db, lambda c: sent.append(c) or [{"channel": "telegram", "ok": True, "error": ""}],
                    lambda: {"proactivity": cfg or {}}, context=(lambda: ctx or {}),
                    clock=lambda: clock["t"])
    return att, db, sent, clock


def _c(**kw):
    base = dict(source="watcher", category="watcher", title="t", body="b",
                urgency=0.8, relevance=0.9, confidence=0.9)
    return Candidate(**{**base, **kw})


def test_a_strong_candidate_goes_now_with_its_maths_in_why():
    att, db, sent, _ = _att()
    out = att.submit(_c(why="Watcher “Price drop” fired"))
    assert out["decision"] == "now" and len(sent) == 1
    assert "Watcher “Price drop” fired" in out["why"] and "urgency 0.80" in out["why"]
    assert "1 of 6 today" in out["why"]
    assert db.get_nudge(out["id"])["status"] == "delivered"


def test_a_weak_candidate_is_batched_and_a_tiny_one_dropped():
    att, db, sent, _ = _att()
    held = att.submit(_c(urgency=0.3, relevance=0.6))          # 0.16: below now, above batch
    gone = att.submit(_c(urgency=0.05, relevance=0.5))
    assert (held["decision"], gone["decision"]) == ("batch", "drop") and not sent
    assert held["delivery"][0]["channel"] == "brief" and held["delivery"][0]["ok"]
    assert [n["id"] for n in att.pending_batch()] == [held["id"]]


def test_the_daily_budget_holds_the_rest():
    att, db, sent, _ = _att({"daily_budget": 2})
    decisions = [att.submit(_c(title=f"n{i}"))["decision"] for i in range(4)]
    assert decisions == ["now", "now", "batch", "batch"] and len(sent) == 2
    assert "daily budget used (2 of 2)" in db.list_nudges(limit=1)[0]["why"]


def test_explicit_reminders_bypass_the_budget_and_quiet_hours():
    att, db, sent, _ = _att({"daily_budget": 0}, hour=23)
    out = att.submit(_c(source="reminder", category="reminder", explicit=True, why="Reminder you set"))
    assert out["decision"] == "explicit" and len(sent) == 1
    assert att.pushes_today() == 0


def test_quiet_hours_hold_until_the_brief():
    att, _, sent, clock = _att(hour=23)
    assert att.submit(_c())["decision"] == "batch" and not sent
    clock["t"] = _at(6, 59)
    assert att.submit(_c(title="x"))["decision"] == "batch"
    clock["t"] = _at(7, 0)
    assert att.submit(_c(title="y"))["decision"] == "now"


def test_quiet_hours_window():
    q = {"start": "22:00", "end": "07:00"}
    assert in_quiet_hours(datetime(2026, 1, 1, 23), q) and in_quiet_hours(datetime(2026, 1, 1, 3), q)
    assert not in_quiet_hours(datetime(2026, 1, 1, 12), q)
    assert in_quiet_hours(datetime(2026, 1, 1, 13), {"start": "13:00", "end": "14:00"})


def test_a_meeting_or_focus_defers_instead_of_dropping():
    att, _, sent, _ = _att(ctx={"in_meeting": True})
    out = att.submit(_c())
    assert out["decision"] == "batch" and "you're in a meeting" in out["why"] and not sent
    att2, _, sent2, _ = _att()
    att2.set_focus(True)
    assert att2.submit(_c())["decision"] == "batch" and not sent2
    att2.set_focus(False)
    assert att2.submit(_c(title="later"))["decision"] == "now"


def test_repeats_within_a_day_are_dropped():
    att, _, sent, _ = _att()
    assert att.submit(_c(dedupe="price:42"))["decision"] == "now"
    assert att.submit(_c(dedupe="price:42"))["decision"] == "drop" and len(sent) == 1


def test_feedback_moves_the_category_weight_deterministically():
    assert weight_from({}) == 1.0
    assert weight_from({"acted": 3}) == pytest.approx(1.6)
    assert weight_from({"not_useful": 4}) == 0.2
    att, db, sent, _ = _att()
    nid = att.submit(_c(category="learning"))["id"]
    out = att.feedback(nid, "not_useful")
    assert out["weight"] == pytest.approx(0.5)
    # Then the same candidate is held, and its "why" says it was dismissed today.
    later = att.submit(_c(category="learning", title="again"))
    assert later["decision"] == "batch" and "dismissed 1" in later["why"]
    db.reset_weights()
    assert att.weight("learning") == 1.0


def test_manual_weights_multiply_and_budgeting_can_be_turned_off():
    att, _, _, _ = _att({"weights": {"watcher": 0.1}})
    assert att.submit(_c())["decision"] == "drop"
    att2, _, sent, _ = _att({"enabled": False, "daily_budget": 0})
    assert att2.submit(_c(urgency=0.01))["decision"] == "now" and sent


def test_fold_takes_the_held_nudges_once():
    att, db, _, _ = _att({"daily_budget": 0})
    ids = [att.submit(_c(title=f"h{i}"))["id"] for i in range(3)]
    folded = att.fold_batch()
    assert [f["id"] for f in folded] == ids and att.pending_batch() == []
    assert {db.get_nudge(i)["status"] for i in ids} == {"folded"}


def test_a_failed_delivery_is_logged_not_raised():
    db = Database(":memory:")

    def boom(c):
        raise RuntimeError("no channel")
    att = Attention(db, boom, lambda: {}, clock=lambda: _at(12))
    out = att.submit(_c())
    assert out["decision"] == "now" and db.get_nudge(out["id"])["status"] == "failed"
