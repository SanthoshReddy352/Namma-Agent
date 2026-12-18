// Quick Ask (Phase 19.1/19.3): the small always-on-top ask box opened by a global
// shortcut. This file is the shell's pure logic (no Electron here, so it is unit
// tested): where the overlay sits, which shortcuts are valid, how a taken
// shortcut is reported, and the session hand-off route. main.js wires it up.
"use strict";

const DEFAULT_SHORTCUT = "Alt+Space";
const TOGGLE_WINDOW_SHORTCUT = "CommandOrControl+Alt+N";   // the full window, unchanged
// Offered when the chosen shortcut is taken (PowerToys Run and Raycast like Alt+Space).
const FALLBACKS = ["Alt+Shift+Space", "CommandOrControl+Shift+Space", "CommandOrControl+Alt+Space"];
const WIDTH = 680;
const MIN_HEIGHT = 132;
const MAX_HEIGHT_RATIO = 0.6;

const MODIFIERS = new Set(["Command", "Cmd", "Control", "Ctrl", "CommandOrControl", "CmdOrCtrl",
  "Alt", "Option", "AltGr", "Shift", "Super", "Meta"]);
const KEYS = new Set([
  ..."ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789".split(""),
  ...Array.from({ length: 24 }, (_, i) => `F${i + 1}`),
  "Space", "Tab", "Enter", "Return", "Backspace", "Delete", "Insert", "Home", "End", "PageUp", "PageDown",
  "Up", "Down", "Left", "Right", "Escape", "Esc", "Plus", "`", "-", "=", "[", "]", ";", "'", ",", ".", "/", "\\",
]);

/** A usable global shortcut: at least one modifier and exactly one key. Returns the
 * normalised accelerator, or null. Bare keys and Shift-only chords are refused, so a
 * typo can't swallow a letter system-wide. */
function normalizeAccelerator(raw) {
  if (typeof raw !== "string") return null;
  const parts = raw.split("+").map((p) => p.trim()).filter(Boolean);
  if (parts.length < 2 || parts.length > 4) return null;
  const key = parts[parts.length - 1];
  const mods = parts.slice(0, -1);
  const fix = (s) => s.length === 1 ? s.toUpperCase() : s[0].toUpperCase() + s.slice(1);
  const k = KEYS.has(key) ? key : KEYS.has(fix(key)) ? fix(key) : null;
  if (!k) return null;
  const m = mods.map(fix);
  if (!m.every((x) => MODIFIERS.has(x)) || new Set(m).size !== m.length) return null;
  if (m.length === 1 && m[0] === "Shift") return null;
  return [...m, k].join("+");
}

/** Register Quick Ask's shortcut. `gs` is Electron's globalShortcut. Never throws:
 * returns {ok, accelerator, error, suggestions} so Settings can say what happened. */
function registerShortcut(gs, wanted, onFire, previous) {
  const accel = normalizeAccelerator(wanted);
  if (!accel) return { ok: false, accelerator: wanted, error: "invalid", suggestions: FALLBACKS };
  const chord = accel.split("+").map((x) => ({ Ctrl: "Control", CmdOrCtrl: "Control", CommandOrControl: "Control" }[x] || x));
  if (chord.slice(0, -1).sort().join("+") === "Alt+Control" && chord[chord.length - 1] === "N") {
    return { ok: false, accelerator: accel, error: "reserved", suggestions: FALLBACKS };
  }
  if (previous && previous !== accel) { try { gs.unregister(previous); } catch { /* not ours any more */ } }
  if (previous === accel && gs.isRegistered(accel)) return { ok: true, accelerator: accel };
  let ok = false;
  try { ok = gs.register(accel, onFire); } catch { ok = false; }
  if (!ok) {
    const free = FALLBACKS.filter((f) => f !== accel && !gs.isRegistered(f));
    return { ok: false, accelerator: accel, error: "taken", suggestions: free };
  }
  return { ok: true, accelerator: accel };
}

/** The overlay's bounds: centred, in the top third of the display the cursor is on. */
function overlayBounds(workArea, height = MIN_HEIGHT) {
  const w = Math.min(WIDTH, Math.max(320, workArea.width - 32));
  const h = Math.max(MIN_HEIGHT, Math.min(Math.round(height), Math.round(workArea.height * MAX_HEIGHT_RATIO)));
  return {
    x: Math.round(workArea.x + (workArea.width - w) / 2),
    y: Math.round(workArea.y + workArea.height / 6),
    width: w,
    height: h,
  };
}

/** Where the overlay opens: where the user last dragged it, if that spot is still
 * on one of the screens (`workAreas`); otherwise centred on the cursor's screen.
 * (Owner report 2026-12-17: it always snapped back to the top centre.) */
function placeOverlay(cursorArea, height, saved, workAreas = []) {
  const base = overlayBounds(cursorArea, height);
  if (!saved || !Number.isFinite(saved.x) || !Number.isFinite(saved.y)) return base;
  const area = workAreas.find((a) => saved.x + 40 >= a.x && saved.x + 40 <= a.x + a.width
                                    && saved.y + 20 >= a.y && saved.y + 20 <= a.y + a.height);
  if (!area) return base;
  const sized = overlayBounds(area, height);
  return { ...sized, ...keepInside(area, { x: Math.round(saved.x), y: Math.round(saved.y), width: sized.width, height: sized.height }) };
}

/** Move a box just enough to keep it on the screen's work area. */
function keepInside(area, b) {
  const x = Math.min(Math.max(b.x, area.x), area.x + area.width - Math.min(b.width, area.width));
  const y = Math.min(Math.max(b.y, area.y), area.y + area.height - Math.min(b.height, area.height));
  return { x, y, width: b.width, height: b.height };
}

/** Where "Open in full chat" sends the main window. */
function handoffRoute(sessionId) {
  if (typeof sessionId !== "string" || !/^[A-Za-z0-9_-]{1,80}$/.test(sessionId)) return null;
  return { type: "open-session", sessionId };
}

/** Linux (19.3): on Wayland, Chromium's GlobalShortcuts portal does the binding (the
 * desktop shows its own confirmation); on X11, globalShortcut works directly. */
function linuxShortcutPlan(env = process.env, platform = process.platform) {
  if (platform !== "linux") return { backend: "native", switches: [] };
  const wayland = (env.XDG_SESSION_TYPE || "").toLowerCase() === "wayland" || !!env.WAYLAND_DISPLAY;
  if (!wayland) return { backend: "x11", switches: [] };
  return { backend: "portal", switches: [["enable-features", "GlobalShortcutsPortal"]] };
}

module.exports = {
  DEFAULT_SHORTCUT, TOGGLE_WINDOW_SHORTCUT, FALLBACKS, WIDTH, MIN_HEIGHT,
  normalizeAccelerator, registerShortcut, overlayBounds, placeOverlay, keepInside, handoffRoute, linuxShortcutPlan,
};
