"""Google Workspace tools — Gmail + Calendar.

Phase 18.4c: these go through the Google connector (Settings → Connectors) when it
is signed in, and fall back to the `gws` CLI (https://github.com/googleworkspace/cli,
``gws auth login`` once) when it isn't — so an existing gws login keeps working.
The email/calendar watchers call these same tools, so they follow too.

Degrades cleanly: with neither, tools return a clear message saying how to set up.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from typing import Optional

from namma_agent.core.tools import ToolRegistry, ToolResult

_TIMEOUT = 25
_SETUP_HINT = ("Google isn't connected. Sign in to Google in Settings → Connectors "
               "(or install the `gws` CLI from https://github.com/googleworkspace/cli "
               "and run `gws auth login` once).")


def _connector(fn, *args, **kw):
    """Run a Google-connector call. Returns (handled, result_or_error, account):
    handled False means "not signed in — use gws"."""
    from namma_agent.core.connectors.google import NotReady
    from namma_agent.core.connectors.hub import ConnectorError
    try:
        out, account = fn(*args, **kw)
    except NotReady as exc:
        if str(exc):
            return True, ToolResult(ok=False, content="", error=str(exc)), ""
        return False, None, ""
    except ConnectorError as exc:
        return True, ToolResult(ok=False, content="", error=str(exc)), ""
    return True, out, account


def _via(account: str) -> str:
    return f" (Google account {account})" if account else ""


def _gws_path():
    return shutil.which("gws") or shutil.which("gws.exe")


def _run(*args: str):
    """Run a gws subcommand; return (ok, parsed_or_text, error)."""
    exe = _gws_path()
    if not exe:
        return False, None, _SETUP_HINT
    try:
        proc = subprocess.run([exe, *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, None, "gws timed out"
    except Exception as exc:  # noqa: BLE001
        return False, None, f"gws error: {exc}"
    out = (proc.stdout or "").strip()
    if proc.returncode != 0:
        err = (proc.stderr or out or "").strip()
        if any(s in err.lower() for s in ("not authenticated", "no credentials", "failed to get token")):
            err = "gws isn't authenticated — run `gws auth login`."
        return False, None, err or f"gws exited {proc.returncode}"
    try:
        return True, json.loads(out), ""
    except (json.JSONDecodeError, ValueError):
        return True, out, ""


def _gmail_list(args: dict) -> ToolResult:
    from namma_agent.core.connectors import google
    query = (args.get("query") or "is:unread category:primary").strip()
    handled, msgs, account = _connector(google.gmail_list, query, int(args.get("max", 10) or 10),
                                        str(args.get("account") or ""))
    if handled:
        if isinstance(msgs, ToolResult):
            return msgs
        if not msgs:
            return ToolResult(ok=True, content="No matching mail" + _via(account) + ".", data=[])
        # Date and Gmail's own preview with each, so a summary rarely needs a
        # gmail_read per message (2026-12-13: eleven reads for one summary).
        lines = [f"- [{m['id']}] {m.get('date', '')[:22].strip()} · {m['from']}: {m['subject']}"
                 + (" (unread)" if m.get("unread") else "")
                 + (f"\n  {m['snippet'][:160]}" if m.get("snippet") else "") for m in msgs]
        return ToolResult(ok=True, content="\n".join(lines) + "\n" + _via(account).strip(), data=msgs)
    maxn = str(int(args.get("max", 10)))
    ok, data, err = _run("gmail", "+triage", "--max", maxn, "--query", query, "--format", "json")
    if not ok:
        return ToolResult(ok=False, content="", error=err)
    msgs = data.get("messages", []) if isinstance(data, dict) else (data or [])
    if not msgs:
        return ToolResult(ok=True, content="No matching mail.")
    lines = [f"- [{m.get('id','')}] {m.get('from','')}: {m.get('subject','(no subject)')}"
             for m in msgs]
    return ToolResult(ok=True, content="\n".join(lines), data=msgs)


def _gmail_read(args: dict) -> ToolResult:
    from namma_agent.core.connectors import google
    mid = (args.get("id") or "").strip()
    if not mid:
        return ToolResult(ok=False, content="", error="'id' is required")
    handled, msg, account = _connector(google.gmail_read, mid, str(args.get("account") or ""))
    if handled:
        if isinstance(msg, ToolResult):
            return msg
        head = f"From: {msg['from']}\nSubject: {msg['subject']}\nDate: {msg['date']}\n\n"
        return ToolResult(ok=True, content=head + msg["body_text"], data=msg)
    ok, data, err = _run("gmail", "+read", "--id", mid, "--format", "json", "--headers")
    if not ok:
        return ToolResult(ok=False, content="", error=err)
    if isinstance(data, dict):
        body = data.get("body_text") or data.get("body") or ""
        head = f"From: {data.get('from')}\nSubject: {data.get('subject')}\nDate: {data.get('date')}\n\n"
        return ToolResult(ok=True, content=head + body[:6000], data=data)
    return ToolResult(ok=True, content=str(data))


def _gmail_send(args: dict) -> ToolResult:
    to, subject, body = args.get("to", ""), args.get("subject", ""), args.get("body", "")
    if not (to and subject):
        return ToolResult(ok=False, content="", error="'to' and 'subject' are required")
    from namma_agent.core.connectors import google
    acct = str(args.get("account") or "")
    delay = _send_delay()
    if delay > 0:
        # Phase 23.6: saved as a draft, sent when the undo window closes.
        handled, draft, account = _connector(google.gmail_draft_create, to, subject, body, acct)
        if handled:
            if isinstance(draft, ToolResult):
                return draft
            return _send_later(draft, to, subject, account or acct, delay)
    handled, sent, account = _connector(google.gmail_send, to, subject, body, acct)
    if handled:
        if isinstance(sent, ToolResult):
            return sent
        return ToolResult(ok=True, content=f"Email sent to {to}{_via(account)}.", data=sent)
    ok, data, err = _run("gmail", "+send", "--to", to, "--subject", subject,
                         "--body", body, "--format", "json")
    if not ok:
        return ToolResult(ok=False, content="", error=err)
    return ToolResult(ok=True, content=f"Email sent to {to}.", data=data)


def _send_delay() -> float:
    """Seconds a sent mail can still be undone (config ``undo.send_delay_s``, 0 = off)."""
    try:
        from namma_agent.config import load_config
        return max(0.0, min(120.0, float(((load_config().get("undo") or {}).get("send_delay_s", 20)))))
    except Exception:  # noqa: BLE001
        return 20.0


def _send_later(draft: dict, to: str, subject: str, account: str, delay: float) -> ToolResult:
    from namma_agent.core.connectors import google
    from namma_agent.core.undo import get_undo
    did = str(draft.get("id") or "")
    if not did:
        return ToolResult(ok=False, content="", error="Gmail didn't return a draft id; nothing was sent.")
    store = get_undo()
    item = store.add(None, "gmail_send", f"Send mail to {to}: {subject[:60]}", "gmail_cancel_send",
                     {"draft_id": did, "account": account}, window_s=delay)

    def send() -> None:
        google.gmail_draft_send(did, account)

    store.later(item["id"], delay, send)
    return ToolResult(ok=True, content=(
        f"Email to {to}{_via(account)} goes out in {int(delay)} s; the user can undo it until then. "
        "Say it's being sent (they can press Undo), not that it can't be taken back."),
        data={"draft_id": did, "undo_id": item["id"], "to": to})


def _undo_send(params: dict) -> dict:
    from namma_agent.core.connectors import google
    google.gmail_draft_delete(str(params["draft_id"]), str(params.get("account") or ""))
    return {"ok": True, "message": "Not sent: the mail was deleted before it went out."}


def _calendar_compensation(args: dict, data) -> Optional[dict]:
    eid = str((data or {}).get("id") or "") if isinstance(data, dict) else ""
    if not eid:
        return None
    return {"label": f"Delete event '{str(args.get('summary') or '')[:60]}'", "kind": "calendar_delete",
            "params": {"event_id": eid, "account": str(args.get("account") or "")},
            "window_s": 24 * 3600}


def _undo_calendar(params: dict) -> dict:
    from namma_agent.core.connectors import google
    google.calendar_delete(str(params["event_id"]), str(params.get("account") or ""))
    return {"ok": True, "message": "Deleted the event."}


def _calendar_agenda(args: dict) -> ToolResult:
    span = (args.get("span") or "today").lower()
    from namma_agent.core.connectors import google
    handled, events, account = _connector(google.calendar_agenda, span, str(args.get("account") or ""))
    if handled:
        if isinstance(events, ToolResult):
            return events
        if not events:
            return ToolResult(ok=True, content=f"No events ({span}){_via(account)}.", data=[])
        lines = [f"- {e['start']}: {e['summary']}" + (f" @ {e['location']}" if e["location"] else "")
                 for e in events]
        return ToolResult(ok=True, content="\n".join(lines), data=events)
    cmd = ["calendar", "+agenda", "--format", "json"]
    cmd.append({"today": "--today", "tomorrow": "--tomorrow", "week": "--week"}.get(span, "--today"))
    ok, data, err = _run(*cmd)
    if not ok:
        return ToolResult(ok=False, content="", error=err)
    events = data.get("events", []) if isinstance(data, dict) else (data or [])
    if not events:
        return ToolResult(ok=True, content=f"No events ({span}).")
    lines = [f"- {e.get('start','')}: {e.get('summary','(busy)')}"
             + (f" @ {e.get('location')}" if e.get("location") else "") for e in events]
    return ToolResult(ok=True, content="\n".join(lines), data=events)


def _calendar_create(args: dict) -> ToolResult:
    summary = (args.get("summary") or "").strip()
    start, end = args.get("start", ""), args.get("end", "")
    if not (summary and start and end):
        return ToolResult(ok=False, content="", error="'summary', 'start', and 'end' (ISO datetimes) are required")
    tz = args.get("timezone", "UTC")
    from namma_agent.core.connectors import google
    handled, made, account = _connector(google.calendar_create, summary, start, end,
                                        args.get("description", ""), tz, str(args.get("account") or ""))
    if handled:
        if isinstance(made, ToolResult):
            return made
        return ToolResult(ok=True, content=f"Created event '{summary}'{_via(account)}.", data=made)
    payload = json.dumps({
        "summary": summary, "description": args.get("description", ""),
        "start": {"dateTime": start, "timeZone": tz},
        "end": {"dateTime": end, "timeZone": tz},
    })
    ok, data, err = _run("calendar", "events", "insert",
                         "--params", json.dumps({"calendarId": "primary"}), "--json", payload)
    if not ok:
        return ToolResult(ok=False, content="", error=err)
    return ToolResult(ok=True, content=f"Created event '{summary}'.", data=data)


_ACCOUNT = {"type": "string", "description": "which Google account (when several are connected); "
                                           "default: the default account"}


def register(registry: ToolRegistry) -> None:
    from namma_agent.core import undo
    undo.undoer("gmail_cancel_send", _undo_send)
    undo.undoer("calendar_delete", _undo_calendar)
    undo.compensate("calendar_create_event", _calendar_compensation)
    registry.register("gmail_list", "List recent Gmail messages (default: unread primary inbox).", {
        "type": "object",
        "properties": {"account": _ACCOUNT, 
            "query": {"type": "string", "description": "Gmail search, e.g. 'is:unread' (default unread primary)"},
            "max": {"type": "integer", "description": "max messages (default 10)"},
        },
    }, _gmail_list)

    registry.register("gmail_read", "Read a Gmail message by id.", {
        "type": "object",
        "properties": {"account": _ACCOUNT, "id": {"type": "string", "description": "the message id from gmail_list"}},
        "required": ["id"],
    }, _gmail_read)

    registry.register("gmail_send", "Send an email via Gmail.", {
        "type": "object",
        "properties": {"account": _ACCOUNT, 
            "to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"},
        },
        "required": ["to", "subject"],
    }, _gmail_send, destructive=True)

    registry.register("calendar_agenda", "List upcoming Google Calendar events.", {
        "type": "object",
        "properties": {"account": _ACCOUNT, "span": {"type": "string", "enum": ["today", "tomorrow", "week"],
                                "description": "time span (default today)"}},
    }, _calendar_agenda)

    registry.register("calendar_create_event", "Create a Google Calendar event.", {
        "type": "object",
        "properties": {"account": _ACCOUNT, 
            "summary": {"type": "string", "description": "event title"},
            "start": {"type": "string", "description": "ISO datetime, e.g. 2026-06-08T15:00:00"},
            "end": {"type": "string", "description": "ISO datetime"},
            "description": {"type": "string"},
            "timezone": {"type": "string", "description": "IANA tz (default UTC)"},
        },
        "required": ["summary", "start", "end"],
    }, _calendar_create, destructive=True)
