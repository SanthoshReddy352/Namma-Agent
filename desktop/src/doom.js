// Doom (Phase 26.1): the shortcut and the other ways in. Pure logic, no Electron
// here, so it is unit tested like quickask.js: which chord Doom holds, how it is
// kept apart from Quick Ask's, what one press means in each state, how a
// hold-to-talk release is read, the jump-list task. main.js wires it up.
"use strict";

const quickAsk = require("./quickask");

// D-35 (replaces D-25's Ctrl+Alt+Space): another app held Ctrl+Alt+Space and Ctrl+Alt+D on the
// owner's PC (26.1), so the default is Ctrl+Shift+Alt+Space.
const DEFAULT_SHORTCUT = "CommandOrControl+Shift+Alt+Space";
const OLD_DEFAULT = "CommandOrControl+Alt+Space";
// Doom's own fallbacks, none of them Quick Ask's. Ctrl+Alt+D is last: AltGr+D types a
// character on Indian (and other) layouts.
const FALLBACKS = ["CommandOrControl+Alt+Space", "Alt+Shift+D", "CommandOrControl+Alt+D"];
const TRIGGERS = ["toggle", "hold"];                               // D-26: toggle is the default
// chosen: the user picked the chord in Settings (then it's never moved for them).
const DEFAULTS = Object.freeze({ enabled: false, shortcut: DEFAULT_SHORTCUT, trigger: "toggle", chosen: false });

// A held chord fires again: 26.1 measured a second fire 0.5–0.65 s into a hold, sometimes
// as a *different* chord (Alt dropped). While the release watcher runs, fires before the
// release are repeats; without it (hosted), anything within REPEAT_MS of the last fire is.
// Windows' longest key-repeat delay is 1 s, so 400 ms (the first plan) was too short.
const REPEAT_MS = 1000;
const TAP_MS = 300;             // a hold shorter than this is a tap: open for typing
const TRAIL_MS = 250;           // after release, wait for the last words before sending
const HOLD_CAP_MS = 60_000;     // a hold past a minute sends what was heard
const WATCH_STOP_MS = 65_000;   // the release watcher stops whatever happens
const NOTHING_CLOSE_MS = 3_000; // "Didn't catch that" stays this long

/** Doom's saved settings with defaults filled in and bad values dropped. */
function settingsFrom(stored) {
  const s = stored && typeof stored === "object" ? stored : {};
  // A saved shortcut that is only the old default (never chosen) follows the new default.
  const keptOld = s.chosen !== true && quickAsk.sameChord(s.shortcut, OLD_DEFAULT);
  return {
    enabled: typeof s.enabled === "boolean" ? s.enabled : DEFAULTS.enabled,
    shortcut: typeof s.shortcut === "string" && s.shortcut && !keptOld ? s.shortcut : DEFAULTS.shortcut,
    trigger: TRIGGERS.includes(s.trigger) ? s.trigger : DEFAULTS.trigger,
    chosen: s.chosen === true,
  };
}

/** Register Doom's shortcut. Refuses Ctrl+Alt+N and whatever Quick Ask holds
 * (`quickAccel`), so neither feature takes the other's chord. Never throws. */
function registerDoomShortcut(gs, wanted, onFire, previous, quickAccel) {
  const others = quickAccel ? [{ accelerator: quickAccel, error: "used-by-quick-ask" }] : [];
  return quickAsk.registerShortcut(gs, wanted, onFire, previous, others, FALLBACKS);
}

/** Which chord Doom starts on. Migration: a user whose Quick Ask already sits on
 * Ctrl+Alt+Space keeps it there, and Doom takes its first fallback that is free of
 * Quick Ask, with a reason Settings shows. Returns {shortcut, moved, reason}. */
function startShortcut(saved, quickAccel) {
  const wanted = settingsFrom(saved).shortcut;
  if (!quickAccel || !quickAsk.sameChord(wanted, quickAccel)) return { shortcut: wanted, moved: false, reason: null };
  const free = FALLBACKS.find((f) => !quickAsk.sameChord(f, quickAccel)) || FALLBACKS[0];
  return { shortcut: free, moved: true, reason: "quick-ask-had-it" };
}

/** The chords to try at start-up, in order. A chord the user chose is tried alone (if it's
 * taken, Settings says so); the default falls through Doom's fallbacks, skipping Quick
 * Ask's chord. (26.1: Ctrl+Alt+Space and Ctrl+Alt+D were taken on the owner's PC.) */
function startCandidates(saved, quickAccel) {
  const s = settingsFrom(saved);
  const start = startShortcut(s, quickAccel);
  if (s.chosen && !start.moved) return [start.shortcut];
  return [start.shortcut, ...suggestionsFor(FALLBACKS, quickAccel)].filter((c, i, all) =>
    all.findIndex((x) => quickAsk.sameChord(x, c)) === i);
}

