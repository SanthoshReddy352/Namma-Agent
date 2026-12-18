"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { orbBounds, wakeMenuItem, trayTooltip, ORB_HEIGHT, MARGIN } = require("../src/voiceorb.js");

test("the orb sits at the bottom centre of the work area", () => {
  const b = orbBounds({ x: 0, y: 0, width: 1920, height: 1040 });
  assert.strictEqual(b.x, (1920 - b.width) / 2);
  assert.strictEqual(b.y, 1040 - ORB_HEIGHT - MARGIN);
  const narrow = orbBounds({ x: 100, y: 0, width: 300, height: 600 });
  assert.ok(narrow.width <= 300 - 2 * MARGIN);
  assert.ok(narrow.x >= 100);
});

test("the tray item says what the wake word is doing", () => {
  assert.deepStrictEqual(wakeMenuItem({ state: "listening", phrase: "Hey Namma Agent" }),
    { label: 'Listen for "Hey Namma Agent" (listening)', checked: true, enabled: true });
  assert.strictEqual(wakeMenuItem({ state: "paused", phrase: "Hey X" }).checked, true);
  assert.strictEqual(wakeMenuItem({ state: "off", phrase: "Hey X" }).checked, false);
  assert.strictEqual(wakeMenuItem({ state: "no_model", phrase: "Hey X" }).enabled, false);
  assert.strictEqual(wakeMenuItem(null).checked, false);
});

test("the tooltip shows a listening marker only while the mic is open", () => {
  assert.match(trayTooltip("N", { state: "listening", phrase: "Hey N" }), /listening/);
  assert.match(trayTooltip("N", { state: "paused", phrase: "Hey N" }), /paused/);
  assert.strictEqual(trayTooltip("N", { state: "off" }), "N");
});

test("26.8: Doom's open microphone shows in the tooltip", () => {
  assert.strictEqual(trayTooltip("N", { state: "off" }, true), "N · Doom is listening");
  assert.match(trayTooltip("N", { state: "listening", phrase: "Hey N" }, false), /Hey N/);
});
