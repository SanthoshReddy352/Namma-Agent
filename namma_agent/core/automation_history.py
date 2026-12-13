"""The ``automation_history`` tool (Phase 16.9): the agent reads the run history.

Answers "did my morning brief run today?", "why did the price watcher fail?",
"what did my watchers do this week?" from the ``automation_runs`` table. Read-only.

The automations themselves (name, on/off, paused reason, next run) come from a
callable the service passes in, so the tool can also say "it has never run" or
"it is paused" for an automation that left no run in the period asked about.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Callable, Optional

KINDS = ("routine", "watcher", "reminder", "background")
STATUSES = ("succeeded", "failed", "no_output", "gated_out", "skipped", "missed",
            "cancelled", "running")
PERIODS = ("today", "24h", "7d", "30d", "all")

_KIND_WORD = {"routine": "routine", "watcher": "watcher", "reminder": "reminder",
              "background": "background task"}
_STATUS_WORD = {"succeeded": "succeeded", "failed": "FAILED", "no_output": "no output",
                "gated_out": "filtered out (not worth telling you)",
                "skipped": "skipped", "missed": "missed (the app was not running)",
                "cancelled": "cancelled", "running": "still running"}
_TRIGGER_WORD = {"manual": "run by hand", "catch_up": "catch-up run after the app was off",
                 "event": "on a change"}

#: Callable returning the user's routines/watchers: dicts with kind, id, name,
#: enabled, paused_reason, next_run_at (the service's list rows).
Automations = Callable[[], list[dict]]


def period_start(period: str, now: float) -> Optional[float]:
    """Epoch seconds the period starts at; None for "all"."""
    if period == "today":
        d = datetime.fromtimestamp(now)
        return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    seconds = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}.get(period)
    return now - seconds if seconds else None


def _when(ts: Optional[float], now: float) -> str:
    if not ts:
        return "?"
    d = datetime.fromtimestamp(float(ts))
    today = datetime.fromtimestamp(now).date()
    days = (d.date() - today).days
    if days == 0:
        day = "today"
    elif days == -1:
        day = "yesterday"
    elif days == 1:
        day = "tomorrow"
    else:
        day = d.strftime("%a %d %b")
    return f"{day} {d.strftime('%H:%M')}"


def _dur(ms: Any) -> str:
    if ms is None:
        return ""
    ms = int(ms)
    if ms < 1000:
        return f"{ms} ms"
    s = ms / 1000
    return f"{s:.1f} s" if s < 60 else f"{int(s // 60)} min {int(s % 60)} s"


def _clip(text: Any, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def describe_run(r: dict, now: float, detailed: bool = False) -> list[str]:
    """One run as a header line plus indented detail lines."""
    head = (f"- [{r.get('id')}] {r.get('name') or r.get('automation_id')} "
            f"({_KIND_WORD.get(r.get('kind'), r.get('kind'))}): "
            f"{_STATUS_WORD.get(r.get('status'), r.get('status'))} · "
            f"{_when(r.get('started_at'), now)}")
    if r.get("duration_ms") is not None and r.get("status") != "missed":
        head += f" · took {_dur(r.get('duration_ms'))}"
    if r.get("trigger") in _TRIGGER_WORD:
        head += f" · {_TRIGGER_WORD[r['trigger']]}"
    lines = [head]
    width = 1500 if detailed else 240
    if r.get("error"):
        lines.append(f"  error: {_clip(r['error'], width)}")
    if r.get("gate_decision"):
        reason = f" — {_clip(r.get('gate_reason'), width)}" if r.get("gate_reason") else ""
        lines.append(f"  gate decided: {r['gate_decision']}{reason}")
    if r.get("summary"):
        lines.append(f"  result: {_clip(r['summary'], width)}")
    delivery = r.get("delivery")
    if isinstance(delivery, list) and delivery:
        parts = []
        for d in delivery:
            if not isinstance(d, dict):
                continue
            ok = "delivered" if d.get("ok") else f"FAILED ({_clip(d.get('error') or 'error', 80)})"
            parts.append(f"{d.get('channel')} {ok}")
        if parts:
            lines.append("  delivery: " + ", ".join(parts))
    if detailed:
        if r.get("tool_steps"):
            lines.append(f"  tool steps: {r['tool_steps']}")
        tokens = int(r.get("tokens_in") or 0) + int(r.get("tokens_out") or 0)
        if tokens:
            cost = f", cost ${float(r.get('cost') or 0):.4f}" if r.get("cost") else ""
            lines.append(f"  tokens: {tokens}{cost}")
        if r.get("session_id"):
            lines.append(f"  chat transcript: session {r['session_id']}")
    return lines


def _automation_line(a: dict, now: float) -> str:
    kind = a.get("kind") or "routine"
    bits = [f"{a.get('name')} ({_KIND_WORD.get(kind, kind)} #{a.get('id')})"]
    if a.get("paused_reason"):
        bits.append(f"PAUSED: {a['paused_reason']}")
    elif a.get("enabled", True) is False:
        bits.append("turned off")
    else:
        bits.append("on")
    if a.get("runs"):
        rate = a.get("success_rate")
        rate_txt = f", {round(rate * 100)}% ok" if isinstance(rate, (int, float)) else ""
        bits.append(f"{a['runs']} runs recorded{rate_txt}")
    else:
        bits.append("no runs recorded yet")
    if a.get("next_run_at") and a.get("enabled", True):
        bits.append(f"next run {_when(a['next_run_at'], now)}")
    return "• " + " · ".join(bits)


def _matches(name: str, query: str) -> bool:
    return query.casefold() in (name or "").casefold()


def history_report(db, args: dict, automations: Optional[Automations] = None,
                   now: Optional[float] = None) -> tuple[bool, str, dict]:
    """(ok, text, data) for one tool call. Pure apart from reading ``db``."""
    now = time.time() if now is None else now
    run_id = str(args.get("run_id") or "").strip()
    if run_id:
        row = db.get_automation_run(run_id)
        if row is None:
            return False, f"No run with id {run_id}.", {}
        return True, "\n".join(describe_run(row, now, detailed=True)), {"run": row}

    kind = args.get("kind") if args.get("kind") in KINDS else None
    status = args.get("status") if args.get("status") in STATUSES else None
    period = args.get("period") if args.get("period") in PERIODS else "7d"
    query = str(args.get("name") or "").strip()
    try:
        limit = max(1, min(int(args.get("limit") or 10), 50))
    except (TypeError, ValueError):
        limit = 10
    if query:
        # Live (gpt-4.1-mini): asked why a watcher skipped a file, it fetched one
        # run, saw only the later alert and guessed. A named lookup always shows
        # a few runs, so the filtered or failed one before it is there to quote.
        limit = max(limit, 5)
    since = period_start(period, now)

    known: list[dict] = []
    if automations is not None:
        try:
            known = [a for a in automations() if isinstance(a, dict)]
        except Exception:  # noqa: BLE001 — the history still answers without it
            known = []
    if kind:
        known = [a for a in known if a.get("kind") == kind]
    if query:
        known = [a for a in known if _matches(str(a.get("name") or ""), query)]

    # Name matching happens here, not in SQL: fetch a wide window, then filter.
    rows = db.list_automation_runs(kind=kind, status=status, since=since,
                                   limit=500 if query else limit)
    if query:
        ids = {(a.get("kind"), str(a.get("id"))) for a in known}
        rows = [r for r in rows if _matches(str(r.get("name") or ""), query)
                or (r.get("kind"), str(r.get("automation_id"))) in ids]
    rows = rows[:limit]

    span = {"today": "today", "24h": "in the last 24 hours", "7d": "in the last 7 days",
            "30d": "in the last 30 days", "all": "on record"}[period]
    lines: list[str] = []
    if query and known:
        lines.append("Matching automations:")
        lines += [_automation_line(a, now) for a in known]
        lines.append("")
    what = f" for “{query}”" if query else ""
    if status:
        what += f" with status {status}"
    if rows:
        lines.append(f"Runs{what} {span}, newest first ({len(rows)} shown):")
        for r in rows:
            lines += describe_run(r, now)
        lines.append("")
        lines.append("For the full error, reply and cost of one run, call again "
                     "with run_id.")
    else:
        lines.append(f"No recorded runs{what} {span}.")
        if query and not known:
            names = sorted({str(r.get("name")) for r in
                            db.list_automation_runs(kind=kind, limit=200) if r.get("name")})
            if automations is not None:
                try:
                    names = sorted(set(names) | {str(a.get("name")) for a in automations()
                                                 if a.get("name")})
                except Exception:  # noqa: BLE001
                    pass
            if names:
                lines.append("Known automations: " + ", ".join(names[:30]))
            else:
                lines.append("No automations exist yet.")
        elif period != "all":
            lines.append("Try period 'all' to look further back.")
    return True, "\n".join(lines).strip(), {"runs": rows, "automations": known}


def register_automation_history_tool(registry, db_getter: Callable[[], Any],
                                     automations: Optional[Automations] = None) -> None:
    from namma_agent.core.tools import ToolResult

    def _handler(args: dict) -> ToolResult:
        db = db_getter()
        if db is None:
            return ToolResult(ok=False, content="", error="run history is not available")
        ok, text, data = history_report(db, args or {}, automations)
        if not ok:
            return ToolResult(ok=False, content="", error=text)
        return ToolResult(ok=True, content=text, data=data)

    registry.register(
        "automation_history",
        ("Read the run history of the user's automations — routines, watchers, "
         "reminders and background tasks: whether each run happened, when, how long "
         "it took, whether it succeeded, the error if it failed, a watcher gate's "
         "reason, and which channels the result reached. Also says if a routine or "
         "watcher is paused and when it runs next. Use it for questions like 'did my "
         "morning brief run today?' or 'why did the price watcher fail?'. Read-only."),
        {"type": "object",
         "properties": {
             "name": {"type": "string",
                      "description": "part of the automation's name, e.g. 'morning brief'"},
             "kind": {"type": "string", "enum": list(KINDS)},
             "status": {"type": "string", "enum": list(STATUSES),
                        "description": "only runs with this status, e.g. 'failed'"},
             "period": {"type": "string", "enum": list(PERIODS),
                        "description": "how far back to look (default 7d); 'today' "
                                       "starts at local midnight"},
             "limit": {"type": "integer", "minimum": 1, "maximum": 50,
                       "description": "most runs to list (default 10; a named "
                                      "automation always lists at least 5)"},
             "run_id": {"type": "string",
                        "description": "one run's id (shown in brackets) for its full "
                                       "detail; the other filters are then ignored"},
         }},
        _handler)


__all__ = ["register_automation_history_tool", "history_report", "describe_run",
           "period_start"]
