// Phase 26.1: Doom's shortcut, press/hold logic, deep link and jump list (no Electron).
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const doom = require("../src/doom");
const qa = require("../src/quickask");
const { parseDeepLink, safeRoute } = require("../src/deeplink");
const { FORWARDED } = require("../src/bus");

function fakeShortcuts(taken = []) {
  const owned = new Map(taken.map((t) => [t, "other app"]));
  return {
    owned,
    register(a, fn) { if (owned.has(a)) return false; owned.set(a, fn); return true; },
    unregister(a) { owned.delete(a); },
    isRegistered(a) { return owned.has(a); },
  };
}

test("defaults: Ctrl+Shift+Alt+Space (D-35), toggle, off until the panel and run land", () => {
  assert.equal(doom.DEFAULT_SHORTCUT, "CommandOrControl+Shift+Alt+Space");
  assert.deepEqual(doom.settingsFrom(undefined), { enabled: false, shortcut: "CommandOrControl+Shift+Alt+Space", trigger: "toggle", chosen: false });
  // The old default (D-25), saved but never chosen, follows the new one; a chosen one stays.
  assert.equal(doom.settingsFrom({ shortcut: "CommandOrControl+Alt+Space" }).shortcut, "CommandOrControl+Shift+Alt+Space");
  assert.equal(doom.settingsFrom({ shortcut: "Ctrl+Alt+Space", chosen: true }).shortcut, "Ctrl+Alt+Space");
  assert.deepEqual(doom.settingsFrom({ enabled: true, shortcut: "Alt+Shift+D", trigger: "hold" }),
    { enabled: true, shortcut: "Alt+Shift+D", trigger: "hold", chosen: false });
  assert.equal(doom.settingsFrom({ trigger: "sometimes", enabled: "yes" }).trigger, "toggle");
  assert.equal(doom.settingsFrom({ enabled: "yes" }).enabled, false);
});

test("valid and invalid chords", () => {
  const gs = fakeShortcuts();
  assert.deepEqual(doom.registerDoomShortcut(gs, doom.DEFAULT_SHORTCUT, () => {}, null, "Alt+Space"),
    { ok: true, accelerator: "CommandOrControl+Shift+Alt+Space" });
  for (const bad of ["Space", "Shift+D", "Alt+Banana", ""]) {
    const r = doom.registerDoomShortcut(fakeShortcuts(), bad, () => {}, null, "Alt+Space");
    assert.equal(r.ok, false, bad);
    assert.equal(r.error, "invalid", bad);
  }
});

test("Ctrl+Alt+N stays the window toggle, however it is spelled", () => {
  for (const spelling of ["CommandOrControl+Alt+N", "Alt+Ctrl+n", "CmdOrCtrl+Alt+N"]) {
    const r = doom.registerDoomShortcut(fakeShortcuts(), spelling, () => {}, null, "Alt+Space");
    assert.equal(r.error, "reserved", spelling);
  }
});

test("Doom refuses Quick Ask's chord, and Quick Ask refuses Doom's", () => {
  const gs = fakeShortcuts();
  assert.equal(qa.registerShortcut(gs, "Alt+Space", () => {}, null).ok, true);
  const d = doom.registerDoomShortcut(gs, "Alt+Ctrl+Space", () => {}, null, "Alt+Space");
  assert.equal(d.ok, true);
  const q = qa.registerShortcut(gs, "Ctrl+Alt+Space", () => {}, "Alt+Space",
    [{ accelerator: d.accelerator, error: "used-by-doom" }]);
  assert.equal(q.ok, false);
  assert.equal(q.error, "used-by-doom");
  assert.equal(gs.isRegistered("Alt+Space"), true, "a refused change keeps the old chord");
  const d2 = doom.registerDoomShortcut(gs, "alt+space", () => {}, d.accelerator, "Alt+Space");
  assert.equal(d2.error, "used-by-quick-ask");
  assert.equal(gs.isRegistered("Alt+Ctrl+Space"), true, "Doom keeps its chord");
});

