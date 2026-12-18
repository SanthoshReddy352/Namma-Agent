// Doom (26.4): the change gate that decides which screen frames go to the backend.
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const G = require("../src/pages/framegate");

const flat = (v) => new Uint8Array(G.THUMB_W * G.THUMB_H).fill(v);

test("grey thumbnail from RGBA", () => {
  const rgba = new Uint8ClampedArray([255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255, 255, 255, 255, 255]);
  assert.deepEqual([...G.greyThumb(rgba)], [76, 150, 29, 255]);
});

test("change and settle thresholds", () => {
  assert.equal(G.changed(flat(100), flat(101)), false);
  assert.equal(G.settled(flat(100), flat(101)), true);
  assert.equal(G.changed(flat(100), flat(102)), true);          // MAD 2 across the screen
  const one = flat(100); one[500] = 160;                          // one area jumped (a checkbox, a small dialog)
  assert.equal(G.changed(flat(100), one), true);
  assert.equal(G.settled(flat(100), one), false);
  assert.equal(G.changed(null, flat(1)), true);
});

test("the first frame goes once it settles", () => {
  const g = new G.Gate();
  assert.equal(g.tick(flat(10), 0), "check");
  assert.deepEqual(g.settle(flat(10), flat(10), 120), { decision: "send", settled: true, reason: "first" });
  g.sent(flat(10), 130);
  assert.equal(g.tick(flat(10), 380), "skip");                   // nothing changed
});

test("a change is sent only after it settles; a video is sent unsettled after 1.5 s", () => {
  const g = new G.Gate();
  g.sent(flat(10), 0);
  assert.equal(g.tick(flat(80), 250), "check");
  assert.equal(g.settle(flat(80), flat(120), 370).decision, "wait");    // a menu still opening
  assert.equal(g.tick(flat(140), 500), "check");
  assert.equal(g.settle(flat(140), flat(180), 620).decision, "wait");
  const late = g.settle(flat(200), flat(240), 250 + G.MAX_UNSETTLED_MS);
  assert.deepEqual(late, { decision: "send", settled: false, reason: "change" });
});

test("after an action the next settled frame goes even when nothing visible changed", () => {
  const g = new G.Gate();
  g.sent(flat(10), 0);
  g.nudge("action");
  assert.equal(g.tick(flat(10), 250), "check");
  assert.equal(g.settle(flat(10), flat(10), 370).reason, "action");
  g.sent(flat(10), 380);
  assert.equal(g.tick(flat(10), 630), "skip");
});

test("a heartbeat every 3 s", () => {
  const g = new G.Gate();
  g.sent(flat(10), 0);
  assert.equal(g.tick(flat(10), G.HEARTBEAT_MS - 1), "skip");
  assert.equal(g.tick(flat(10), G.HEARTBEAT_MS), "check");
  assert.equal(g.settle(flat(10), flat(10), G.HEARTBEAT_MS + 120).reason, "heartbeat");
});

test("picture size and metadata map back to physical pixels", () => {
  assert.deepEqual(G.fitSize(1920, 1080), { width: 1366, height: 768, scale: 1366 / 1920 });
  assert.deepEqual(G.fitSize(1280, 720), { width: 1280, height: 720, scale: 1 });
  assert.equal(G.fitSize(2160, 3840).height, 1366);                    // a portrait display
  const m = G.frameMeta({ display: 7, origin: { x: -1920, y: 120.4 }, videoWidth: 3840, videoHeight: 2160,
    width: 1366, height: 768, seq: 0, ts: 5, settled: true, reason: "want" });
  assert.equal(m.display_id, "7");
  assert.equal(m.origin_x, -1920);
  assert.equal(m.origin_y, 120);
  assert.equal(m.physical_width, 3840);
  assert.ok(Math.abs(m.scale - 1366 / 3840) < 1e-6);
  assert.equal(m.settled, true);
});

test("runs at most 4 times a second", () => {
  assert.equal(G.MAX_FPS, 4);
  assert.equal(G.TICK_MS, 250);
  assert.equal(G.MAX_EDGE, 1366);
  assert.equal(G.JPEG_QUALITY, 0.7);
});
