"""Time-zone conversion tool — stdlib ``zoneinfo`` + ``datetime`` only."""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from namma_agent.core.tools import ToolRegistry, ToolResult

# Ambiguous abbreviations mapped to their possible IANA meanings for clarification.
_AMBIGUOUS_ABBRS: dict[str, tuple[str, ...]] = {
    "IST": (
        "Asia/Kolkata (India Standard Time)",
        "Europe/Dublin (Irish Standard Time)",
        "Asia/Jerusalem (Israel Standard Time)",
    ),
    "CST": (
        "America/Chicago (Central Standard Time)",
        "Asia/Shanghai (China Standard Time)",
        "America/Havana (Cuba Standard Time)",
    ),
    "PST": (
        "America/Los_Angeles (Pacific Standard Time)",
        "Asia/Manila (Philippine Standard Time)",
    ),
    "PDT": ("America/Los_Angeles (Pacific Daylight Time)",),
    "EST": (
        "America/New_York (Eastern Standard Time)",
        "Australia/Sydney (Australian Eastern Standard Time)",
    ),
    "EDT": ("America/New_York (Eastern Daylight Time)",),
    "MST": ("America/Denver (Mountain Standard Time)",),
    "MDT": ("America/Denver (Mountain Daylight Time)",),
    "CDT": ("America/Chicago (Central Daylight Time)",),
    "BST": (
        "Europe/London (British Summer Time)",
        "Asia/Dhaka (Bangladesh Standard Time)",
    ),
    "AST": (
        "America/Halifax (Atlantic Standard Time)",
        "Asia/Riyadh (Arabia Standard Time)",
    ),
    "CET": ("Europe/Berlin (Central European Time)",),
    "CEST": ("Europe/Berlin (Central European Summer Time)",),
}

# Only universally unambiguous non-IANA aliases are accepted directly.
_UNAMBIGUOUS_ALIASES: dict[str, str] = {
    "UTC": "UTC",
    "Z": "UTC",
    "GMT": "GMT",
}

_TIME_ONLY_RE = re.compile(
    r"^\s*(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?\s*(am|pm)?\s*$",
    re.IGNORECASE,
)


@lru_cache(maxsize=1)
def _cached_available_timezones() -> frozenset[str]:
    """Cache available_timezones() so repeated invalid lookups do not re-scan disk."""
    return frozenset(available_timezones())


def _has_tzdb() -> bool:
    return bool(_cached_available_timezones())


def _resolve_zone(name: str) -> ZoneInfo:
    raw = (name or "").strip()
    if not raw:
        raise ValueError("time zone name is required")

    upper = raw.upper()
    if upper in _AMBIGUOUS_ABBRS:
        options = ", ".join(_AMBIGUOUS_ABBRS[upper])
        raise ValueError(
            f"ambiguous time zone abbreviation {raw!r}; please specify an IANA time zone "
            f"(possible meanings: {options})"
        )

    target = _UNAMBIGUOUS_ALIASES.get(upper, raw)
    if not _has_tzdb():
        raise RuntimeError(
            "time zone database is unavailable; install tzdata (pip install tzdata)"
        )
    try:
        return ZoneInfo(target)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(
            f"unknown time zone {raw!r}; use a valid IANA identifier such as 'Asia/Kolkata' or 'America/New_York'"
        ) from exc


def _resolve_local_datetime(naive_dt: datetime, tz: ZoneInfo, fold: int | None = None) -> datetime:
    """Validate a naive wall-clock datetime in ``tz`` via UTC round-tripping.

    Rejects nonexistent spring-forward gap times and requests clarification for
    ambiguous fall-back overlap times unless ``fold`` (0 or 1) is supplied.
    """
    wall = (
        naive_dt.year,
        naive_dt.month,
        naive_dt.day,
        naive_dt.hour,
        naive_dt.minute,
        naive_dt.second,
        naive_dt.microsecond,
    )
    dt0 = naive_dt.replace(tzinfo=tz, fold=0)
    dt1 = naive_dt.replace(tzinfo=tz, fold=1)
    u0 = dt0.astimezone(timezone.utc)
    u1 = dt1.astimezone(timezone.utc)
    r0 = u0.astimezone(tz)
    r1 = u1.astimezone(tz)
    r0_wall = (r0.year, r0.month, r0.day, r0.hour, r0.minute, r0.second, r0.microsecond)
    r1_wall = (r1.year, r1.month, r1.day, r1.hour, r1.minute, r1.second, r1.microsecond)

    valid0 = r0_wall == wall
    valid1 = r1_wall == wall

    if not valid0 and not valid1:
        raise ValueError(
            f"nonexistent local time {naive_dt.strftime('%Y-%m-%d %H:%M:%S')} in {tz.key} "
            "(falls inside a DST spring-forward gap)"
        )

    if valid0 and valid1 and u0 != u1:
        if fold in (0, 1):
            return dt0 if fold == 0 else dt1
        raise ValueError(
            f"ambiguous local time {naive_dt.strftime('%Y-%m-%d %H:%M:%S')} in {tz.key} "
            f"(occurs twice during DST fall-back: {dt0.strftime('%z')} with fold=0 or "
            f"{dt1.strftime('%z')} with fold=1); please clarify which occurrence you mean"
        )

    return dt0 if valid0 else dt1