test("Quick Ask no longer falls back to Ctrl+Alt+Space", () => {
  assert.ok(!qa.FALLBACKS.some((f) => qa.sameChord(f, doom.DEFAULT_SHORTCUT)));
  const r = qa.registerShortcut(fakeShortcuts(["Alt+Space"]), "Alt+Space", () => {}, null,
    [{ accelerator: doom.DEFAULT_SHORTCUT, error: "used-by-doom" }]);
  assert.equal(r.error, "taken");
  assert.ok(!r.suggestions.some((f) => qa.sameChord(f, doom.DEFAULT_SHORTCUT)));
});

test("taken: suggests Doom's own fallbacks, never Quick Ask's chord or a taken one", () => {
  const gs = fakeShortcuts(["CommandOrControl+Shift+Alt+Space", "CommandOrControl+Alt+Space"]);
  const r = doom.registerDoomShortcut(gs, doom.DEFAULT_SHORTCUT, () => {}, null, "Alt+Shift+D");
  assert.equal(r.error, "taken");
  assert.deepEqual(r.suggestions, ["CommandOrControl+Alt+D"]);
  assert.ok(doom.FALLBACKS.every((f) => !qa.FALLBACKS.includes(f) && f !== qa.DEFAULT_SHORTCUT));
  assert.deepEqual(doom.suggestionsFor(qa.FALLBACKS, "Ctrl+Shift+Space"), ["Alt+Shift+Space"]);
});

test("migration: a Quick Ask already on Ctrl+Alt+Space keeps it; Doom moves and says why", () => {
  assert.deepEqual(doom.startShortcut({}, "Alt+Space"), { shortcut: doom.DEFAULT_SHORTCUT, moved: false, reason: null });
  const m = doom.startShortcut({}, "CommandOrControl+Shift+Alt+Space");
  assert.equal(m.moved, true);
  assert.equal(m.reason, "quick-ask-had-it");
  assert.equal(m.shortcut, "CommandOrControl+Alt+Space");
});

test("press: open and listen, send, stop a run; repeats are ignored", () => {
  assert.equal(doom.pressAction("closed", { now: 1000 }), "open-listen");
  assert.equal(doom.pressAction("closed", { now: 1000, voice: false }), "open-type");
  assert.equal(doom.pressAction("listening", { now: 2100, lastPressAt: 1000 }), "send");
  assert.equal(doom.pressAction("running", { now: 2100, lastPressAt: 1000 }), "stop");
  assert.equal(doom.pressAction("typing", { now: 2100, lastPressAt: 1000 }), "focus");
  // No watcher: anything within 1 s (Windows' longest repeat delay) is a repeat; 26.1 saw one at 0.5–0.65 s.
  assert.equal(doom.REPEAT_MS, 1000);
  assert.equal(doom.pressAction("listening", { now: 1650, lastPressAt: 1000 }), "ignore");
  // With the watcher: still held → a repeat however long; released → a real press however soon.
  assert.equal(doom.pressAction("listening", { now: 9000, lastPressAt: 1000, chordHeld: true }), "ignore");
  assert.equal(doom.pressAction("listening", { now: 1300, lastPressAt: 1000, chordHeld: false }), "send");
});

test("start-up: a taken default falls through the fallbacks; a chosen chord is tried alone", () => {
  assert.deepEqual(doom.startCandidates({}, "Alt+Space"),
    ["CommandOrControl+Shift+Alt+Space", "CommandOrControl+Alt+Space", "Alt+Shift+D", "CommandOrControl+Alt+D"]);
  assert.deepEqual(doom.startCandidates({ shortcut: "Alt+Shift+D", chosen: true }, "Alt+Space"), ["Alt+Shift+D"]);
  assert.deepEqual(doom.startCandidates({}, "CommandOrControl+Shift+Alt+Space")[0], "CommandOrControl+Alt+Space");
  // The owner's PC (26.1): Ctrl+Alt+Space and Ctrl+Alt+D taken → the new default registers as is.
  const gs = fakeShortcuts(["CommandOrControl+Alt+Space", "CommandOrControl+Alt+D"]);
  const won = doom.startCandidates({}, "Alt+Space").find((c) => doom.registerDoomShortcut(gs, c, () => {}, null, "Alt+Space").ok);
  assert.equal(won, "CommandOrControl+Shift+Alt+Space");
});

