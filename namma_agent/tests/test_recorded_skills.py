"""Phase 21.8 (desktop): recorded skills — store, versions, step merging, browser record/replay."""

import base64
import json

import pytest

from namma_agent.core.recorded_skills import (
    RecordedSkill,
    RecordedSkillStore,
    Step,
    compile_events,
    fill,
    placeholders,
    slug,
)
from namma_agent.core.uia_recorder import parse_record_line, step_line


def test_typing_merges_and_passwords_stay_out():
    events = [
        {"action": "click", "target": {"role": "link", "name": "Sign in"}},
        {"action": "fill", "target": {"role": "textbox", "name": "Search"}, "value": "mi"},
        {"action": "fill", "target": {"role": "textbox", "name": "Search"}, "value": "milk"},
        {"action": "press", "target": {"role": "textbox", "name": "Search"}, "value": "Enter"},
        {"action": "fill", "target": {"role": "textbox", "name": "Search"}, "value": "milk"},   # change after Enter
        {"action": "skip"},
        {"action": "click", "target": {}},                                                      # no selector: dropped
        {"action": "goto", "value": "https://evil.example"},                                    # never from the page
        {"action": "click", "target": {"role": "button", "name": "Add to cart", "junk": "x"}},
    ]
    steps, skipped = compile_events(events, "browser", "https://shop.example/")
    assert skipped == 1
    assert [s.action for s in steps] == ["goto", "click", "fill", "press", "click"]
    assert steps[0].value == "https://shop.example/"
    assert steps[2].value == "milk"
    assert steps[4].target == {"role": "button", "name": "Add to cart"}


def test_desktop_events_keep_app_and_window():
    steps, _ = compile_events([{"action": "invoke", "target": {"name": "Two", "automation_id": "num2Button",
                                                              "control_type": "Button"},
                                "process": "CalculatorApp", "window": "Calculator"},
                               {"action": "click", "target": {"name": "x"}}], "desktop")
    assert len(steps) == 1 and steps[0].process == "CalculatorApp" and steps[0].window == "Calculator"
    assert steps[0].describe() == 'press Button "Two"'


def test_placeholders_fill_and_report_missing():
    assert fill("Deliver to {city} by {day}", {"city": "Mysuru"}) == ("Deliver to Mysuru by {day}", ["day"])
    sk = RecordedSkill("x", "browser", [Step("fill", {"name": "q"}, "{item}"), Step("fill", {"name": "n"}, "{qty} {item}")])
    assert placeholders(sk) == ["item", "qty"]


def test_store_keeps_every_version_and_repairs_one_step(tmp_path):
    store = RecordedSkillStore(tmp_path)
    sk = store.save(RecordedSkill("Order Usual!", "browser", [Step("goto", value="https://a.example"),
                                                             Step("click", {"role": "button", "name": "Buy"})]))
    assert sk.name == "order-usual" and sk.version == 1 and slug("Order Usual!") == "order-usual"
    v2 = store.repair("order usual", 1, {"role": "button", "name": "Buy now"}, note="button renamed")
    assert v2.version == 2 and store.versions("order-usual") == [1, 2]
    assert store.load("order-usual", 1).steps[1].target["name"] == "Buy"
    assert store.load("order-usual").steps[1].target["name"] == "Buy now"
    assert store.load("order-usual").note == "button renamed"
    with pytest.raises(IndexError):
        store.repair("order-usual", 9, {"name": "x"})
    with pytest.raises(KeyError):
        store.repair("nope", 0, {"name": "x"})
    assert store.names() == ["order-usual"]
    assert store.delete("order-usual") and store.names() == []


def test_uia_wire_format():
    line = step_line(Step("set_value", {"name": "To", "automation_id": "to", "control_type": "Edit"},
                          process="olk", window="New message"), "ravi@example.com")
    fields = [base64.b64decode(f).decode() for f in line.split("\t")]
    assert fields == ["set_value", "olk", "New message", "to", "To", "Edit", "ravi@example.com"]
    assert parse_record_line('{"action":"invoke","target":{"name":"Two"}}')["action"] == "invoke"
    assert parse_record_line("Add-Type: warning") is None


