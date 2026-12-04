"""convert_time — time-zone conversion, stdlib zoneinfo only."""
from __future__ import annotations

from zoneinfo import ZoneInfoNotFoundError

import pytest

from namma_agent.core.tools import ToolRegistry
from namma_agent.tools import load_tools
from namma_agent.tools import timezones as tz_mod


@pytest.fixture
def reg():
    return load_tools(ToolRegistry())


def test_registered(reg):
    assert "convert_time" in reg
    tool = reg.get("convert_time")
    assert tool.category == "timezones"
    assert not tool.destructive


def test_fixed_conversion(reg):
    r = reg.execute("convert_time", {
        "time": "2026-01-15T18:00",
        "from_zone": "Asia/Kolkata",
        "to_zones": ["America/Los_Angeles"],
    })
    assert r.ok, r.error
    assert "04:30 PST on Thu 2026-01-15" in r.content
    assert "18:00 IST on Thu 2026-01-15" in r.content
    assert r.data["conversions"][0]["time"] == "2026-01-15T04:30:00-08:00"


def test_daylight_saving_date(reg):
    # July: Los Angeles is on PDT (UTC-7), not PST (UTC-8).
    r = reg.execute("convert_time", {
        "time": "2026-07-15T18:00",
        "from_zone": "IST",
        "to_zones": ["PDT"],
    })
    assert r.ok, r.error
    assert "05:30 PDT on Wed 2026-07-15" in r.content
    assert r.data["conversions"][0]["time"] == "2026-07-15T05:30:00-07:00"


def test_abbreviation_mapping(reg):
    r = reg.execute("convert_time", {
        "time": "2026-01-15T18:00",
        "from_zone": "IST",
        "to_zones": ["CET"],
    })
    assert r.ok, r.error
    assert "13:30 CET on Thu 2026-01-15" in r.content
    assert r.data["from"]["zone"] == "Asia/Kolkata"
    assert r.data["conversions"][0]["zone"] == "Europe/Paris"


def test_multiple_targets(reg):
    r = reg.execute("convert_time", {
        "time": "2026-01-15T18:00",
        "from_zone": "Asia/Kolkata",
        "to_zones": ["UTC", "America/New_York"],
    })
    assert r.ok, r.error
    assert len(r.data["conversions"]) == 2
    assert r.data["conversions"][0]["time"] == "2026-01-15T12:30:00+00:00"
    assert r.data["conversions"][1]["time"] == "2026-01-15T07:30:00-05:00"


def test_time_only_uses_today(reg):
    r = reg.execute("convert_time", {
        "time": "18:00",
        "from_zone": "Asia/Kolkata",
        "to_zones": ["UTC"],
    })
    assert r.ok, r.error
    assert "18:00 IST on" in r.content
    assert r.data["conversions"][0]["time"].endswith("T12:30:00+00:00")


def test_default_time_is_now(reg):
    r = reg.execute("convert_time", {
        "from_zone": "Asia/Kolkata",
        "to_zones": ["UTC"],
    })
    assert r.ok, r.error
    assert r.data["from"]["time"]


def test_aware_iso_datetime_keeps_its_zone(reg):
    r = reg.execute("convert_time", {
        "time": "2026-01-15T18:00+05:30",
        "from_zone": "UTC",
        "to_zones": ["America/Los_Angeles"],
    })
    assert r.ok, r.error
    assert r.data["conversions"][0]["time"] == "2026-01-15T04:30:00-08:00"


def test_unknown_source_zone_error(reg):
    r = reg.execute("convert_time", {
        "time": "2026-01-15T18:00",
        "from_zone": "Mars/Olympus",
        "to_zones": ["UTC"],
    })
    assert not r.ok and "unknown time zone" in r.error


def test_unknown_target_zone_error(reg):
    r = reg.execute("convert_time", {
        "time": "2026-01-15T18:00",
        "from_zone": "UTC",
        "to_zones": ["Nowhere/Special"],
    })
    assert not r.ok and "unknown time zone" in r.error


def test_bad_time_error(reg):
    r = reg.execute("convert_time", {
        "time": "not a time",
        "from_zone": "UTC",
        "to_zones": ["UTC"],
    })
    assert not r.ok and "could not understand the time" in r.error


def test_missing_zones_error(reg):
    assert not reg.execute("convert_time", {"to_zones": ["UTC"]}).ok
    assert not reg.execute("convert_time", {"from_zone": "UTC"}).ok
    assert not reg.execute("convert_time", {"from_zone": "UTC", "to_zones": []}).ok


def test_missing_tzdata_error(reg, monkeypatch):
    def _no_zones(name):
        raise ZoneInfoNotFoundError(f"No time zone found with key {name}")

    monkeypatch.setattr(tz_mod, "ZoneInfo", _no_zones)
    r = reg.execute("convert_time", {
        "time": "2026-01-15T18:00",
        "from_zone": "Asia/Kolkata",
        "to_zones": ["UTC"],
    })
    assert not r.ok and "tzdata" in r.error
