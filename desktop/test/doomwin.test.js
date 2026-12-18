// 26.13: Windows specifics in the shell — the build from os.release(), hiding Doom's windows for
// each picture before Windows 10 2004, and the notice over a full-screen game.
const test = require("node:test");
const assert = require("node:assert");
const doom = require("../src/doom");

test("reads the Windows build from os.release()", () => {
  assert.strictEqual(doom.windowsBuild("10.0.26300"), 26300);
  assert.strictEqual(doom.windowsBuild("10.0.19045"), 19045);
  assert.strictEqual(doom.windowsBuild(""), 0);
  assert.strictEqual(doom.windowsBuild("6.1"), 0);
});

test("only Windows before 10 2004 hides Doom's windows for each picture", () => {
  assert.strictEqual(doom.hideOnCapture("win32", "10.0.18363"), true);
  assert.strictEqual(doom.hideOnCapture("win32", "10.0.19041"), false);
  assert.strictEqual(doom.hideOnCapture("win32", "10.0.26300"), false);
  assert.strictEqual(doom.hideOnCapture("win32", "garbage"), false);    // unknown: don't flicker
  assert.strictEqual(doom.hideOnCapture("linux", "5.15.0"), false);
  assert.strictEqual(doom.MIN_EXCLUDE_BUILD, 19041);
});

test("the frame gate waits two stream frames while Doom's windows are hidden", () => {
  const G = require("../src/pages/framegate");
  assert.ok(G.HIDE_MS >= 2 * (1000 / 15) && G.HIDE_MS < 300);
});

test("the full-screen notice says what to do", () => {
  assert.match(doom.FULLSCREEN_NOTICE, /windowed \(or borderless\)/);
});
