// Phase 26.11: Doom with a hosted brain — the desktop app's local hands.
//
// When the app uses a hosted agent (the owner's VPS, a home server) the brain runs there, but the
// screen, mouse and keyboard are here. On Windows, with Doom on, the shell starts its bundled
// backend in hands-only mode (`python -m namma_agent hands`: no agent, no memory, a loopback
// server) and points Doom's local pieces at it, exactly as in local mode: the screen frames
// (capture → POST /api/desktop/frame), the on-screen layer (/doom-layer and desktop_layer events)
// and the capture requests (desktop_capture). The hands link to the hosted agent themselves, by
// the route the app already uses (an SSH tunnel's loopback address, the public HTTPS address, the
// LAN), with this computer's device key. Pure logic here; main.js does the wiring.
"use strict";

/** Whether the hands should run: Windows, a hosted agent in use and reachable, Doom on. */
function handsWanted({ platform, remote, reachable, doomEnabled }) {
  return platform === "win32" && !!remote && !!reachable && !!doomEnabled;
}

/** The hands' environment: where the brain is and this computer's device key (never argv). */
function handsEnv({ brainUrl, deviceToken, label }) {
  return {
    NAMMA_HANDS_BRAIN_URL: String(brainUrl || ""),
    NAMMA_HANDS_BRAIN_TOKEN: String(deviceToken || ""),
    NAMMA_HANDS_LABEL: String(label || "").slice(0, 60),
  };
}

/** Restart the hands when the brain's address changed (another route, a new SSH tunnel port). */
function handsNeedRestart(running, wantUrl) {
  return !running || running.brainUrl !== wantUrl;
}

/**
 * What the user is told about the hands' link (desktop_hands {state, text}), or null for quiet
 * states. "linked" only updates the tray tip.
 */
function handsNotice(msg, appName = "Namma Agent") {
  const state = msg && msg.state;
  const text = String((msg && msg.text) || "");
  if (state === "link_lost") return { title: `${appName}: Doom stopped`, body: text || "Lost the connection to your server, so Doom stopped." };
  if (state === "update_server") return { title: `${appName}: update your server`, body: text || "Update your server to use Doom." };
  if (state === "refused") return { title: `${appName}: Doom can't use this server`, body: text };
  return null;
}

/** The tray's short line for the hands' state. */
function handsTip(state) {
  return { linked: "Doom: linked to your server", link_lost: "Doom: lost the server — stopped",
    update_server: "Doom: update your server", refused: "Doom: refused by the server" }[state] || "";
}

module.exports = { handsWanted, handsEnv, handsNeedRestart, handsNotice, handsTip };
