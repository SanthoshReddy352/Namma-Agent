"""Tests for the stdlib zoneinfo time-zone conversion tool (namma_agent/tools/timezones.py)."""
from __future__ import annotations

import pytest

from namma_agent.core.tools import ToolRegistry
from namma_agent.tools import load_tools
from namma_agent.tools import timezones as tz_mod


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


def test_fixed_conversion_ist_to_san_francisco_and_utc(reg: ToolRegistry):
    res = reg.execute("convert_time", {
        "time": "2026-01-15T18:00",
        "from_zone": "IST",
        "to_zones": ["America/Los_Angeles", "UTC"],
    })
    assert res.ok
    assert "2026-01-15 04:30" in res.content
    assert "2026-01-15 12:30" in res.content
    convs = {c["zone"]: c for c in res.data["conversions"]}
    assert convs["America/Los_Angeles"]["offset"] == "-0800"
    assert convs["UTC"]["offset"] == "+0000"


def test_daylight_saving_conversion_shifts_offset(reg: ToolRegistry):
    winter = reg.execute("convert_time", {
        "time": "2026-01-15T18:00",
        "from_zone": "Asia/Kolkata",
        "to_zones": ["America/Los_Angeles", "CET"],
    })
    summer = reg.execute("convert_time", {
        "time": "2026-07-15T18:00",
        "from_zone": "Asia/Kolkata",
        "to_zones": ["America/Los_Angeles", "CET"],
    })
    assert winter.ok and summer.ok
    w_convs = {c["zone"]: c for c in winter.data["conversions"]}
    s_convs = {c["zone"]: c for c in summer.data["conversions"]}
    # Los Angeles is UTC-8 in January (04:30) and UTC-7 in July (05:30)
    assert w_convs["America/Los_Angeles"]["offset"] == "-0800"
    assert s_convs["America/Los_Angeles"]["offset"] == "-0700"
    assert "2026-07-15 05:30" in summer.content
    # Berlin (CET/CEST) is UTC+1 in January and UTC+2 in July
    assert w_convs["Europe/Berlin"]["offset"] == "+0100"
    assert s_convs["Europe/Berlin"]["offset"] == "+0200"


def test_unknown_zone_returns_clear_error(reg: ToolRegistry):
    res = reg.execute("convert_time", {
        "time": "18:00",
        "from_zone": "Mars/Olympus_Mons",
        "to_zones": ["UTC"],
    })
    assert not res.ok
    assert "unknown time zone" in res.error


def test_missing_tzdata_returns_install_hint(reg: ToolRegistry, monkeypatch: pytest.MonkeyPatch):
    from zoneinfo import ZoneInfoNotFoundError

    def _missing_zone(_key: str):
        raise ZoneInfoNotFoundError(_key)

    monkeypatch.setattr(tz_mod, "ZoneInfo", _missing_zone)
    monkeypatch.setattr(tz_mod, "available_timezones", lambda: set())
    res = reg.execute("convert_time", {
        "time": "18:00",
        "from_zone": "UTC",
        "to_zones": ["Asia/Kolkata"],
    })
    assert not res.ok
    assert "tzdata" in res.error