def _parse_clock_time(raw: str) -> tuple[int, int, int]:
    m = _TIME_ONLY_RE.match(raw)
    if not m:
        raise ValueError(f"invalid time format: {raw!r}")

    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    second = int(m.group(3) or 0)
    ampm = (m.group(4) or "").lower()

    if not (0 <= minute < 60):
        raise ValueError(f"invalid minute {minute} in {raw!r}; must be 00-59")
    if not (0 <= second < 60):
        raise ValueError(f"invalid second {second} in {raw!r}; must be 00-59")

    if ampm:
        if not (1 <= hour <= 12):
            raise ValueError(
                f"invalid 12-hour value {hour} in {raw!r}; hour must be between 1 and 12"
            )
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
    else:
        if not (0 <= hour <= 23):
            raise ValueError(
                f"invalid 24-hour value {hour} in {raw!r}; hour must be between 00 and 23"
            )

    return hour, minute, second


def _parse_time(
    raw: str | None,
    src_tz: ZoneInfo,
    ref_date: date | None = None,
    fold: int | None = None,
) -> datetime:
    text = (raw or "").strip()
    if not text or text.lower() == "now":
        return datetime.now(src_tz)

    if _TIME_ONLY_RE.match(text):
        hour, minute, second = _parse_clock_time(text)
        d = ref_date or datetime.now(src_tz).date()
        naive_dt = datetime(d.year, d.month, d.day, hour, minute, second)
        return _resolve_local_datetime(naive_dt, src_tz, fold=fold)

    iso_text = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(iso_text)
    except ValueError as exc:
        raise ValueError(
            f"could not parse time {raw!r}; use 'HH:MM', '6:00 PM', or ISO 'YYYY-MM-DDTHH:MM'"
        ) from exc

    if dt.tzinfo is not None:
        return dt.astimezone(src_tz)
    return _resolve_local_datetime(dt, src_tz, fold=fold)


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

    fold_raw = args.get("fold")
    fold: int | None = None
    if fold_raw is not None:
        if fold_raw not in (0, 1):
            return ToolResult(ok=False, content="", error="'fold' must be 0 or 1")
        fold = int(fold_raw)

    try:
        src_tz = _resolve_zone(from_raw)
        dst_zones = [(z, _resolve_zone(z)) for z in to_list]
        src_dt = _parse_time(args.get("time"), src_tz, fold=fold)
    except (RuntimeError, ValueError) as exc:
        return ToolResult(ok=False, content="", error=str(exc))

    conversions = []
    lines = [f"Source ({src_tz.key}): {_format_dt(src_dt)}"]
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
        "Convert a time or datetime from one IANA time zone (or UTC/GMT) to one or more target time zones.",
        {
            "type": "object",
            "properties": {
                "time": {
                    "type": "string",
                    "description": "Time to convert, e.g. '18:00', '6:00 PM', '2026-07-15T18:00', '2026-07-15T18:00+05:30', or 'now' (default 'now').",
                },
                "from_zone": {
                    "type": "string",
                    "description": "Source IANA time zone (e.g. 'Asia/Kolkata', 'America/New_York') or 'UTC'.",
                },
                "to_zones": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Target IANA time zones, e.g. ['America/Los_Angeles', 'Europe/Berlin', 'UTC'].",
                },
                "fold": {
                    "type": "integer",
                    "enum": [0, 1],
                    "description": "Optional DST overlap disambiguation: 0 for first occurrence, 1 for second.",
                },
            },
            "required": ["from_zone", "to_zones"],
        },
        _convert_time,
    )