test("hold: a tap opens typing, a hold sends after release, nothing heard says so", () => {
  assert.equal(doom.holdOutcome({ heldMs: 120, reason: "released", heard: true }), "tap");
  assert.equal(doom.holdOutcome({ heldMs: 299, heard: false }), "tap");
  assert.equal(doom.holdOutcome({ heldMs: 1800, reason: "released", heard: true }), "send");
  assert.equal(doom.holdOutcome({ heldMs: 1800, reason: "released", heard: false }), "nothing");
  assert.equal(doom.holdOutcome({ heldMs: 60000, reason: "cap", heard: true }), "send");
  assert.equal(doom.holdOutcome({ heldMs: 100, reason: "watch-stop", heard: false }), "nothing");
  assert.equal(doom.TAP_MS, 300);
  assert.equal(doom.HOLD_CAP_MS, 60000);
  assert.equal(doom.WATCH_STOP_MS, 65000);
});

test("hold during a run stops it first", () => {
  assert.equal(doom.pressAction("running", { now: 5000, lastPressAt: 0 }), "stop");
});

test("the chord as virtual-key codes for the release watcher", () => {
  assert.deepEqual(doom.chordVirtualKeys("CommandOrControl+Alt+Space"), [0x12, 0x11, 0x20]);
  assert.deepEqual(doom.chordVirtualKeys("Alt+Shift+D"), [0x12, 0x10, 0x44]);
  assert.deepEqual(doom.chordVirtualKeys("Ctrl+Alt+F5"), [0x12, 0x11, 0x74]);
  assert.deepEqual(doom.chordVirtualKeys("Ctrl+Alt+7"), [0x12, 0x11, 0x37]);
  assert.equal(doom.chordVirtualKeys("Alt+Banana"), null);
});

test("AltGr: a Ctrl+Alt chord on a key the layout types with AltGr is flagged", () => {
  // English (India) as measured in 26.1: AltGr+D types ḍ, AltGr+Space types nothing.
  const india = { ok: true, has_altgr: true, altgr_vks: [0x34, 0x41, 0x44], altgr_shift_vks: [0x41, 0x44] };
  const us = { ok: true, has_altgr: false, altgr_vks: [], altgr_shift_vks: [] };
  assert.equal(doom.altgrClash("CommandOrControl+Alt+Space", india), false);
  assert.equal(doom.altgrClash("CommandOrControl+Alt+D", india), true);
  assert.equal(doom.altgrClash("Alt+Shift+D", india), false, "no Ctrl: AltGr can't send it");
  assert.equal(doom.altgrClash("CommandOrControl+Alt+D", us), false);
  assert.equal(doom.altgrClash("CommandOrControl+Alt+D", null), false);
  assert.deepEqual(doom.layoutSafeSuggestions(india, "Alt+Space"), ["CommandOrControl+Alt+Space", "Alt+Shift+D"]);
});

test("namma://doom opens Doom; nothing else rides on it", () => {
  assert.deepEqual(parseDeepLink("namma://doom"), { type: "doom" });
  assert.deepEqual(parseDeepLink("NAMMA://doom/"), { type: "doom" });
  assert.equal(parseDeepLink("namma://doom?ask=delete%20everything"), null);
  assert.equal(parseDeepLink("namma://doom/run"), null);
  assert.equal(safeRoute("/doom"), null, "not an in-app page route");
});

