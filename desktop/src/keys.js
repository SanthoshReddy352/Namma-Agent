// The main window's own shortcuts (before-input-event), kept pure for tests.
//
// Only DevTools (Ctrl+Shift+I / F12, in development) and reload (F5 / Ctrl+R)
// belong to the shell. Everything else, the editing keys included (Ctrl+V of a
// screenshot or of files copied in File Explorer, Ctrl+C/X/A/Z), must reach the
// page untouched: the app menu is removed (Menu.setApplicationMenu(null)), so on
// Windows and Linux Chromium itself handles them in text fields.
"use strict";

/**
 * @param {object} input   Electron's before-input-event input
 * @param {object} opts    { packaged, devtoolsEnv, bootPage }
 * @returns {"devtools"|"reload"|null}  null = leave the key to the page
 */
function shellKeyAction(input, { packaged = true, devtoolsEnv = false, bootPage = false } = {}) {
  if (!input || input.type !== "keyDown") return null;
  const mod = !!(input.control || input.meta);
  const key = String(input.key || "").toLowerCase();
  if ((mod && input.shift && key === "i") || input.key === "F12") {
    return !packaged || devtoolsEnv ? "devtools" : null;
  }
  if (input.key === "F5" || (mod && key === "r")) return bootPage ? null : "reload";
  return null;
}

module.exports = { shellKeyAction };
