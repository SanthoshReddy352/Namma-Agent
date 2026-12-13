// Phase 20.7: the nudge card, a small always-on-top window in the bottom-right
// corner. The backend publishes desktop_nudge only when no messaging channel
// reached the user. When the app window is in front, the in-app toast already
// shows the nudge, so no card is drawn. Pure helpers, so they can be tested.
"use strict";

const CARD_WIDTH = 380;
const CARD_MIN_HEIGHT = 120;
const CARD_MAX_HEIGHT = 320;
const MARGIN = 16;

/** Bottom-right of the work area (above the taskbar / dock). */
function cardBounds(workArea, height = CARD_MIN_HEIGHT) {
  const h = Math.max(CARD_MIN_HEIGHT, Math.min(CARD_MAX_HEIGHT, Math.round(Number(height) || 0)));
  const w = Math.min(CARD_WIDTH, workArea.width - 2 * MARGIN);
  return {
    x: Math.round(workArea.x + workArea.width - w - MARGIN),
    y: Math.round(workArea.y + workArea.height - h - MARGIN),
    width: w,
    height: h,
  };
}

/** Draw a card unless the app window is in front (its own toast covers it). */
function shouldShowCard(nudge, { mainFocused = false } = {}) {
  if (!nudge || typeof nudge !== "object") return false;
  if (!String(nudge.title || "").trim()) return false;
  return !mainFocused;
}

/** How long the card stays: time-sensitive nudges wait for you, briefs linger. */
function cardDuration(nudge) {
  if (nudge && nudge.time_sensitive) return 0;            // 0 = until acted on or closed
  return nudge && nudge.source === "brief" ? 20000 : 12000;
}

/** Where "Open" goes in the app. */
function nudgeRoute(nudge) {
  if (!nudge) return "/";
  if (nudge.task_id || ["follow_up", "commitment", "draft", "task", "bill"].includes(nudge.category)) return "/tasks";
  if (nudge.source === "brief") return "/";
  return "/settings/proactivity";
}

/** Only the fields the card shows: nothing else from the event reaches it. */
function cardPayload(msg) {
  const s = (v, n) => String(v == null ? "" : v).slice(0, n);
  return {
    nudge_id: s(msg.nudge_id, 40), title: s(msg.title, 160), body: s(msg.body, 600),
    why: s(msg.why, 400), source: s(msg.source, 24), category: s(msg.category, 24),
    task_id: msg.task_id == null ? null : msg.task_id, time_sensitive: !!msg.time_sensitive,
  };
}

module.exports = { CARD_WIDTH, CARD_MIN_HEIGHT, CARD_MAX_HEIGHT, MARGIN, cardBounds, shouldShowCard,
  cardDuration, nudgeRoute, cardPayload };
