"""Phase 24.3 (Lab: ``situation``): the linked phone's one-line situation summary.

The phone keeps its own sealed timeline (calendar, Do Not Disturb, car or earbuds on
Bluetooth, movement, a rough place matched only against the Home and Work it saved)
and sends just one line ("Driving · meeting at 10:00") plus a few yes/no facts in its
``phone_status``. Nothing else leaves the phone. Here the latest line is kept in
memory and its facts feed ``interruption_cost`` (20.1): a phone that says the user is
driving or in a meeting makes a nudge wait.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

#: A summary older than this no longer counts (the phone re-sends every 2 minutes).
FRESH_S = 10 * 60
_FACTS = ("in_meeting", "focus", "driving", "using_phone")
_PLACES = ("home", "work", "out", "unknown")


class SituationStore:
    def __init__(self, clock=time.time):
        self._lock = threading.Lock()
        self._by_device: dict[str, dict] = {}
        self._clock = clock

    def update(self, device_id: str, line: str, facts: Optional[dict]) -> None:
        f = facts if isinstance(facts, dict) else {}
        clean = {k: bool(f.get(k)) for k in _FACTS}
        place = str(f.get("place") or "unknown")
        clean["place"] = place if place in _PLACES else "unknown"
        with self._lock:
            self._by_device[str(device_id)] = {
                "line": str(line or "")[:160], "facts": clean, "at": self._clock(),
            }

    def latest(self) -> Optional[dict]:
        """The freshest summary from any phone, or None."""
        now = self._clock()
        with self._lock:
            rows = [r for r in self._by_device.values() if now - r["at"] < FRESH_S]
        return max(rows, key=lambda r: r["at"]) if rows else None

    def facts(self) -> dict:
        row = self.latest()
        return dict(row["facts"]) if row else {}

    def line(self) -> str:
        row = self.latest()
        return row["line"] if row else ""
