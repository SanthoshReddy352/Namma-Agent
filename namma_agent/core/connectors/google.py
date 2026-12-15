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
    ids = [str(m.get("id") or "") for m in ((res.get("json") or {}).get("messages") or [])[:maxn]]
    ids = [i for i in ids if i]

    def meta_of(mid: str) -> dict:
        return _call(hub, "GET", f"/gmail/v1/users/me/messages/{mid}",
                     query={"format": "metadata"},
                     account=account).get("json") or {}

    # In parallel: one at a time, 50 messages took 15–22 s (2026-12-13). The first
    # goes alone so an expired token is refreshed once, not by every worker.
    from concurrent.futures import ThreadPoolExecutor
    metas = [meta_of(ids[0])] if ids else []
    if len(ids) > 1:
        with ThreadPoolExecutor(max_workers=min(8, len(ids) - 1)) as pool:
            metas += list(pool.map(meta_of, ids[1:]))
    out = []
    for mid, meta in zip(ids, metas):
        h = _headers(meta.get("payload") or {})
        out.append({"id": mid, "from": h.get("from", ""), "subject": h.get("subject", "(no subject)"),
                    "date": h.get("date", ""), "snippet": clean_text(str(meta.get("snippet") or "")),
                    "unread": "UNREAD" in (meta.get("labelIds") or [])})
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
        return clean_text("\n".join(plain))
    return clean_text(html_to_text("\n".join(html)))


_BLOCKS_RE = re.compile(r"<(style|script|head|title)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_BREAK_RE = re.compile(r"<\s*(br|/p|/div|/tr|/li|/h[1-6])\b[^>]*>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_INVISIBLE_RE = re.compile("[\u200b\u200c\u200d\u2060\ufeff\u034f\u00ad]")
_LONG_URL_RE = re.compile(r"<?(https?://([^/\s>]+)[^\s>]{60,})>?")


def html_to_text(html: str) -> str:
    """HTML mail as plain text: no style/script blocks, conditional comments or tags."""
    text = _BLOCKS_RE.sub(" ", html or "")
    text = _COMMENT_RE.sub(" ", text)
    text = _BREAK_RE.sub("\n", text)
    return _TAG_RE.sub(" ", text)


def clean_text(text: str) -> str:
    """Mail text the model can use: entities decoded, invisible padding (the
    ``&nbsp;&zwnj;`` preheader runs newsletters add) and stray CSS removed, long
    tracking links cut to their site, blank runs collapsed. On 2026-12-13 two
    newsletter reads were ~4.6k characters each of padding and CSS."""
    import html as _html
    text = _html.unescape(_html.unescape(text or ""))
    text = _INVISIBLE_RE.sub("", text).replace("\xa0", " ")
    # CSS rule blocks left in plain-text parts ("p, span { font-size: 13px; }").
    text = re.sub(r"[^{}\n]{0,200}\{[^{}]*:[^{}]*\}", " ", text)
    text = _LONG_URL_RE.sub(lambda m: f"<{m.group(2)} link>", text)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    out, blank = [], 0
    for ln in lines:
        if not ln:
            blank += 1
            if blank == 1 and out:
                out.append("")
            continue
        blank = 0
        out.append(ln)
    return "\n".join(out).strip()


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


def sent_without_reply(min_days: int = 3, max_days: int = 14, account: str = "",
                       hub=None, limit: int = 30) -> tuple[list[dict], str]:
    """Threads where the user's own message is still the last one, sent between
    ``min_days`` and ``max_days`` ago (Phase 20.5). Each: thread_id, to, subject,
    date, snippet."""
    hub = route(hub=hub)
    res = _call(hub, "GET", "/gmail/v1/users/me/messages",
                query={"q": f"in:sent newer_than:{int(max_days)}d older_than:{int(min_days)}d",
                       "maxResults": max(1, min(int(limit), 50))}, account=account)
    seen, out = set(), []
    for m in (res.get("json") or {}).get("messages") or []:
        tid = str(m.get("threadId") or "")
        if not tid or tid in seen:
            continue
        seen.add(tid)
        th = _call(hub, "GET", f"/gmail/v1/users/me/threads/{tid}",
                   query={"format": "metadata"}, account=account).get("json") or {}
        msgs = th.get("messages") or []
        if not msgs or "SENT" not in (msgs[-1].get("labelIds") or []):
            continue                                   # someone replied after you
        h = _headers(msgs[-1].get("payload") or {})
        to = h.get("to", "")
        if not to or "noreply" in to.lower() or "no-reply" in to.lower():
            continue
        out.append({"thread_id": tid, "to": to, "subject": h.get("subject", "(no subject)"),
                    "date": h.get("date", ""), "snippet": clean_text(str(msgs[-1].get("snippet") or ""))})
    return out, res.get("account", "")


def recent_mail(days: int = 1, account: str = "", hub=None, limit: int = 25) -> tuple[list[dict], str]:
    """Inbox and sent mail from the last ``days`` (Phase 20.6), each with a cleaned
    body excerpt: id, from, to, subject, date, sent, text."""
    hub = route(hub=hub)
    res = _call(hub, "GET", "/gmail/v1/users/me/messages",
                query={"q": f"newer_than:{int(days)}d (in:inbox OR in:sent) -category:promotions "
                            "-category:social", "maxResults": max(1, min(int(limit), 50))},
                account=account)
    out = []
    for m in (res.get("json") or {}).get("messages") or []:
        mid = str(m.get("id") or "")
        if not mid:
            continue
        msg = _call(hub, "GET", f"/gmail/v1/users/me/messages/{mid}", query={"format": "full"},
                    account=account).get("json") or {}
        payload = msg.get("payload") or {}
        h = _headers(payload)
        out.append({"id": mid, "from": h.get("from", ""), "to": h.get("to", ""),
                    "subject": h.get("subject", ""), "date": h.get("date", ""),
                    "sent": "SENT" in (msg.get("labelIds") or []),
                    "text": _body_text(payload)[:1500]})
    return out, res.get("account", "")


#: Gmail search for bills and statements (Phase 20.3 brief).
BILL_QUERY = ('newer_than:30d -in:sent (subject:(bill OR invoice OR statement OR "payment due" '
              'OR "due date" OR "amount due" OR premium OR renewal) OR "amount due" OR "due date" '
              'OR "payment due") -category:promotions -category:social')


def bill_mail(days: int = 30, account: str = "", hub=None, limit: int = 20) -> tuple[list[dict], str]:
    """Recent bill / statement mail with its text, for due-date parsing: id,
    from, subject, date, text."""
    hub = route(hub=hub)
    q = BILL_QUERY.replace("newer_than:30d", f"newer_than:{int(days)}d")
    res = _call(hub, "GET", "/gmail/v1/users/me/messages",
                query={"q": q, "maxResults": max(1, min(int(limit), 50))}, account=account)
    out = []
    for m in (res.get("json") or {}).get("messages") or []:
        mid = str(m.get("id") or "")
        if not mid:
            continue
        msg = _call(hub, "GET", f"/gmail/v1/users/me/messages/{mid}", query={"format": "full"},
                    account=account).get("json") or {}
        payload = msg.get("payload") or {}
        h = _headers(payload)
        out.append({"id": mid, "from": h.get("from", ""), "subject": h.get("subject", ""),
                    "date": h.get("date", ""), "text": _body_text(payload)[:4000]})
    return out, res.get("account", "")


def gmail_send(to: str, subject: str, body: str, account: str = "", hub=None) -> tuple[dict, str]:
    hub = route(write=True, hub=hub)
    msg = EmailMessage()
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body or "")
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii").rstrip("=")
    res = _call(hub, "POST", "/gmail/v1/users/me/messages/send", body={"raw": raw}, account=account)
    return res.get("json") or {}, res.get("account", "")


