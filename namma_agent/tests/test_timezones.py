"""Tests for the stdlib zoneinfo time-zone conversion tool (namma_agent/tools/timezones.py)."""
from __future__ import annotations

from zoneinfo import available_timezones

import pytest

from namma_agent.core.tools import ToolRegistry
from namma_agent.tools import load_tools
from namma_agent.tools import timezones as tz_mod

_HAS_TZDB = bool(available_timezones())
_skip_no_tzdb = pytest.mark.skipif(
    not _HAS_TZDB,
    reason="system IANA tzdata is unavailable on this runner",
)


@pytest.fixture()
def reg() -> ToolRegistry:
    r = ToolRegistry()
    with r.categorize("timezones"):
        tz_mod.register(r)
    return r


def test_convert_time_discovered_in_toolsets():
    r = load_tools(ToolRegistry())
    spec = r.get("convert_time")
    assert spec is not None
    assert spec.category == "timezones"
    assert not spec.destructive


@_skip_no_tzdb
def test_basic_iana_conversion_and_multiple_targets(reg: ToolRegistry):
    res = reg.execute("convert_time", {
        "time": "2026-01-15T18:00",
        "from_zone": "Asia/Kolkata",
        "to_zones": ["America/Los_Angeles", "Europe/Berlin", "Asia/Tokyo", "UTC"],
    })
    assert res.ok
    convs = {c["zone"]: c for c in res.data["conversions"]}
    assert "2026-01-15 04:30" in convs["America/Los_Angeles"]["formatted"]
    assert convs["America/Los_Angeles"]["offset"] == "-0800"
    assert "2026-01-15 13:30" in convs["Europe/Berlin"]["formatted"]
    assert convs["Europe/Berlin"]["offset"] == "+0100"
    assert "2026-01-15 21:30" in convs["Asia/Tokyo"]["formatted"]
    assert "2026-01-15 12:30" in convs["UTC"]["formatted"]


@_skip_no_tzdb
def test_dublin_and_jerusalem_iana_zones(reg: ToolRegistry):
    res = reg.execute("convert_time", {
        "time": "2026-07-15T12:00",
        "from_zone": "Europe/Dublin",
        "to_zones": ["Asia/Jerusalem", "UTC"],
    })
    assert res.ok
    convs = {c["zone"]: c for c in res.data["conversions"]}
    assert convs["Asia/Jerusalem"]["offset"] == "+0300"
    assert convs["UTC"]["offset"] == "+0000"


@_skip_no_tzdb
def test_daylight_saving_offset_shifts(reg: ToolRegistry):
    winter = reg.execute("convert_time", {
        "time": "2026-01-15T18:00",
        "from_zone": "Asia/Kolkata",
        "to_zones": ["America/Los_Angeles", "Europe/Berlin"],
    })
    summer = reg.execute("convert_time", {
        "time": "2026-07-15T18:00",
        "from_zone": "Asia/Kolkata",
        "to_zones": ["America/Los_Angeles", "Europe/Berlin"],
    })
    assert winter.ok and summer.ok
    assert {c["zone"]: c["offset"] for c in winter.data["conversions"]} == {
        "America/Los_Angeles": "-0800",
        "Europe/Berlin": "+0100",
    }
    assert {c["zone"]: c["offset"] for c in summer.data["conversions"]} == {
        "America/Los_Angeles": "-0700",
        "Europe/Berlin": "+0200",
    }


@_skip_no_tzdb
def test_am_pm_midnight_and_noon(reg: ToolRegistry):
    evening = reg.execute("convert_time", {"time": "6:00 PM", "from_zone": "Asia/Kolkata", "to_zones": ["UTC"]})
    midnight = reg.execute("convert_time", {"time": "12:00 AM", "from_zone": "Asia/Kolkata", "to_zones": ["UTC"]})
    noon = reg.execute("convert_time", {"time": "12:00 PM", "from_zone": "Asia/Kolkata", "to_zones": ["UTC"]})
    assert evening.ok and "18:00" in evening.data["source"]["formatted"]
    assert midnight.ok and "00:00" in midnight.data["source"]["formatted"]
    assert noon.ok and "12:00" in noon.data["source"]["formatted"]


