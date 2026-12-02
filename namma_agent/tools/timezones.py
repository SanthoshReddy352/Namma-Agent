"""Time-zone conversion tool — stdlib ``zoneinfo`` + ``datetime`` only."""
from __future__ import annotations

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from namma_agent.core.tools import ToolRegistry, ToolResult

# Common abbreviations mapped to canonical IANA time zones.
_ABBR_TO_IANA: dict[str, str] = {
    "UTC": "UTC",
    "GMT": "Etc/GMT",
    "IST": "Asia/Kolkata",
    "PST": "America/Los_Angeles",
    "PDT": "America/Los_Angeles",
    "MST": "America/Denver",
    "MDT": "America/Denver",
    "CST": "America/Chicago",
    "CDT": "America/Chicago",
    "EST": "America/New_York",
    "EDT": "America/New_York",
    "BST": "Europe/London",
    "CET": "Europe/Berlin",
    "CEST": "Europe/Berlin",
    "EET": "Europe/Athens",
    "EEST": "Europe/Athens",
    "JST": "Asia/Tokyo",
    "KST": "Asia/Seoul",
    "SGT": "Asia/Singapore",
    "HKT": "Asia/Hong_Kong",
    "AEST": "Australia/Sydney",
    "AEDT": "Australia/Sydney",
    "NZST": "Pacific/Auckland",
    "NZDT": "Pacific/Auckland",
}

_TIME_ONLY_RE = re.compile(
    r"^\s*(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?\s*(am|pm)?\s*$",
    re.IGNORECASE,
)


def _resolve_zone(name: str) -> ZoneInfo:
    raw = (name or "").strip()
    if not raw:
        raise ValueError("time zone name is required")
    target = _ABBR_TO_IANA.get(raw.upper(), raw)
    try:
        return ZoneInfo(target)
    except ZoneInfoNotFoundError as exc:
        if not available_timezones():
            raise RuntimeError(
                "time zone database is missing; install tzdata (pip install tzdata)"
            ) from exc
        raise ValueError(f"unknown time zone: {raw!r}") from exc


def _parse_time(raw: str | None, src_tz: ZoneInfo, ref_date: date | None = None) -> datetime:
    text = (raw or "").strip()
    if not text or text.lower() == "now":
        return datetime.now(src_tz)

    m = _TIME_ONLY_RE.match(text)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        second = int(m.group(3) or 0)
        ampm = (m.group(4) or "").lower()
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        if not (0 <= hour < 24 and 0 <= minute < 60 and 0 <= second < 60):
            raise ValueError(f"invalid time: {raw!r}")
        d = ref_date or datetime.now(src_tz).date()
        return datetime(d.year, d.month, d.day, hour, minute, second, tzinfo=src_tz)

    iso_text = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(iso_text)
    except ValueError as exc:
        raise ValueError(
            f"could not parse time {raw!r}; use 'HH:MM', '6:00 PM', or ISO 'YYYY-MM-DDTHH:MM'"
        ) from exc

    if dt.tzinfo is None:
        return dt.replace(tzinfo=src_tz)
    return dt.astimezone(src_tz)


def _format_dt(dt: datetime) -> str:
    abbr = dt.tzname() or ""
    off = dt.strftime("%z")
    off_fmt = f"UTC{off[:3]}:{off[3:]}" if len(off) == 5 else "UTC"
    label = f"{abbr} ({off_fmt})" if abbr and abbr != off_fmt else off_fmt
    return f"{dt.strftime('%Y-%m-%d %H:%M')} {label}".strip()


def _convert_time(args: dict) -> ToolResult:
    from_raw = (args.get("from_zone") or "").strip()
    if not from_raw:
        return ToolResult(ok=False, content="", error="'from_zone' is required")

    to_raw = args.get("to_zones")
    if isinstance(to_raw, str):
        to_list = [z.strip() for z in to_raw.split(",") if z.strip()]
    elif isinstance(to_raw, list):
        to_list = [str(z).strip() for z in to_raw if str(z).strip()]
    else:
        to_list = []
    if not to_list:
        return ToolResult(ok=False, content="", error="'to_zones' must be a non-empty list of time zones")

    try:
        src_tz = _resolve_zone(from_raw)
        dst_zones = [(z, _resolve_zone(z)) for z in to_list]
        src_dt = _parse_time(args.get("time"), src_tz)
    except RuntimeError as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    except ValueError as exc:
        return ToolResult(ok=False, content="", error=str(exc))

    conversions = []
    lines = [f"Source ({from_raw} -> {src_tz.key}): {_format_dt(src_dt)}"]
    for raw_label, tz in dst_zones:
        converted = src_dt.astimezone(tz)
        formatted = _format_dt(converted)
        lines.append(f"- {raw_label} ({tz.key}): {formatted}")
        conversions.append({
            "input_zone": raw_label,
            "zone": tz.key,
            "iso": converted.isoformat(),
            "formatted": formatted,
            "offset": converted.strftime("%z"),
            "tzname": converted.tzname(),
        })

    return ToolResult(
        ok=True,
        content="\n".join(lines),
        data={
            "source": {
                "input_zone": from_raw,
                "zone": src_tz.key,
                "iso": src_dt.isoformat(),
                "formatted": _format_dt(src_dt),
            },
            "conversions": conversions,
        },
    )


def register(registry: ToolRegistry) -> None:
    registry.register(
        "convert_time",
        "Convert a time or datetime from one time zone to one or more target time zones (supports IANA names like 'Asia/Kolkata' and abbreviations like 'IST', 'PST', 'CET').",
        {
            "type": "object",
            "properties": {
                "time": {
                    "type": "string",
                    "description": "Time to convert, e.g. '18:00', '6:00 PM', '2026-07-15T18:00', or 'now' (default 'now').",
                },
                "from_zone": {
                    "type": "string",
                    "description": "Source time zone (IANA name such as 'Asia/Kolkata' or abbreviation such as 'IST').",
                },
                "to_zones": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Target time zones, e.g. ['America/Los_Angeles', 'Europe/Berlin', 'UTC'].",
                },
            },
            "required": ["from_zone", "to_zones"],
        },
        _convert_time,
    )
