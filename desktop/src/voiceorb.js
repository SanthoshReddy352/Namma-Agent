// Phase 22.3: the floating voice orb and the wake word's tray entry. "Hey <name>"
// (heard by the backend's spotter) opens a small always-on-top window at the
// bottom centre of the screen; the tray shows whether the wake word is listening.
// Pure helpers, so they can be tested.
"use strict";

const ORB_WIDTH = 420;
const ORB_HEIGHT = 220;
const MARGIN = 24;

/** Bottom centre of the work area (above the taskbar / dock). */
function orbBounds(workArea) {
  const w = Math.min(ORB_WIDTH, workArea.width - 2 * MARGIN);
  return {
    x: Math.round(workArea.x + (workArea.width - w) / 2),
    y: Math.round(workArea.y + workArea.height - ORB_HEIGHT - MARGIN),
    width: w,
    height: ORB_HEIGHT,
  };
}

const STATE_TEXT = {
  listening: "listening",
  paused: "paused while the screen is locked",
  off: "off",
  no_model: "no model for this name yet",
  unavailable: "no microphone",
};

/** The tray item: a checkbox that says what the wake word is doing. */
function wakeMenuItem(wake) {
  const w = wake || {};
  const phrase = w.phrase || "Hey …";
  const on = w.state === "listening" || w.state === "paused";
  const state = STATE_TEXT[w.state] || "off";
  return {
    label: `Listen for "${phrase}" (${state})`,
    checked: on,
    enabled: w.state !== "no_model",
  };
}

/** The tray tooltip gets a visible "listening" marker while the mic is open. */
function trayTooltip(name, wake, doomListening = false) {
  if (doomListening) return `${name} · Doom is listening`;          // 26.8: the panel's mic is open
  if (wake && wake.state === "listening") return `${name} · listening for "${wake.phrase}"`;
  if (wake && wake.state === "paused") return `${name} · wake word paused (screen locked)`;
  return name;
}

module.exports = { ORB_WIDTH, ORB_HEIGHT, MARGIN, orbBounds, wakeMenuItem, trayTooltip };