def _raw_mail(to: str, subject: str, body: str) -> str:
    msg = EmailMessage()
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body or "")
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii").rstrip("=")


def gmail_draft_create(to: str, subject: str, body: str, account: str = "", hub=None) -> tuple[dict, str]:
    """Phase 23.6: a mail is first saved as a draft and sent when its undo window
    closes (Gmail's own "Undo send" works the same way). If the app stops in the
    window, the mail stays in Drafts instead of being lost."""
    hub = route(write=True, hub=hub)
    res = _call(hub, "POST", "/gmail/v1/users/me/drafts",
                body={"message": {"raw": _raw_mail(to, subject, body)}}, account=account)
    return res.get("json") or {}, res.get("account", "")


def gmail_draft_send(draft_id: str, account: str = "", hub=None) -> dict:
    hub = route(write=True, hub=hub)
    return _call(hub, "POST", "/gmail/v1/users/me/drafts/send", body={"id": draft_id},
                 account=account).get("json") or {}


def gmail_draft_delete(draft_id: str, account: str = "", hub=None) -> None:
    hub = route(write=True, hub=hub)
    _call(hub, "DELETE", f"/gmail/v1/users/me/drafts/{draft_id}", account=account)


def calendar_delete(event_id: str, account: str = "", hub=None) -> None:
    """Phase 23.6: the undo of :func:`calendar_create`."""
    hub = route(write=True, hub=hub)
    _call(hub, "DELETE", f"/calendar/v3/calendars/primary/events/{event_id}", account=account)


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
        en = e.get("end") or {}
        events.append({"start": st.get("dateTime") or st.get("date") or "",
                       "end": en.get("dateTime") or en.get("date") or "",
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