def test_ambiguous_abbreviations_require_clarification(reg: ToolRegistry):
    for abbr in ("IST", "CST", "PST", "CET"):
        res = reg.execute("convert_time", {
            "time": "18:00",
            "from_zone": abbr,
            "to_zones": ["UTC"],
        })
        assert not res.ok
        assert "ambiguous" in res.error


def test_invalid_clock_inputs_rejected_before_conversion(reg: ToolRegistry):
    for bad_time in ("25:00", "0:00 PM", "13:00 PM", "12:60 AM", "not-a-time"):
        res = reg.execute("convert_time", {
            "time": bad_time,
            "from_zone": "UTC",
            "to_zones": ["UTC"],
        })
        assert not res.ok


def test_naive_iso_requires_from_zone(reg: ToolRegistry):
    res = reg.execute("convert_time", {
        "time": "2026-07-15T18:00",
        "from_zone": "",
        "to_zones": ["UTC"],
    })
    assert not res.ok
    assert "from_zone" in res.error


@_skip_no_tzdb
def test_iso_with_explicit_offset_preserves_instant(reg: ToolRegistry):
    res = reg.execute("convert_time", {
        "time": "2026-07-15T18:00+05:30",
        "from_zone": "Asia/Kolkata",
        "to_zones": ["UTC"],
    })
    assert res.ok
    assert "2026-07-15 12:30" in res.data["conversions"][0]["formatted"]


@_skip_no_tzdb
def test_dst_nonexistent_spring_forward_rejected(reg: ToolRegistry):
    res = reg.execute("convert_time", {
        "time": "2026-03-08T02:30",
        "from_zone": "America/New_York",
        "to_zones": ["UTC"],
    })
    assert not res.ok
    assert "nonexistent" in res.error


@_skip_no_tzdb
def test_dst_ambiguous_fall_back_requests_clarification_and_accepts_fold(reg: ToolRegistry):
    ambig = reg.execute("convert_time", {
        "time": "2026-11-01T01:30",
        "from_zone": "America/New_York",
        "to_zones": ["UTC"],
    })
    assert not ambig.ok
    assert "ambiguous" in ambig.error

    first = reg.execute("convert_time", {
        "time": "2026-11-01T01:30",
        "from_zone": "America/New_York",
        "to_zones": ["UTC"],
        "fold": 0,
    })
    second = reg.execute("convert_time", {
        "time": "2026-11-01T01:30",
        "from_zone": "America/New_York",
        "to_zones": ["UTC"],
        "fold": 1,
    })
    assert first.ok and second.ok
    assert "05:30" in first.data["conversions"][0]["formatted"]
    assert "06:30" in second.data["conversions"][0]["formatted"]


@_skip_no_tzdb
def test_unknown_zone_returns_clear_error(reg: ToolRegistry):
    res = reg.execute("convert_time", {
        "time": "18:00",
        "from_zone": "Invalid/Zone",
        "to_zones": ["UTC"],
    })
    assert not res.ok
    assert "unknown time zone" in res.error


def test_available_timezones_cached_and_missing_tzdb_handled(reg: ToolRegistry, monkeypatch: pytest.MonkeyPatch):
    tz_mod._cached_available_timezones.cache_clear()
    calls = 0

    def _fake_avail():
        nonlocal calls
        calls += 1
        return set()

    monkeypatch.setattr(tz_mod, "available_timezones", _fake_avail)
    res1 = reg.execute("convert_time", {"time": "18:00", "from_zone": "Invalid/Zone", "to_zones": ["UTC"]})
    res2 = reg.execute("convert_time", {"time": "18:00", "from_zone": "Invalid/Zone2", "to_zones": ["UTC"]})
    assert not res1.ok and "tzdata" in res1.error
    assert not res2.ok and "tzdata" in res2.error
    assert calls == 1
    tz_mod._cached_available_timezones.cache_clear()