/** Suggestions to show in Settings for one feature: never the other feature's chord.
 * (A chord fired mid-hold — 26.1 saw Ctrl+Shift+Alt+Space also fire Ctrl+Shift+Space — is
 * handled at run time: Quick Ask ignores fires while Doom's chord is held.) */
function suggestionsFor(list, otherAccel) {
  return list.filter((f) => !otherAccel || !quickAsk.sameChord(f, otherAccel));
}

/** What one press of the shortcut does (toggle mode, and a hold that lands while a run is
 * going). `phase` is the panel's: "closed" | "listening" | "typing" | "running".
 * `voice` is whether the mic is used. `chordHeld`: the release watcher says the chord
 * hasn't been let go since the last press (null when there's no watcher), so this fire is
 * a repeat; with no watcher, fires within REPEAT_MS are. Returns one of: "ignore",
 * "open-listen", "open-type", "send", "stop", "focus". */
function pressAction(phase, { now, lastPressAt = -Infinity, voice = true, chordHeld = null } = {}) {
  if (chordHeld === true) return "ignore";
  if (chordHeld == null && Number.isFinite(now) && now - lastPressAt < REPEAT_MS) return "ignore";
  switch (phase) {
    case "listening": return "send";
    case "running": return "stop";       // Skydive: the shortcut again stops
    case "typing": return "focus";
    default: return voice ? "open-listen" : "open-type";
  }
}

/** Hold to talk: what a release means. `heldMs` is down → up; `reason` is the backend
 * watcher's ("released" | "cap" | "watch-stop"); `heard` is whether any speech came in.
 * Returns "tap" (open for typing, nothing sent), "send", "nothing" ("Didn't catch that"). */
function holdOutcome({ heldMs, reason = "released", heard = false }) {
  if (reason === "released" && Number.isFinite(heldMs) && heldMs < TAP_MS) return "tap";
  return heard ? "send" : "nothing";
}

// Windows virtual-key codes for a chord, sent to the backend's release watcher.
const VK_MODS = { Control: 0x11, Alt: 0x12, Shift: 0x10, Super: 0x5B, Meta: 0x5B, Command: 0x5B, AltGr: 0x12 };
const VK_KEYS = { Space: 0x20, Tab: 0x09, Enter: 0x0D, Backspace: 0x08, Delete: 0x2E, Insert: 0x2D, Home: 0x24,
  End: 0x23, PageUp: 0x21, PageDown: 0x22, Up: 0x26, Down: 0x28, Left: 0x25, Right: 0x27, Escape: 0x1B,
  Plus: 0xBB, "=": 0xBB, "-": 0xBD, ",": 0xBC, ".": 0xBE, "/": 0xBF, ";": 0xBA, "`": 0xC0, "[": 0xDB,
  "\\": 0xDC, "]": 0xDD, "'": 0xDE };

/** The chord's keys as Windows virtual-key codes (modifiers first, key last), or null. */
function chordVirtualKeys(accel) {
  const key = quickAsk.chordKey(accel);
  if (!key) return null;
  const parts = key.split("+");
  const k = parts[parts.length - 1];
  let vk = VK_KEYS[k];
  if (vk == null && /^[A-Z0-9]$/.test(k)) vk = k.charCodeAt(0);
  if (vk == null && /^F([1-9]|1\d|2[0-4])$/.test(k)) vk = 0x6F + Number(k.slice(1));
  if (vk == null) return null;
  const mods = parts.slice(0, -1).map((m) => VK_MODS[m]);
  if (mods.some((m) => m == null)) return null;
  return [...new Set(mods), vk];
}

/** AltGr (which Windows sends as Ctrl+Alt): does this chord take a character the layout
 * types? `layout` is the backend's /api/doom/keyboard answer. Only Ctrl+Alt chords can. */
function altgrClash(accel, layout) {
  if (!layout || !layout.ok || !layout.has_altgr) return false;
  const vks = chordVirtualKeys(accel);
  if (!vks) return false;
  const mods = new Set(vks.slice(0, -1));
  if (!mods.has(0x11) || !mods.has(0x12)) return false;
  const key = vks[vks.length - 1];
  const list = mods.has(0x10) ? layout.altgr_shift_vks : layout.altgr_vks;
  return Array.isArray(list) && list.includes(key);
}

/** Doom's fallbacks that are free on this layout and aren't Quick Ask's chord. */
function layoutSafeSuggestions(layout, quickAccel) {
  return suggestionsFor(FALLBACKS, quickAccel).filter((f) => !altgrClash(f, layout));
}

/** The Windows jump-list task (right-click the taskbar icon → Doom). A dev run passes
 * the app folder before the link, as the Start-menu shortcut does. */
function jumpListTasks({ execPath, appPath = "", packaged = true, iconPath = "" }) {
  const args = packaged ? "namma://doom" : `"${appPath}" namma://doom`;
  return [{
    program: execPath, arguments: args, title: "Doom",
    description: "Ask by voice; it works on your screen",
    iconPath: iconPath || execPath, iconIndex: 0,
  }];
}

