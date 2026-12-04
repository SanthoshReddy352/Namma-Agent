"""Time-zone conversion tool — "What time is 6 pm IST in San Francisco?"

Stdlib only: ``zoneinfo`` + ``datetime``. No network, no new dependency.

On Windows ``zoneinfo`` needs the ``tzdata`` package; when even ``UTC`` cannot
be loaded the tool says so plainly ("install tzdata") instead of crashing.
"""
from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from namma_agent.core.tools import ToolRegistry, ToolResult

# Common abbreviations the model (and people) actually use. IST is ambiguous
# in the wild (India / Ireland / Israel) — here it means India, matching the
# "6 pm IST" example in the issue this tool was built for.
_ABBREVIATIONS = {
    "UTC": "UTC",
    "GMT": "Europe/London",
    "BST": "Europe/London",
    "IST": "Asia/Kolkata",
    "CET": "Europe/Paris",
    "CEST": "Europe/Paris",
    "EST": "America/New_York",
    "EDT": "America/New_York",
    "CST": "America/Chicago",
    "CDT": "America/Chicago",
    "MST": "America/Denver",
    "MDT": "America/Denver",
    "PST": "America/Los_Angeles",
    "PDT": "America/Los_Angeles",
    "JST": "Asia/Tokyo",
    "AEST": "Australia/Sydney",
    "AEDT": "Australia/Sydney",
}

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")


def _tzdata_missing() -> bool:
    """True when no zone data loads at all — the missing-tzdata case."""
    try:
        ZoneInfo("UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return True
    return False


def _resolve_zone(name: str) -> tuple[ZoneInfo, str] | str:
    """Resolve an IANA name or a common abbreviation to a ZoneInfo.

    Returns ``(zone, display_name)`` on success, or an error string.
    """
    raw = (name or "").strip()
    if not raw:
        return "a time zone is required (an IANA name like 'Asia/Kolkata' or an abbreviation like 'IST')"
    iana = _ABBREVIATIONS.get(raw.upper(), raw)
    try:
        return ZoneInfo(iana), iana
    except (ZoneInfoNotFoundError, ValueError):
        if _tzdata_missing():
            return (
                "time zone data is missing on this computer — install the tzdata "
                "package (pip install tzdata) and try again"
            )
        return f"unknown time zone {raw!r} — use an IANA name like 'Asia/Kolkata' or a common abbreviation like 'IST'"


def _parse_time(value: str | None, from_zone: ZoneInfo) -> datetime | str:
    """Parse ``HH:MM`` / ``HH:MM:SS`` (today, in from_zone) or an ISO datetime.

    Returns an aware datetime, or an error string.
    """
    if value is None or not str(value).strip():
        return datetime.now(from_zone)
    text = str(value).strip()
    match = _TIME_RE.match(text)
    if match:
        hour, minute, second = int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)
        if hour > 23 or minute > 59 or second > 59:
            return f"could not understand the time {text!r} — use HH:MM or an ISO datetime like '2026-01-15T18:00'"
        return datetime.now(from_zone).replace(hour=hour, minute=minute, second=second, microsecond=0)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return f"could not understand the time {text!r} — use HH:MM or an ISO datetime like '2026-01-15T18:00'"
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=from_zone)
    return parsed


def _describe(moment: datetime, zone_name: str) -> str:
    """'18:00 IST on Thu 2026-01-15 (Asia/Kolkata)' — the bit the model reads."""
    return f"{moment.strftime('%H:%M %Z on %a %Y-%m-%d')} ({zone_name})"


def _convert_time(args: dict) -> ToolResult:
    from_zone_arg = args.get("from_zone")
    to_zones_arg = args.get("to_zones")
    if not from_zone_arg:
        return ToolResult(ok=False, content="", error="from_zone is required, e.g. 'IST' or 'Asia/Kolkata'")
    if not to_zones_arg:
        return ToolResult(ok=False, content="", error="to_zones is required, e.g. ['America/Los_Angeles']")

    resolved_from = _resolve_zone(str(from_zone_arg))
    if isinstance(resolved_from, str):
        return ToolResult(ok=False, content="", error=resolved_from)
    from_zone, from_name = resolved_from

    targets = to_zones_arg if isinstance(to_zones_arg, list) else [to_zones_arg]
    if not targets or any(not str(t).strip() for t in targets):
        return ToolResult(ok=False, content="", error="to_zones needs at least one time zone")

    moment = _parse_time(args.get("time"), from_zone)
    if isinstance(moment, str):
        return ToolResult(ok=False, content="", error=moment)
    # An ISO datetime that already carries a zone wins over from_zone.
    if moment.tzinfo is not from_zone:
        from_zone, from_name = moment.tzinfo, str(moment.tzinfo)

    conversions = []
    for target in targets:
        resolved = _resolve_zone(str(target))
        if isinstance(resolved, str):
            return ToolResult(ok=False, content="", error=resolved)
        zone, zone_name = resolved
        converted = moment.astimezone(zone)
        conversions.append({"zone": zone_name, "time": converted.isoformat(), "label": _describe(converted, zone_name)})

    source = _describe(moment, from_name)
    if len(conversions) == 1:
        content = f"{source} is {conversions[0]['label']}."
    else:
        lines = "\n".join(f"- {c['label']}" for c in conversions)
        content = f"{source} is:\n{lines}"
    return ToolResult(ok=True, content=content, data={"from": {"zone": from_name, "time": moment.isoformat()}, "conversions": conversions})


def register(registry: ToolRegistry) -> None:
    registry.register("convert_time", "Convert a time between time zones (stdlib zoneinfo).", {
        "type": "object",
        "properties": {
            "time": {"type": "string",
                     "description": "time to convert: 'HH:MM' (today) or an ISO datetime like '2026-01-15T18:00'; default now"},
            "from_zone": {"type": "string",
                          "description": "source zone: IANA name like 'Asia/Kolkata' or abbreviation like 'IST'"},
            "to_zones": {"type": "array", "items": {"type": "string"},
                         "description": "target zone(s): IANA names or abbreviations, e.g. ['America/Los_Angeles']"},
        },
        "required": ["from_zone", "to_zones"],
    }, _convert_time)
