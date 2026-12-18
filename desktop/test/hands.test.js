// Phase 26.11: the local hands for a hosted brain — when they run, their environment, restarts,
// what the user is told, and that the hands' events reach the shell's bus.
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const H = require("../src/hands");
const { FORWARDED } = require("../src/bus");

test("the hands run only on Windows, with a reachable hosted agent and Doom on", () => {
  const on = { platform: "win32", remote: true, reachable: true, doomEnabled: true };
  assert.equal(H.handsWanted(on), true);
  assert.equal(H.handsWanted({ ...on, platform: "linux" }), false);
  assert.equal(H.handsWanted({ ...on, remote: false }), false);        // local mode: the backend is the hands
  assert.equal(H.handsWanted({ ...on, reachable: false }), false);
  assert.equal(H.handsWanted({ ...on, doomEnabled: false }), false);   // Doom stays off by default
});

test("the brain's address and the device key go in the environment, not on the command line", () => {
  const env = H.handsEnv({ brainUrl: "http://127.0.0.1:53111", deviceToken: "dev-key", label: "x".repeat(80) });
  assert.deepEqual(Object.keys(env), ["NAMMA_HANDS_BRAIN_URL", "NAMMA_HANDS_BRAIN_TOKEN", "NAMMA_HANDS_LABEL"]);
  assert.equal(env.NAMMA_HANDS_BRAIN_URL, "http://127.0.0.1:53111");
  assert.equal(env.NAMMA_HANDS_BRAIN_TOKEN, "dev-key");
  assert.equal(env.NAMMA_HANDS_LABEL.length, 60);
});

test("a new route to the brain restarts the hands", () => {
  assert.equal(H.handsNeedRestart(null, "https://a"), true);
  assert.equal(H.handsNeedRestart({ brainUrl: "https://a" }, "https://a"), false);
  assert.equal(H.handsNeedRestart({ brainUrl: "http://127.0.0.1:5000" }, "http://127.0.0.1:5001"), true);
});

test("the user hears about a lost link, an old server and a refusal; linking is quiet", () => {
  assert.match(H.handsNotice({ state: "link_lost", text: "" }, "Juno").title, /Juno: Doom stopped/);
  assert.match(H.handsNotice({ state: "update_server", text: "Update your server to use Doom." }).body, /Update your server/);
  assert.equal(H.handsNotice({ state: "refused", text: "Update the desktop app" }).body, "Update the desktop app");
  assert.equal(H.handsNotice({ state: "linked" }), null);
  assert.equal(H.handsNotice(null), null);
  assert.equal(H.handsTip("linked"), "Doom: linked to your server");
  assert.equal(H.handsTip("nope"), "");
});

test("the hands' events reach the shell over its bus", () => {
  assert.ok(FORWARDED.has("desktop_hands"));
  for (const t of ["desktop_layer", "desktop_capture"]) assert.ok(FORWARDED.has(t));
});
