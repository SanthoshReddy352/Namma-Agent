// Phase 20.7: the nudge card's placement, when it shows, and what it carries.
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const card = require("../src/nudgecard");
const { safeRoute } = require("../src/deeplink");

const WORK = { x: 0, y: 0, width: 1920, height: 1040 };

test("the card sits in the bottom-right corner, its height clamped", () => {
  assert.deepEqual(card.cardBounds(WORK, 150), { x: 1920 - 380 - 16, y: 1040 - 150 - 16, width: 380, height: 150 });
  assert.equal(card.cardBounds(WORK, 5).height, card.CARD_MIN_HEIGHT);
  assert.equal(card.cardBounds(WORK, 5000).height, card.CARD_MAX_HEIGHT);
  const second = { x: 1920, y: 0, width: 1280, height: 984 };            // a second monitor
  assert.equal(card.cardBounds(second, 150).x, 1920 + 1280 - 380 - 16);
});

test("no card when the app window is in front, or without a title", () => {
  assert.equal(card.shouldShowCard({ title: "Bill due" }, { mainFocused: false }), true);
  assert.equal(card.shouldShowCard({ title: "Bill due" }, { mainFocused: true }), false);
  assert.equal(card.shouldShowCard({ title: "  " }), false);
  assert.equal(card.shouldShowCard(null), false);
});

test("time-sensitive cards wait; briefs linger; Open goes somewhere the shell allows", () => {
  assert.equal(card.cardDuration({ time_sensitive: true }), 0);
  assert.equal(card.cardDuration({ source: "brief" }), 20000);
  assert.equal(card.cardDuration({ source: "watcher" }), 12000);
  for (const n of [{ task_id: 3 }, { category: "bill" }, { source: "brief" }, { source: "watcher" }]) {
    assert.ok(safeRoute(card.nudgeRoute(n)), card.nudgeRoute(n));
  }
  assert.equal(card.nudgeRoute({ category: "commitment" }), "/tasks");
});

test("only the card's own fields reach the card window", () => {
  const p = card.cardPayload({ type: "desktop_nudge", seq: 9, nudge_id: "n1", title: "x".repeat(500),
                               body: "b", why: "w", source: "bill", category: "bill", task_id: 4,
                               time_sensitive: 1, token: "secret" });
  assert.deepEqual(Object.keys(p).sort(),
    ["body", "category", "nudge_id", "source", "task_id", "time_sensitive", "title", "why"]);
  assert.equal(p.title.length, 160);
  assert.equal(p.time_sensitive, true);
});
