"""Google through the Connector Hub (Phase 18.4c): the calls behind the Gmail and
Calendar tools (`tools/gws.py`) and the email/calendar watchers.

When the Google connector is signed in and its toggle allows the call, these talk to
Google's APIs with the hub's sealed token. Otherwise the callers fall back to the
`gws` CLI, so an existing `gws auth login` keeps working.

Results keep the shapes the `gws` path returns (messages: id/from/subject/date;
events: start/summary/location), so watchers don't care which path ran.
"""
from __future__ import annotations

import base64
import re
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Any, Optional

from namma_agent.core.connectors.hub import ConnectorError, get_hub

CID = "google"
_MAX_BODY = 6000


class NotReady(Exception):
    """The Google connector can't take this call; the message says why (or is empty
    when it simply isn't signed in, so the caller should use gws quietly)."""


def route(write: bool = False, hub=None):
    """The hub to use for a Google call, or raise NotReady.

    NotReady("") means "not signed in" (use gws). A non-empty message means Google is
    signed in but this call isn't allowed (its toggle is off) — say so rather than
    silently going round the user's setting through gws."""
    hub = hub or get_hub()
    if hub is None:
        raise NotReady("")
    try:
        if not hub.tokens.accounts(CID):
            raise NotReady("")
        tog = hub.tokens.toggles(CID)
    except LookupError as exc:
        raise NotReady("") from exc
    if write and not tog.get("write"):
        raise NotReady("Google is connected, but its Write toggle is off. Turn on Write for "
                       "Google in Settings → Connectors (each change still asks first).")
    if not write and not tog.get("read"):
        raise NotReady("Google is connected, but its Read toggle is off "
                       "(Settings → Connectors).")
    return hub


def _call(hub, method: str, path: str, *, query: Optional[dict] = None, body: Any = None,
          account: str = "", base: str = "") -> dict:
    try:
        res = hub.request(CID, method, path, query=query, body=body, account=account, base=base)
    except (ConnectorError, LookupError) as exc:
        raise ConnectorError(f"Google: {exc}") from exc
    if not res.get("ok"):
        err = res.get("json") or {}
        msg = (err.get("error") or {}).get("message") if isinstance(err.get("error"), dict) else ""
        raise ConnectorError(f"Google answered HTTP {res.get('status')}"
                             + (f": {msg}" if msg else ""))
    return res


def _headers(payload: dict) -> dict:
    return {str(h.get("name", "")).lower(): str(h.get("value", ""))
            for h in (payload or {}).get("headers") or [] if isinstance(h, dict)}


def gmail_list(query: str, maxn: int = 10, account: str = "", hub=None) -> tuple[list[dict], str]:
    hub = route(hub=hub)
    res = _call(hub, "GET", "/gmail/v1/users/me/messages",
                query={"q": query, "maxResults": max(1, min(int(maxn), 50))}, account=account)
    out = []
    for m in ((res.get("json") or {}).get("messages") or [])[:maxn]:
        mid = str(m.get("id") or "")
        if not mid:
            continue
        meta = _call(hub, "GET", f"/gmail/v1/users/me/messages/{mid}",
                     query={"format": "metadata"}, account=account).get("json") or {}
        h = _headers(meta.get("payload") or {})
        out.append({"id": mid, "from": h.get("from", ""), "subject": h.get("subject", "(no subject)"),
                    "date": h.get("date", ""), "snippet": str(meta.get("snippet") or "")})
    return out, res.get("account", "")


def _b64url(data: str) -> str:
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    except (ValueError, TypeError):
        return ""


def _body_text(payload: dict) -> str:
    """The text/plain part (or text/html with tags stripped) of a Gmail payload."""
    plain, html = [], []

    def walk(p: dict) -> None:
        mime = str(p.get("mimeType") or "")
        data = (p.get("body") or {}).get("data")
        if data and mime == "text/plain":
            plain.append(_b64url(data))
        elif data and mime == "text/html":
            html.append(_b64url(data))
        for c in p.get("parts") or []:
            if isinstance(c, dict):
                walk(c)

    walk(payload or {})
    if plain:
        return "\n".join(plain)
    return re.sub(r"<[^>]+>", " ", "\n".join(html))


def gmail_read(mid: str, account: str = "", hub=None) -> tuple[dict, str]:
    hub = route(hub=hub)
    if not mid or "/" in mid:
        raise ConnectorError("a message id is required")
    res = _call(hub, "GET", f"/gmail/v1/users/me/messages/{mid}", query={"format": "full"},
                account=account)
    msg = res.get("json") or {}
    payload = msg.get("payload") or {}
    h = _headers(payload)
    return ({"id": mid, "from": h.get("from", ""), "to": h.get("to", ""),
             "subject": h.get("subject", ""), "date": h.get("date", ""),
             "body_text": _body_text(payload)[:_MAX_BODY]}, res.get("account", ""))


def gmail_send(to: str, subject: str, body: str, account: str = "", hub=None) -> tuple[dict, str]:
    hub = route(write=True, hub=hub)
    msg = EmailMessage()
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body or "")
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii").rstrip("=")
    res = _call(hub, "POST", "/gmail/v1/users/me/messages/send", body={"raw": raw}, account=account)
    return res.get("json") or {}, res.get("account", "")


def _span(span: str, now: Optional[datetime] = None) -> tuple[str, str]:
    now = (now or datetime.now().astimezone())
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if span == "tomorrow":
        start += timedelta(days=1)
        end = start + timedelta(days=1)
    elif span == "week":
        start, end = now, start + timedelta(days=7)
    else:  # today: from now, so a watcher sees what's still ahead
        start, end = now, start + timedelta(days=1)
    return start.isoformat(), end.isoformat()


def calendar_agenda(span: str = "today", account: str = "", hub=None,
                    now: Optional[datetime] = None) -> tuple[list[dict], str]:
    hub = route(hub=hub)
    t0, t1 = _span(span, now)
    res = _call(hub, "GET", "/calendar/v3/calendars/primary/events",
                query={"timeMin": t0, "timeMax": t1, "singleEvents": True,
                       "orderBy": "startTime", "maxResults": 50}, account=account)
    events = []
    for e in (res.get("json") or {}).get("items") or []:
        if not isinstance(e, dict) or e.get("status") == "cancelled":
            continue
        st = e.get("start") or {}
        events.append({"start": st.get("dateTime") or st.get("date") or "",
                       "summary": e.get("summary") or "(busy)",
                       "location": e.get("location") or "", "id": e.get("id") or ""})
    return events, res.get("account", "")


def calendar_create(summary: str, start: str, end: str, description: str = "",
                    timezone: str = "UTC", account: str = "", hub=None) -> tuple[dict, str]:
    hub = route(write=True, hub=hub)
    body = {"summary": summary, "description": description or "",
            "start": {"dateTime": start, "timeZone": timezone},
            "end": {"dateTime": end, "timeZone": timezone}}
    res = _call(hub, "POST", "/calendar/v3/calendars/primary/events", body=body, account=account)
    return res.get("json") or {}, res.get("account", "")