// ── the panel window (26.2) ─────────────────────────────────────────────────
const PANEL_WIDTH = 520;
const PANEL_MIN_HEIGHT = 64;
const PANEL_MAX_HEIGHT_RATIO = 0.4;
const PANEL_TOP_GAP = 12;

/** BrowserWindow options for the panel. It can't take focus (WS_EX_NOACTIVATE), so the
 * agent's keystrokes keep going to the app underneath; the shell makes it focusable only
 * while the user types. Always on top at the "screen-saver" level (over full-screen apps). */
function panelWindowOptions({ preload, title = "Doom", bounds }) {
  return {
    ...bounds, frame: false, transparent: true, resizable: false, movable: true, minimizable: false,
    maximizable: false, fullscreenable: false, skipTaskbar: true, show: false, focusable: false,
    alwaysOnTop: true, hasShadow: false, backgroundColor: "#00000000", title,
    webPreferences: { preload, contextIsolation: true, nodeIntegration: false, sandbox: true,
      backgroundThrottling: false },
  };
}

/** The panel's bounds: top centre of the display (Skydive), PANEL_WIDTH wide, as tall as its
 * content up to 40 % of the screen. */
function panelBounds(workArea, height = PANEL_MIN_HEIGHT) {
  const w = Math.min(PANEL_WIDTH, Math.max(320, workArea.width - 32));
  const h = Math.max(PANEL_MIN_HEIGHT, Math.min(Math.round(height), Math.round(workArea.height * PANEL_MAX_HEIGHT_RATIO)));
  return { x: Math.round(workArea.x + (workArea.width - w) / 2), y: workArea.y + PANEL_TOP_GAP, width: w, height: h };
}

/** Where the panel opens: where the user last dragged it if that spot is still on a screen,
 * otherwise top centre of the cursor's screen. It grows downward from its top edge. */
function placePanel(cursorArea, height, saved, workAreas = []) {
  const base = panelBounds(cursorArea, height);
  if (!saved || !Number.isFinite(saved.x) || !Number.isFinite(saved.y)) return base;
  const area = workAreas.find((a) => saved.x + 40 >= a.x && saved.x + 40 <= a.x + a.width
                                    && saved.y + 20 >= a.y && saved.y + 20 <= a.y + a.height);
  if (!area) return base;
  const sized = panelBounds(area, height);
  return quickAsk.keepInside(area, { x: Math.round(saved.x), y: Math.round(saved.y), width: sized.width, height: sized.height });
}

// ── 26.13: Windows specifics ────────────────────────────────────────────────
/** Windows 10 2004: before it, a window can't be left out of captures (only blacked out). */
const MIN_EXCLUDE_BUILD = 19041;
const FULLSCREEN_NOTICE = "A full-screen game or app is in front. Switch it to windowed (or borderless) mode, then press the shortcut again.";

/** The build from os.release() ("10.0.19045" → 19045); 0 when it can't be read. */
function windowsBuild(release) {
  const m = /^\d+\.\d+\.(\d+)/.exec(String(release || ""));
  return m ? Number(m[1]) : 0;
}

/** Older Windows: hide Doom's panel and layer for the moment of each picture instead. */
function hideOnCapture(platform, release) {
  const b = windowsBuild(release);
  return platform === "win32" && b > 0 && b < MIN_EXCLUDE_BUILD;
}

/** The line Settings shows for a registration result. */
function resultLine(res) {
  if (!res) return "";
  if (res.ok) return `${res.accelerator} starts Doom.`;
  const free = (res.suggestions || []).slice(0, 2).join(" or ");
  const why = {
    taken: "another app already uses it",
    reserved: "it opens the full window",
    "used-by-quick-ask": "Quick Ask uses it",
    invalid: "that isn't a shortcut (use a modifier and a key)",
  }[res.error] || "it couldn't be set";
  return `${res.accelerator || "That"} can't be used: ${why}.${free ? ` Try ${free}.` : ""}`;
}

module.exports = {
  DEFAULT_SHORTCUT, FALLBACKS, TRIGGERS, DEFAULTS, REPEAT_MS, TAP_MS, TRAIL_MS, HOLD_CAP_MS, WATCH_STOP_MS,
  NOTHING_CLOSE_MS, settingsFrom, registerDoomShortcut, startShortcut, startCandidates, suggestionsFor, pressAction, holdOutcome,
  PANEL_WIDTH, PANEL_MIN_HEIGHT, panelWindowOptions, panelBounds, placePanel, chordVirtualKeys, altgrClash, layoutSafeSuggestions, jumpListTasks, resultLine,
  MIN_EXCLUDE_BUILD, FULLSCREEN_NOTICE, windowsBuild, hideOnCapture,
};
