"""Phase 20.7: where a nudge goes and what it carries — Telegram with feedback
buttons (a tap teaches the budget), the phone inbox with a structured copy, the
desktop overlay card when no messaging channel reached you, else a native
notification."""
from __future__ import annotations

import pytest

from namma_agent.comms.manager import CommsManager, nudge_keyboard
from namma_agent.comms.telegram import TelegramChannel, TelegramInbound
from namma_agent.core.attention import Candidate
from namma_agent.core.devices import AppInboxChannel, DeviceStore
from namma_agent.core.memory import Database


class _Off:
    available = False

    def send(self, text):
        return False


@pytest.fixture
def svc(tmp_path):
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_server import ScriptedProvider

    s = NammaAgentService(config={"persona": "core", "conversation": {},
                                  "routines": {"store_path": str(tmp_path / "r.json")},
                                  "watchers": {"store_path": str(tmp_path / "w.json")},
                                  "proactivity": {"quiet_hours": {"start": "00:00", "end": "00:00"}}},
                          provider=ScriptedProvider([]), registry=ToolRegistry(), db=Database(":memory:"))
    s.attention._context = lambda: {}
    return s


def _comms(tmp_path, telegram=None):
    m = CommsManager(telegram=telegram or _Off(), discord=_Off(), slack=_Off(),
                     whatsapp=_Off(), signal=_Off())
    store = DeviceStore(tmp_path / "devices.sqlite3")
    # A linked phone: the inbox channel is available.
    m.app = type("Linked", (AppInboxChannel,), {"available": property(lambda self: True)})(store)
    return m, store


def test_telegram_gets_buttons_and_the_phone_a_structured_copy(svc, tmp_path, monkeypatch):
    tg = TelegramChannel(token="t", chat_id="42")
    menus = []
    tg.send_menu = lambda text, markup: menus.append((text, markup)) or True
    svc.comms, store = _comms(tmp_path, telegram=tg)
    out = svc.attention.submit(Candidate(source="watcher", category="watcher", title="Price drop",
                                         body="₹1,999 now", urgency=0.9, relevance=0.9, confidence=0.9))
    nid = out["id"]
    assert menus and menus[0][1] == nudge_keyboard(nid)
    assert menus[0][0].startswith("🔔 Price drop")
    item = store.inbox()[0]
    assert item["kind"] == "nudge" and item["title"] == "Price drop"
    meta = item["meta"]
    assert meta["nudge_id"] == nid and meta["why"] and meta["time_sensitive"] is True
    assert {d["channel"] for d in out["delivery"]} == {"telegram", "app"}


def test_the_brief_is_never_time_sensitive_and_lands_as_a_brief(svc, tmp_path):
    svc.comms, store = _comms(tmp_path)
    from namma_agent.core import desktop
    monkey = []
    real = desktop.publish
    desktop.publish = lambda t, p: monkey.append((t, p)) or True
    try:
        svc.proactive.sources = {}
        svc.run_brief_now("morning")
    finally:
        desktop.publish = real
    item = store.inbox()[0]
    assert item["kind"] == "brief" and item["meta"]["time_sensitive"] is False
    # Only the phone got it, so the desk gets the overlay card too.
    assert monkey and monkey[0][0] == "desktop_nudge" and monkey[0][1]["source"] == "brief"


def test_desktop_overlay_when_no_messaging_channel_else_native(svc, monkeypatch):
    from namma_agent.core import desktop, notifications
    published, native = [], []
    monkeypatch.setattr(notifications, "send_native_notification",
                        lambda title, body: native.append(title) or True)
    monkeypatch.setattr(desktop, "publish", lambda t, p: published.append((t, p)) or True)
    svc.comms = None
    cand = Candidate(source="watcher", category="watcher", title="W", body="b",
                     urgency=0.9, relevance=0.9, confidence=0.9)
    svc.attention.submit(cand)
    assert published[0][0] == "desktop_nudge" and published[0][1]["nudge_id"] and not native
    monkeypatch.setattr(desktop, "publish", lambda t, p: False)        # not the desktop app
    svc.attention.submit(Candidate(source="watcher", category="watcher", title="W2", body="b",
                                   urgency=0.9, relevance=0.9, confidence=0.9))
    assert native and native[0].endswith("W2")


def test_a_telegram_tap_feeds_back(svc):
    ch = TelegramChannel(token="t", chat_id="42")
    sent, posts = [], []
    ch.send = lambda text, reply_to=None: sent.append(text) or True
    ch.post_sync = lambda method, body: posts.append(method) or {"ok": True}
    got = []
    ch.on_nudge_feedback = lambda nid, outcome: got.append((nid, outcome))
    tg = TelegramInbound(ch, lambda *a, **k: ("ok", "sid"))
    tg._bg = lambda fn, *args: fn(*args)
    tg._dispatch({"callback_query": {"id": "c1", "data": "nf:abc123:not_useful",
                                     "message": {"chat": {"id": 42}, "message_id": 9}}})
    assert got == [("abc123", "not_useful")] and sent == ["Noted — fewer like that."]
    assert "editMessageReplyMarkup" in posts                        # buttons removed


def test_service_wires_the_telegram_hook_to_the_budget(svc):
    from namma_agent.core.attention import Candidate as C
    out = svc.attention.submit(C(source="watcher", category="watcher", title="x", body="y",
                                 urgency=0.9, relevance=0.9, confidence=0.9))
    r = svc.nudge_feedback(out["id"], "not_useful")
    assert r["ok"] and r["weight"] < 1.0


def test_old_device_stores_gain_the_meta_column(tmp_path):
    import sqlite3
    p = tmp_path / "old.sqlite3"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL NOT NULL,"
              " title TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',"
              " kind TEXT NOT NULL DEFAULT 'message', session_id TEXT DEFAULT '')")
    c.execute("INSERT INTO notifications (created, body) VALUES (1, 'old one')")
    c.commit()
    c.close()
    store = DeviceStore(p)
    store.push("new", title="t", kind="nudge", meta={"nudge_id": "n1"})
    items = store.inbox()
    assert items[0]["meta"] == {"nudge_id": "n1"} and "meta" not in items[1]
