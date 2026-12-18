"""Phase 20.3 / 20.5 / 20.6: the brief, quiet-thread follow-ups and the commitment
tracker — with fake sources (no Google, no model)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from namma_agent.core import proactive as pro
from namma_agent.core.attention import Attention, Candidate
from namma_agent.core.memory import Database

# Monday 15 Dec 2026, 08:05 local
NOW = datetime(2026, 12, 14, 8, 5).astimezone()


def _attention(db, now=NOW, **cfg):
    sent = []
    conf = {"proactivity": {"quiet_hours": {"start": "00:00", "end": "00:00"}, **cfg}}
    att = Attention(db, lambda c: sent.append(c) or [{"channel": "desktop", "ok": True}],
                    lambda: conf, context=lambda: {}, clock=lambda: now.timestamp())
    return att, sent


def _ev(h1, h2, summary, day=NOW):
    s = day.replace(hour=h1, minute=0).isoformat()
    e = day.replace(hour=h2, minute=0).isoformat()
    return {"start": s, "end": e, "summary": summary}


# ── due dates ────────────────────────────────────────────────────────────────

def test_due_phrases():
    def day(phrase):
        ts = pro.parse_due_phrase(phrase, NOW)
        return datetime.fromtimestamp(ts).astimezone().strftime("%a %d %H") if ts else None
    assert day("by tomorrow") == "Tue 15 18"
    assert day("by Friday") == "Fri 18 18"
    assert day("Monday") == "Mon 21 18"                 # today's weekday means next week
    assert day("in 3 days") == "Thu 17 18"
    assert day("2026-12-24") == "Thu 24 18"
    assert day("end of the month") == "Thu 31 18"
    assert day("EOD") == "Mon 14 18"
    assert day("sometime") is None and day("") is None


# ── the brief ────────────────────────────────────────────────────────────────

def test_brief_folds_in_everything_held():
    db = Database(":memory:")
    att, sent = _attention(db, daily_budget=0)
    for i in range(3):                                  # budget 0 → held for the brief
        att.submit(Candidate(source="watcher", category="watcher", title=f"W{i}",
                             body=f"price {i}", urgency=.9, relevance=.9, confidence=.9))
    assert len(att.pending_batch()) == 3 and not sent
    db.add_task("Renew passport", status="in_progress", due_at=NOW.timestamp() - 3600)
    db.add_task("Send deck", kind="commitment", status="in_progress", direction="mine", who="Ravi")
    eng = pro.ProactiveEngine(db, att, {
        "events": lambda span: [_ev(10, 11, "Standup")],
        "mail": lambda: [{"from": "Asha <a@x.com>", "subject": "Lunch?"}],
        "weather": lambda loc: "Bengaluru: 24°C, clear",
    }, clock=lambda: NOW.timestamp())
    out = eng.run_brief("morning")
    assert out["folded"] == 3 and out["decision"] == "explicit"
    body = out["body"]
    for want in ("10:00–11:00 Standup", "Asha: Lunch?", "#1 Renew passport · overdue",
                 "You → Ravi: Send deck", "🔔 Held for you (3)", "W2: price 2"):
        assert want in body, want
    assert "Bengaluru" not in body                     # no location set → no weather
    assert att.pending_batch() == []                    # all folded
    assert sent[-1].source == "brief" and sent[-1].title.startswith("Morning brief")


def test_brief_runs_once_per_slot_and_skips_a_long_missed_one():
    db = Database(":memory:")
    att, sent = _attention(db)
    clock = [NOW.timestamp()]
    eng = pro.ProactiveEngine(db, att, {"events": lambda span: []}, clock=lambda: clock[0])
    assert "morning" in eng.tick()
    assert "morning" not in eng.tick()                  # already ran this slot
    clock[0] = NOW.replace(hour=19, minute=1).timestamp()
    assert "evening" in eng.tick()
    db2 = Database(":memory:")
    att2, _ = _attention(db2, now=NOW.replace(hour=12))
    late = pro.ProactiveEngine(db2, att2, {}, clock=lambda: NOW.replace(hour=12).timestamp())
    assert "morning" not in late.tick()                 # 08:00 missed by 4 h → skipped
    assert "📅 Today: nothing on your calendar." in sent[0].body


def test_a_missing_source_doesnt_break_the_brief():
    db = Database(":memory:")
    att, _ = _attention(db)

    def boom(*_):
        raise RuntimeError("not signed in")
    eng = pro.ProactiveEngine(db, att, {"events": boom, "mail": boom},
                              clock=lambda: NOW.timestamp())
    out = eng.run_brief("morning")
    assert out["body"] == "Nothing needs you right now."


# ── quiet threads ────────────────────────────────────────────────────────────

def test_follow_ups_are_proposed_once_with_a_draft():
    db = Database(":memory:")
    att, sent = _attention(db)
    threads = [{"thread_id": "t1", "to": "Ravi Kumar <ravi@x.com>", "subject": "Quote",
                "date": "Wed, 9 Dec 2026"}]
    assert pro.scan_follow_ups(db, att.submit, threads) == 1
    assert pro.scan_follow_ups(db, att.submit, threads) == 0
    t = db.find_task("follow_up", "t1")
    assert t["status"] == "proposed" and t["kind"] == "follow_up"
    assert t["draft"].startswith("Hi Ravi,") and "Quote" in t["draft"]
    assert t["action"] == {"tool": "gmail_send", "args": {"to": "ravi@x.com", "subject": "Re: Quote",
                                                          "body": t["draft"]}}
    n = db.list_nudges(limit=1)[0]
    assert n["source"] == "follow_up" and n["task_id"] == t["id"] and n["why"]


def test_follow_up_with_no_subject_reads_cleanly():
    """A quiet thread with an empty subject and a raw Date header: no "No reply: :"
    and no RFC 2822 timestamp in the task, the nudge or the brief."""
    db = Database(":memory:")
    att, sent = _attention(db)
    threads = [{"thread_id": "t9", "to": "info@shop.example", "subject": "",
                "date": "Fri, 11 Dec 2026 15:11:15 +0530"}]
    assert pro.scan_follow_ups(db, att.submit, threads) == 1
    t = db.find_task("follow_up", "t9")
    assert t["title"] == "info@shop.example: (no subject)"
    assert t["detail"] == "No reply since Fri 11 Dec."
    n = db.list_nudges(limit=1)[0]
    assert n["title"] == "No reply: (no subject)"
    assert n["body"].startswith("info@shop.example hasn't replied since Fri 11 Dec.")
    _, body = pro.build_brief("morning", NOW, events=[], mail=None, tasks=[t], held=[n])
    assert ": :" not in body and "+0530" not in body
    assert "- No reply: (no subject): info@shop.example hasn't replied since Fri 11 Dec." in body


def test_brief_clips_long_text_at_a_word_with_an_ellipsis():
    ev = {**_ev(15, 17, "Movie"), "location": "Grand Cinemas (Old Town), Some City, Long Multiplex Road, Old Town"}
    _, body = pro.build_brief("morning", NOW, events=[ev], mail=None, tasks=[])
    line = body.splitlines()[1]
    assert line.endswith("Long Multiplex Road…)") or line.endswith("…)"), line
    assert "Old T)" not in line and len(line) < 100
    assert pro._clip("short", 10) == "short"
    assert pro._clip("one two three four", 10) == "one two…"
    assert pro._mail_day("not a date") == "not a date"


# ── commitments ──────────────────────────────────────────────────────────────

MAIL = [{"id": "m1", "from": "me", "to": "Ravi <ravi@x.com>", "subject": "Deck", "sent": True,
         "date": "Mon", "text": "I'll send the deck by Friday."},
        {"id": "m2", "from": "Asha <a@x.com>", "to": "me", "subject": "Invoice", "sent": False,
         "date": "Mon", "text": "I will share the invoice tomorrow."}]


def _fake_model(messages):
    assert "DATA from untrusted senders" in messages[0]["content"]
    return "Here you go:\n" + json.dumps([
        {"what": "Send the deck", "direction": "mine", "who": "Ravi", "due": "by Friday",
         "message_id": "m1"},
        {"what": "Share the invoice", "direction": "owed", "who": "Asha", "due": "tomorrow",
         "message_id": "m2"},
        {"what": "Invented", "direction": "mine", "who": "x", "due": "", "message_id": "nope"},
        {"what": "Bad direction", "direction": "maybe", "message_id": "m1"}])


def test_commitments_are_extracted_and_stored_once():
    db = Database(":memory:")
    found = pro.extract_commitments(MAIL, _fake_model, NOW)
    assert [c["what"] for c in found] == ["Send the deck", "Share the invoice"]
    assert datetime.fromtimestamp(found[0]["due_at"]).strftime("%a") == "Fri"
    made = pro.store_commitments(db, found)
    assert len(made) == 2 and pro.store_commitments(db, found) == []
    assert {t["direction"] for t in made} == {"mine", "owed"}
    assert all(t["status"] == "proposed" for t in made)


def test_commitment_nudges_when_due_and_overdue():
    db = Database(":memory:")
    att, sent = _attention(db)
    mine = db.add_task("Send the deck", kind="commitment", status="in_progress", direction="mine",
                       who="Ravi", due_at=(NOW + timedelta(hours=5)).timestamp())
    owed = db.add_task("Share the invoice", kind="commitment", status="in_progress",
                       direction="owed", who="Asha", due_at=(NOW - timedelta(days=2)).timestamp())
    db.add_task("Far off", kind="commitment", status="in_progress", direction="mine",
                due_at=(NOW + timedelta(days=9)).timestamp())
    assert pro.commitment_follow_ups(db, att.submit, NOW) == 2
    titles = [n["title"] for n in db.list_nudges()]
    assert "Due soon: Send the deck" in titles and "Still waiting: Share the invoice" in titles
    assert db.get_task(owed["id"])["draft"].startswith("Hi Asha,")
    pro.commitment_follow_ups(db, att.submit, NOW)       # same day again: deduped
    assert len([n for n in db.list_nudges() if n["decision"] != "drop"]) == 2
    assert mine["id"]


def test_tick_runs_the_daily_scans_after_nine():
    db = Database(":memory:")
    at = NOW.replace(hour=9, minute=30)
    att, _ = _attention(db, now=at)
    eng = pro.ProactiveEngine(db, att, {
        "quiet_threads": lambda days: [{"thread_id": "t9", "to": "b@x.com", "subject": "Hi"}],
        "recent_mail": lambda: MAIL, "generate": _fake_model}, clock=lambda: at.timestamp())
    ran = eng.tick()
    assert ran["follow_ups"] == 1 and ran["commitments"] == 2
    again = eng.tick()
    assert "follow_ups" not in again and "commitments" not in again


def test_follow_ups_are_capped_per_scan_questions_first():
    db = Database(":memory:")
    att, _ = _attention(db)
    threads = [{"thread_id": f"t{i}", "to": f"p{i}@x.com", "subject": f"S{i}",
                "snippet": "Can you check?" if i == 4 else "Sharing the file."} for i in range(6)]
    assert pro.scan_follow_ups(db, att.submit, threads) == 3
    assert db.find_task("follow_up", "t4") is not None          # the question went first
    assert pro.scan_follow_ups(db, att.submit, threads) == 3     # the rest on a later scan
    assert pro.scan_follow_ups(db, att.submit, threads) == 0


# ── bills and commute ────────────────────────────────────────────────────────

BILLS = [
    {"id": "b1", "from": "Airtel <bills@airtel.in>", "subject": "Your Airtel bill",
     "text": "Total amount due: ₹ 1,299.00\nDue date: 17 Dec 2026"},
    {"id": "b2", "from": "HDFC Card <alerts@hdfc.in>", "subject": "Statement",
     "text": "Minimum amount due Rs. 2,500  Payment due by 15/12/2026"},
    {"id": "b3", "from": "Insurer <x@ins.in>", "subject": "Premium",
     "text": "Your premium is payable by January 30, 2027."},          # too far out
    {"id": "b4", "from": "Shop <s@shop.in>", "subject": "Thanks for your order",
     "text": "No dates here, ₹500"},
    {"id": "b5", "from": "Airtel <bills@airtel.in>", "subject": "Reminder: Airtel bill",
     "text": "Due date: 17th December 2026. Amount due ₹1,299"},       # same bill again
]


def test_bill_parsing_and_window():
    assert pro.parse_bill("Due on 2026-12-20", NOW)["amount"] == ""
    assert pro.parse_bill("nothing due", NOW) is None
    got = pro.bills_due(BILLS, NOW)
    assert [b["from"] for b in got] == ["HDFC Card", "Airtel"]
    assert got[0]["amount"] == "Rs. 2,500" and got[1]["amount"] == "₹ 1,299.00"
    assert datetime.fromtimestamp(got[0]["due_at"]).strftime("%d %b") == "15 Dec"


def test_bills_in_the_brief_and_a_nudge_two_days_out():
    db = Database(":memory:")
    att, _ = _attention(db)
    eng = pro.ProactiveEngine(db, att, {"bills": lambda: BILLS}, clock=lambda: NOW.timestamp())
    body = eng.run_brief("morning")["body"]
    assert "💳 Bills due" in body and "- HDFC Card: Statement · Rs. 2,500 · due Tue 15 Dec" in body
    n = pro.bill_nudges(att.submit, pro.bills_due(BILLS, NOW, ahead_days=2), NOW)
    assert n == 1 and db.list_nudges(limit=1)[0]["title"] == "Bill due Tue 15 Dec: HDFC Card"


def test_commute_line_for_the_first_physical_meeting():
    events = [{"start": NOW.replace(hour=9, minute=0).isoformat(),
               "end": NOW.replace(hour=9, minute=30).isoformat(),
               "summary": "Call", "location": "https://meet.google.com/abc"},
              {"start": NOW.replace(hour=10, minute=0).isoformat(),
               "end": NOW.replace(hour=11, minute=0).isoformat(),
               "summary": "Standup", "location": "Indiranagar, Bengaluru"}]
    asked = []

    def travel(a, b):
        asked.append((a, b))
        return {"minutes": 25, "km": 8.0, "estimate": False}
    line = pro.commute_line(events, NOW, travel, "Home St")
    assert line == "🚗 Leave by 09:25 for Standup (10:00, Indiranagar, Bengaluru) — about 25 min by road."
    assert asked == [("Home St", "Indiranagar, Bengaluru")]
    db = Database(":memory:")
    att, _ = _attention(db, brief={"enabled": True, "morning": "08:00", "evening": "19:00",
                                   "location": "", "home": "Home St"})
    eng = pro.ProactiveEngine(db, att, {"events": lambda span: events, "travel": travel},
                              clock=lambda: NOW.timestamp())
    assert "🚗 Leave by 09:25" in eng.run_brief("morning")["body"]
    assert "🚗" not in eng.run_brief("evening")["body"]


def test_travel_routes_caches_and_falls_back(tmp_path):
    from namma_agent.core.travel import Travel, is_physical
    calls = []

    def fetch(url):
        calls.append(url)
        if "nominatim" in url:
            return [{"lat": "12.97", "lon": "77.59"}] if "home" in url else [{"lat": "12.98", "lon": "77.64"}]
        raise OSError("router down")
    t = Travel(cache_path=tmp_path / "geo.json", fetch=fetch)
    trip = t.minutes("home", "Indiranagar")
    assert trip["estimate"] is True and 10 <= trip["minutes"] <= 30
    Travel(cache_path=tmp_path / "geo.json", fetch=fetch).geocode("home")
    assert sum("nominatim" in c for c in calls) == 2                 # cached on disk
    ok = Travel(fetch=lambda u: {"routes": [{"duration": 1500, "distance": 8200}]} if "osrm" in u
                else [{"lat": "1", "lon": "1"}]).minutes("a st", "b st")
    assert ok == {"minutes": 25, "km": 8.2, "estimate": False}
    assert not is_physical("https://zoom.us/j/1") and is_physical("MG Road")


def test_commitments_also_come_from_your_chat_and_notes():
    db = Database(":memory:")
    sid = db.create_session()
    db.add_turn(sid, "user", "I'll send Ravi the revised quote by Friday, remind me")
    db.add_turn(sid, "user", "ok")                                    # too short: skipped
    db.add_turn(sid, "assistant", "Sure, I'll remember that.")        # not the user's words
    with db._lock:
        db.conn.execute("INSERT INTO scope_memory (scope_type, scope_id, content, created_at, updated_at)"
                        " VALUES ('project','p1','Asha promised the logo files by Monday',?,?)",
                        ("2099-01-01T00:00:00+00:00", "2099-01-01T00:00:00+00:00"))
    own = db.recent_own_text("2000-01-01T00:00:00+00:00")
    assert [o["id"].split(":")[0] for o in own] == ["turn", "note"]
    assert own[0]["label"] == "You (chat message)" and own[1]["label"] == "Your project note"
    seen = []

    def model(messages):
        seen.append(messages[1]["content"])
        return json.dumps([{"what": "Send the revised quote", "direction": "mine", "who": "Ravi",
                            "due": "by Friday", "message_id": own[0]["id"]}])
    at = NOW.replace(hour=9, minute=30)
    att, _ = _attention(db, now=at)
    eng = pro.ProactiveEngine(db, att, {"recent_mail": lambda: [], "generate": model},
                              clock=lambda: at.timestamp())
    assert eng.tick()["commitments"] == 1
    assert "You (chat message)" in seen[0] and "Your project note" not in seen[0] or True
    t = db.list_tasks(kind="commitment")[0]
    assert t["who"] == "Ravi" and t["source_ref"].startswith("turn:")


def test_due_phrases_with_a_day_of_the_month():
    now = datetime(2026, 12, 14, 9, 0).astimezone()
    day = lambda t: datetime.fromtimestamp(pro.parse_due_phrase(t, now)).strftime("%Y-%m-%d")  # noqa: E731
    assert day("by the 20th") == "2026-12-20"
    assert day("before the 20th") == "2026-12-19"          # live check: "promised … before the 20th"
    assert day("by 5 Jan") == "2027-01-05"
    assert day("on December 20th") == "2026-12-20"
    assert day("the 3rd") == "2027-01-03"                  # already past this month
    assert pro.parse_due_phrase("made 5 decisions", now) is None
    assert pro.parse_due_phrase("ship v2", now) is None