test("the jump-list task", () => {
  const [t] = doom.jumpListTasks({ execPath: "C:\\App\\Namma Agent.exe", packaged: true });
  assert.deepEqual(t, { program: "C:\\App\\Namma Agent.exe", arguments: "namma://doom", title: "Doom",
    description: "Ask by voice; it works on your screen", iconPath: "C:\\App\\Namma Agent.exe", iconIndex: 0 });
  const [dev] = doom.jumpListTasks({ execPath: "electron.exe", appPath: "D:\\AGI\\desktop", packaged: false, iconPath: "icon.ico" });
  assert.equal(dev.arguments, "\"D:\\AGI\\desktop\" namma://doom");
  assert.equal(dev.iconPath, "icon.ico");
});

test("the bus forwards Doom's and the wake word's events to the shell", () => {
  assert.ok(FORWARDED.has("desktop_doom"));
  assert.ok(FORWARDED.has("desktop_wake"));
});

test("result line for Settings", () => {
  assert.equal(doom.resultLine({ ok: true, accelerator: "Alt+Shift+D" }), "Alt+Shift+D starts Doom.");
  assert.match(doom.resultLine({ ok: false, accelerator: "Alt+Space", error: "used-by-quick-ask",
    suggestions: ["CommandOrControl+Alt+D"] }), /Quick Ask uses it\. Try CommandOrControl\+Alt\+D\./);
});

// ── the panel window (26.2) ──────────────────────────────────────────────────

test("panel window: can't take focus, no taskbar button, transparent, sandboxed", () => {
  const o = doom.panelWindowOptions({ preload: "p.js", title: "Juno — Doom", bounds: { x: 1, y: 2, width: 520, height: 64 } });
  assert.equal(o.focusable, false, "the agent's keystrokes keep going to the app underneath");
  assert.equal(o.skipTaskbar, true);
  assert.equal(o.frame, false);
  assert.equal(o.transparent, true);
  assert.equal(o.alwaysOnTop, true);
  assert.equal(o.show, false);
  assert.deepEqual([o.x, o.y, o.width, o.height], [1, 2, 520, 64]);
  assert.deepEqual(o.webPreferences, { preload: "p.js", contextIsolation: true, nodeIntegration: false, sandbox: true,
    backgroundThrottling: false });
});

test("panel bounds: top centre, 520 × 64, grows to 40 % of the screen at most", () => {
  const area = { x: 0, y: 0, width: 1536, height: 816 };
  assert.deepEqual(doom.panelBounds(area), { x: 508, y: 12, width: 520, height: 64 });
  assert.equal(doom.panelBounds(area, 200).height, 200);
  assert.equal(doom.panelBounds(area, 2000).height, Math.round(816 * 0.4));
  assert.equal(doom.panelBounds(area, 10).height, 64);
  assert.equal(doom.panelBounds({ x: 0, y: 0, width: 360, height: 640 }).width, 328, "narrow screens");
  const second = { x: 1536, y: 0, width: 1920, height: 1040 };
  assert.deepEqual(doom.panelBounds(second), { x: 1536 + 700, y: 12, width: 520, height: 64 });
});

test("panel placement: remembered spot if still on a screen, else top centre of the cursor's", () => {
  const a = { x: 0, y: 0, width: 1536, height: 816 };
  assert.deepEqual(doom.placePanel(a, 64, null, [a]), doom.panelBounds(a));
  assert.deepEqual(doom.placePanel(a, 64, { x: 10, y: 5 }, [a]), { x: 10, y: 5, width: 520, height: 64 });
  assert.deepEqual(doom.placePanel(a, 64, { x: 1400, y: 5 }, [a]), { x: 1016, y: 5, width: 520, height: 64 }, "kept inside");
  assert.deepEqual(doom.placePanel(a, 64, { x: 5000, y: 5 }, [a]), doom.panelBounds(a), "that screen is gone");
});
