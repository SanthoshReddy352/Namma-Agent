"""The attention budget (Phase 20.1): every proactive message goes through here.

A source (a routine, a watcher, the Learning Room, a follow-up, a commitment …)
submits a :class:`Candidate` instead of sending it. The budget scores it::

    base  = urgency × relevance × confidence × weight(category)
    score = base − interruption_cost(context)

and decides:

* ``now``      — send it (counts against the daily push budget, default 6);
* ``batch``    — keep it for the next brief or digest (over budget, in quiet hours,
                 in a meeting, in focus/DND, or just not urgent enough);
* ``drop``     — not worth the user's attention at all (logged, never sent);
* ``explicit`` — something the user asked for in so many words (a reminder they
                 set): always sent, never counted, only delayed by nothing.

Every decision is stored with a plain-language ``why`` so the user can ask
"why did I get this?" (and "why didn't I?").

Learning is a deterministic bandit — no model calls: the user's feedback on a
nudge (acted / opened / dismissed / not useful) updates per-category counts and
the category weight is the Beta-mean ``2·(a+1)/(a+b+2)`` clamped to [0.2, 2.0],
with ``a = acted + ½·opened`` and ``b = dismissed + 2·not_useful``. A manual
per-category multiplier from Settings → Proactivity applies on top.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from namma_agent.core.logger import logger

DEFAULTS: dict = {
    "enabled": True,
    "daily_budget": 6,
    "quiet_hours": {"start": "22:00", "end": "07:00"},
    "now_threshold": 0.30,
    "batch_threshold": 0.08,
    "weights": {},                       # manual per-category multipliers
    "brief": {"enabled": True, "morning": "08:00", "evening": "19:00", "location": "",
              "home": ""},                # home address → the morning commute line (opt-in)
    "auto_categories": [],               # Phase 20.8: drafts in these run on their own
    "follow_up_days": 3,                 # Phase 20.5
    "follow_ups": True,
    "commitments": True,                 # Phase 20.6
    "bills": True,                       # bills due, from mail (brief + a nudge 2 days out)
}

#: Interruption costs (subtracted from the base score).
COST_MEETING = 0.40
COST_FOCUS = 0.50
COST_DRIVING = 0.60   # 24.3 (Lab): the phone's situation summary says driving
COST_PER_DISMISSAL = 0.10
COST_DISMISSALS_MAX = 0.30

DECISIONS = ("now", "batch", "drop", "explicit")


@dataclass
class Candidate:
    source: str
    category: str
    title: str
    body: str
    urgency: float = 0.5
    relevance: float = 0.5
    confidence: float = 0.8
    explicit: bool = False
    why: str = ""                        # the source's own reason ("Routine you scheduled")
    dedupe: str = ""                     # same key within 24 h → dropped as a repeat
    icon: str = "🔔"
    task_id: Optional[int] = None
    extra: dict = field(default_factory=dict)


def settings(config: Optional[dict]) -> dict:
    raw = (config or {}).get("proactivity") or {}
    out = {**DEFAULTS, **{k: v for k, v in raw.items() if v is not None}}
    out["quiet_hours"] = {**DEFAULTS["quiet_hours"], **(raw.get("quiet_hours") or {})}
    out["brief"] = {**DEFAULTS["brief"], **(raw.get("brief") or {})}
    out["weights"] = dict(raw.get("weights") or {})
    return out


def weight_from(counts: dict) -> float:
    a = float(counts.get("acted", 0)) + 0.5 * float(counts.get("opened", 0))
    b = float(counts.get("dismissed", 0)) + 2.0 * float(counts.get("not_useful", 0))
    return max(0.2, min(2.0, 2.0 * (a + 1.0) / (a + b + 2.0)))


def _hm(value: str) -> Optional[tuple[int, int]]:
    try:
        h, m = str(value).strip().split(":")
        return int(h) % 24, int(m) % 60
    except (ValueError, AttributeError):
        return None


def in_quiet_hours(now: datetime, quiet: dict) -> bool:
    start, end = _hm(quiet.get("start", "")), _hm(quiet.get("end", ""))
    if not start or not end or start == end:
        return False
    cur = (now.hour, now.minute)
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end             # spans midnight (22:00–07:00)


def day_start(now: datetime) -> float:
    return now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


class Attention:
    """Scores, decides, delivers and remembers proactive nudges.

    ``deliver(candidate) -> [{channel, ok, error}]`` sends a nudge now.
    ``context() -> {in_meeting, focus}`` reports what the user is doing (both
    optional; a failing context reads as "free").
    """

    def __init__(self, db: Any, deliver: Callable[[Candidate], list],
                 config: Callable[[], dict], context: Optional[Callable[[], dict]] = None,
                 clock: Callable[[], float] = time.time):
        self.db = db
        self._deliver = deliver
        self._config = config
        self._context = context
        self._clock = clock
        self._lock = threading.RLock()
        self._focus_until = 0.0              # focus you started (Settings, desktop timer)
        self._device_focus_until = 0.0       # Do Not Disturb reported by a phone
        self.on_logged: Optional[Callable[[dict], None]] = None   # e.g. a live UI event

    # -- settings and state ------------------------------------------------------

    def settings(self) -> dict:
        try:
            return settings(self._config())
        except Exception:  # noqa: BLE001
            return dict(DEFAULTS)

    def now(self) -> datetime:
        return datetime.fromtimestamp(self._clock()).astimezone()

    def set_focus(self, on: bool, until: Optional[float] = None) -> None:
        """Focus the user started (Settings → Proactivity, the desktop timer)."""
        self._focus_until = (float(until) if until else self._clock() + 8 * 3600) if on else 0.0

    def set_device_focus(self, on: bool, ttl: float = 20 * 60) -> None:
        """Do Not Disturb reported by a phone. It lapses after ``ttl`` unless the
        phone reports it again, so a phone that goes quiet never leaves you muted;
        turning it off on the phone never ends focus you started yourself."""
        self._device_focus_until = self._clock() + float(ttl) if on else 0.0

    def focus_active(self) -> bool:
        now = self._clock()
        return self._focus_until > now or self._device_focus_until > now

    def focus_source(self) -> str:
        now = self._clock()
        if self._focus_until > now:
            return "you"
        return "phone" if self._device_focus_until > now else ""

    def weight(self, category: str) -> float:
        learned = weight_from(self.db.weight_counts(category))
        try:
            manual = float(self.settings()["weights"].get(category, 1.0))
        except (TypeError, ValueError):
            manual = 1.0
        return max(0.0, learned * manual)

    def pushes_today(self) -> int:
        return self.db.count_pushes(day_start(self.now()))

    # -- scoring -----------------------------------------------------------------

    def interruption_cost(self, category: str) -> tuple[float, list[str]]:
        reasons: list[str] = []
        cost = 0.0
        ctx: dict = {}
        if self._context is not None:
            try:
                ctx = self._context() or {}
            except Exception as exc:  # noqa: BLE001 — unknown context reads as free
                logger.debug("[attention] context failed: %s", exc)
        if ctx.get("in_meeting"):
            cost += COST_MEETING
            reasons.append("you're in a meeting")
        if ctx.get("focus") or self.focus_active():
            cost += COST_FOCUS
            reasons.append("focus / do not disturb is on")
        if ctx.get("driving"):
            cost += COST_DRIVING
            reasons.append("your phone says you're driving")
        recent = self.db.recent_dismissals(category, self._clock() - 86400)
        if recent:
            c = min(COST_DISMISSALS_MAX, COST_PER_DISMISSAL * recent)
            cost += c
            reasons.append(f"you dismissed {recent} like this today")
        return cost, reasons

    def decide(self, cand: Candidate) -> dict:
        st = self.settings()
        now = self.now()
        if cand.explicit:
            return {"decision": "explicit", "base": 1.0, "weight": 1.0, "cost": 0.0,
                    "score": 1.0, "why": (cand.why or "You asked for this") + " — always sent."}
        weight = self.weight(cand.category)
        u, r, c = (max(0.0, min(1.0, float(x))) for x in
                   (cand.urgency, cand.relevance, cand.confidence))
        base = u * r * c * weight
        cost, reasons = self.interruption_cost(cand.category)
        score = base - cost
        now_thr, batch_thr = float(st["now_threshold"]), float(st["batch_threshold"])
        budget = int(st["daily_budget"])
        used = self.pushes_today()
        maths = (f"urgency {u:.2f} × relevance {r:.2f} × confidence {c:.2f} × "
                 f"weight {weight:.2f} = {base:.2f}"
                 + (f", minus {cost:.2f} because {', '.join(reasons)}" if reasons else ""))
        lead = (cand.why + ". ") if cand.why else ""
        if cand.dedupe and self.db.seen_dedupe(cand.dedupe, self._clock() - 86400):
            decision, verdict = "drop", "already sent or held in the last day"
        elif not st.get("enabled", True):
            decision, verdict = "now", "proactivity budgeting is off, so it was sent"
        elif in_quiet_hours(now, st["quiet_hours"]):
            if base >= batch_thr:
                decision, verdict = "batch", (f"quiet hours ({st['quiet_hours']['start']}–"
                                              f"{st['quiet_hours']['end']}): held for the next brief")
            else:
                decision, verdict = "drop", "quiet hours and too low to keep"
        elif score >= now_thr and used < budget:
            decision, verdict = "now", f"sent now ({used + 1} of {budget} today)"
        elif base >= batch_thr:
            if score >= now_thr:
                verdict = f"daily budget used ({used} of {budget}): held for the next brief"
            elif reasons:
                verdict = f"held for the next brief because {', '.join(reasons)}"
            else:
                verdict = f"not urgent enough to interrupt (score {score:.2f} < {now_thr:.2f}): held for the next brief"
            decision = "batch"
        else:
            decision, verdict = "drop", f"score {base:.2f} is below {batch_thr:.2f}: not worth your attention"
        return {"decision": decision, "base": base, "weight": weight, "cost": cost,
                "score": score, "why": f"{lead}{maths} → {verdict}."}

    # -- submit ------------------------------------------------------------------

    def submit(self, cand: Candidate) -> dict:
        """Decide, deliver when it's ``now``/``explicit``, and log it. Returns
        ``{id, decision, why, delivery}``; ``delivery`` is the channel list a
        caller's run record expects (a held nudge reports the ``brief`` channel
        as fine, so it isn't counted as a failed delivery)."""
        with self._lock:
            d = self.decide(cand)
            decision = d["decision"]
            delivery: list = []
            # The id exists before delivery so every channel can carry it (feedback
            # buttons on Telegram and the phone, the desktop overlay's "Why?").
            nid = uuid.uuid4().hex[:16]
            cand.extra = {**(cand.extra or {}), "nudge_id": nid, "why": d["why"],
                          "decision": decision, "score": d["score"]}
            status = {"batch": "batched", "drop": "dropped"}.get(decision, "delivered")
            if decision in ("now", "explicit"):
                try:
                    delivery = list(self._deliver(cand) or [])
                except Exception as exc:  # noqa: BLE001 — logged as failed, never raised
                    delivery = [{"channel": "attention", "ok": False, "error": str(exc)[:300]}]
                if delivery and not any(x.get("ok") for x in delivery):
                    status = "failed"
            self.db.add_nudge({
                "id": nid, "created_at": self._clock(), "source": cand.source, "category": cand.category, "title": cand.title[:200],
                "body": cand.body[:8000], "urgency": cand.urgency, "relevance": cand.relevance,
                "confidence": cand.confidence, "weight": d["weight"], "cost": d["cost"],
                "score": d["score"], "decision": decision, "why": d["why"], "status": status,
                "delivery": delivery, "dedupe": cand.dedupe, "task_id": cand.task_id,
                "run_id": (cand.extra or {}).get("run_id")})
            logger.info("[attention] %s %s/%s → %s (%.2f)", cand.source, cand.category,
                        cand.title[:50], decision, d["score"])
            if self.on_logged is not None:
                try:
                    self.on_logged(self.db.get_nudge(nid))
                except Exception:  # noqa: BLE001 — a listener never breaks delivery
                    pass
            if decision == "batch":
                delivery = [{"channel": "brief", "ok": True, "error": "",
                             "note": "held for the next brief"}]
            elif decision == "drop":
                delivery = [{"channel": "attention", "ok": True, "error": "",
                             "note": "not sent: " + d["why"][-160:]}]
            return {"id": nid, "decision": decision, "why": d["why"], "delivery": delivery,
                    "score": d["score"]}

    # -- batches and feedback ----------------------------------------------------

    def pending_batch(self) -> list[dict]:
        return list(reversed(self.db.list_nudges(limit=200, status="batched")))

    def fold_batch(self) -> list[dict]:
        """Take every held nudge for a brief: marks them ``folded``."""
        rows = self.pending_batch()
        at = self._clock()
        for r in rows:
            self.db.update_nudge(r["id"], status="folded", folded_at=at)
        return rows

    def feedback(self, nudge_id: str, outcome: str) -> dict:
        row = self.db.get_nudge(nudge_id)
        if row is None:
            raise LookupError(f"no nudge {nudge_id}")
        if row.get("feedback") == outcome:
            return {"nudge": row, "weight": self.weight(row["category"])}
        self.db.bump_weight(row["category"], outcome)
        self.db.update_nudge(nudge_id, feedback=outcome, feedback_at=self._clock())
        return {"nudge": self.db.get_nudge(nudge_id), "weight": self.weight(row["category"])}

    def weights(self) -> list[dict]:
        st = self.settings()
        cats = {r["category"]: r for r in self.db.all_weight_counts()}
        for c in st["weights"]:
            cats.setdefault(c, {"category": c})
        return [{"category": c, "learned": weight_from(r), "manual": float(st["weights"].get(c, 1.0)),
                 "weight": self.weight(c),
                 **{k: r.get(k, 0) for k in ("acted", "opened", "dismissed", "not_useful")}}
                for c, r in sorted(cats.items())]

    def status(self) -> dict:
        st = self.settings()
        return {"settings": st, "pushes_today": self.pushes_today(),
                "budget": int(st["daily_budget"]),
                "quiet_now": in_quiet_hours(self.now(), st["quiet_hours"]),
                "focus": self.focus_active(), "focus_source": self.focus_source(),
                "held": len(self.pending_batch()),
                "weights": self.weights()}


def next_slot_due(now: datetime, hhmm: str, last_run: Optional[float]) -> bool:
    """True when today's ``hhmm`` slot has passed and it hasn't run since then."""
    t = _hm(hhmm)
    if not t:
        return False
    slot = now.replace(hour=t[0], minute=t[1], second=0, microsecond=0)
    if now < slot or now - slot > timedelta(hours=3):   # missed by >3h: skip today
        return False
    return not last_run or last_run < slot.timestamp()