def test_skill_md_versions_on_update(tmp_path):
    from namma_agent.core.skills import SkillStore
    store = SkillStore(tmp_path)
    store.create("weekly-report", "When the owner asks for the weekly report", "1. Do A\n2. Do B")
    assert store.versions("weekly-report") == [1]
    store.update("weekly-report", body="1. Do A\n2. Do C")
    store.update("weekly-report", description="Weekly report, Fridays")
    assert store.versions("weekly-report") == [1, 2, 3]
    assert store.update("weekly-report", body="1. Do A\n2. Do C") is not None
    assert store.versions("weekly-report") == [1, 2, 3]          # no change, no new version
    store.restore("weekly-report", 1)
    assert store.versions("weekly-report") == [1, 2, 3, 4]
    assert "Do B" in store.get("weekly-report").body


PAGE = """<!doctype html><html><body>
<h1>Test shop</h1>
<label for=q>Search</label><input id=q name=q placeholder="Search items">
<input type=password id=pw aria-label="Password">
<button data-testid="go" onclick="document.getElementById('out').textContent='Results for '+document.getElementById('q').value">%s</button>
<select aria-label="Size"><option>Small</option><option>Large</option></select>
<p id=out></p>
</body></html>"""


@pytest.fixture
def page(tmp_path):
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        browser = None
        for kw in ({}, {"channel": "msedge"}, {"channel": "chrome"}):
            try:
                browser = p.chromium.launch(headless=True, **kw)
                break
            except Exception:  # noqa: BLE001
                continue
        if browser is None:
            pytest.skip("no Chromium-family browser to drive")
        pg = browser.new_page()
        yield pg
        browser.close()


def test_browser_record_replay_drift_and_repair(page, tmp_path):
    from namma_agent.core.browser_recorder import BrowserRecorder
    html = tmp_path / "shop.html"
    html.write_text(PAGE % "Search", encoding="utf-8")
    rec = BrowserRecorder(lambda fn: fn(page))
    rec.start("search shop", html.as_uri())
    page.get_by_placeholder("Search items").fill("milk")
    page.get_by_placeholder("Search items").dispatch_event("change")
    page.locator("#pw").fill("hunter2")
    page.locator("#pw").dispatch_event("change")
    page.get_by_test_id("go").click()
    page.get_by_label("Size").select_option("Large")
    steps, skipped = rec.stop()
    assert skipped == 1                                  # the password field
    assert [s.action for s in steps] == ["goto", "fill", "click", "select"]
    assert "hunter2" not in json.dumps([s.value for s in steps])
    assert steps[1].target.get("label") == "Search" and steps[2].target.get("test_id") == "go"

    store = RecordedSkillStore(tmp_path / "rs")
    sk = store.save(RecordedSkill("search shop", "browser", steps))
    store.repair("search shop", 1, {}, value="{item}")
    sk = store.load("search shop")
    res = rec.replay(sk, {"item": "bread"})
    assert res.ok, res.message
    assert page.locator("#out").inner_text() == "Results for bread"
    assert not rec.replay(sk, {}).ok                     # an input is missing

    # The site changes: the button loses its test id and is renamed.
    html.write_text((PAGE % "Find").replace('data-testid="go" ', ""), encoding="utf-8")
    res = rec.replay(sk, {"item": "eggs"})
    assert not res.ok and res.done == 2
    assert 'button "Find"' in res.message and "repair_recorded_step" in res.message
    store.repair("search shop", 2, {"role": "button", "name": "Find"}, note="button renamed")
    sk = store.load("search shop")
    assert sk.version == 3
    res = rec.replay(sk, {"item": "eggs"})
    assert res.ok, res.message
    assert page.locator("#out").inner_text() == "Results for eggs"
