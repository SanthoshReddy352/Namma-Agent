// Phase 26.3: Doom's on-screen layer — the agent's cursor, target highlights, the "using your
// computer" border and Guide-mode ink, drawn in one transparent, click-through window per display.
//
// The backend sends physical pixels in virtual-desktop space (what SendInput and UI Automation
// use); a layer window works in DIPs relative to its own display. `screen.screenToDipPoint` does
// the per-monitor conversion on Windows (each display has its own scale, and a display left of or
// above the primary one has a negative origin). Everything here is pure so it can be tested with a
// fake `screen`.
"use strict";

// How long a layer event stays meaningful: the bus replays missed events after a reconnect, and a
// glide from ten seconds ago would only confuse.
const STALE_MS = 3000;
// With nothing on screen for this long, the layer windows are closed (they cost a renderer each).
const IDLE_CLOSE_MS = 60_000;
const OPS = new Set(["cursor", "border", "ink", "clear"]);
const INK_KINDS = new Set(["pointer", "circle", "arrow", "note", "text"]);
const CURSOR_ACTIONS = new Set(["move", "click", "double_click", "right_click", "type", "press", "scroll", "drag", "focus",
  "select", "toggle", "expand", "collapse", "set_value"]);

function layerWindowOptions({ preload, bounds, title }) {
  return {
    x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height,
    title,
    frame: false,
    transparent: true,
    backgroundColor: "#00000000",
    hasShadow: false,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    focusable: false,         // never takes focus: the agent's keys go to the app underneath
    alwaysOnTop: true,
    enableLargerThanScreen: true,
    show: false,
    webPreferences: { preload, contextIsolation: true, nodeIntegration: false, sandbox: true, backgroundThrottling: false },
  };
}

/** A key that changes whenever a display's place, size or scale does, so its window is rebuilt. */
function displayKey(d) {
  const b = d.bounds || {};
  return `${d.id}:${b.x},${b.y},${b.width}x${b.height}@${d.scaleFactor || 1}`;
}

/** Which layer windows to make and which to close, for the displays there are now.
 * `existing` maps display id → key of the window it has. */
function planLayers(existing, displays) {
  const want = new Map(displays.map((d) => [String(d.id), d]));
  const create = [];
  const close = [];
  for (const [id, key] of existing) {
    const d = want.get(String(id));
    if (!d || displayKey(d) !== key) close.push(String(id));
  }
  for (const [id, d] of want) {
    if (!existing.has(id) || close.includes(id)) create.push(d);
  }
  return { create, close };
}

const inside = (b, p) => p.x >= b.x && p.x < b.x + b.width && p.y >= b.y && p.y < b.y + b.height;

function nearest(displays, p) {
  let best = null;
  let bestD = Infinity;
  for (const d of displays) {
    const b = d.bounds;
    const dx = Math.max(b.x - p.x, 0, p.x - (b.x + b.width - 1));
    const dy = Math.max(b.y - p.y, 0, p.y - (b.y + b.height - 1));
    const dist = dx * dx + dy * dy;
    if (dist < bestD) { best = d; bestD = dist; }
  }
  return best;
}

/** A physical screen point → the display it's on and the point in that display's layer (DIPs). */
function toLayerPoint(p, { displays, toDip }) {
  if (!displays.length || !p || !Number.isFinite(p.x) || !Number.isFinite(p.y)) return null;
  const dip = toDip({ x: Math.round(p.x), y: Math.round(p.y) });
  const d = displays.find((x) => inside(x.bounds, dip)) || nearest(displays, dip);
  return { id: String(d.id), x: dip.x - d.bounds.x, y: dip.y - d.bounds.y };
}

/** A physical rect [x, y, w, h] → the layer of the display its centre is on, in DIPs. */
function toLayerRect(r, ctx) {
  if (!Array.isArray(r) || r.length !== 4 || !r.every(Number.isFinite) || r[2] <= 0 || r[3] <= 0) return null;
  const [x, y, w, h] = r;
  const c = toLayerPoint({ x: x + w / 2, y: y + h / 2 }, ctx);
  if (!c) return null;
  const a = ctx.toDip({ x: Math.round(x), y: Math.round(y) });
  const b = ctx.toDip({ x: Math.round(x + w), y: Math.round(y + h) });
  const d = ctx.displays.find((dd) => String(dd.id) === c.id);
  return { id: c.id, x: a.x - d.bounds.x, y: a.y - d.bounds.y, width: Math.max(1, b.x - a.x), height: Math.max(1, b.y - a.y) };
}

const clip = (s, n) => String(s == null ? "" : s).slice(0, n);

/** One backend `desktop_layer` event → what to send to which display's layer: [[id, payload], …].
 * `state.cursorOn` is the display the agent's cursor was last drawn on (updated here). */
function routeLayerEvent(msg, ctx, state = {}, now = Date.now()) {
  if (!msg || !OPS.has(msg.op)) return [];
  if (Number.isFinite(msg.ts) && now - msg.ts * 1000 > STALE_MS) return [];
  const all = ctx.displays.map((d) => String(d.id));
  if (msg.op === "border") {
    const label = clip(msg.label, 120);
    return all.map((id) => [id, { op: "border", on: !!msg.on, label }]);
  }
  if (msg.op === "clear") return all.map((id) => [id, { op: "clear", what: msg.what === "ink" ? "ink" : "all" }]);
  if (msg.op === "cursor") {
    const at = toLayerPoint({ x: msg.x, y: msg.y }, ctx);
    if (!at) return [];
    const action = CURSOR_ACTIONS.has(msg.action) ? msg.action : "move";
    const out = { op: "cursor", x: at.x, y: at.y, action, ms: Math.max(0, Math.min(2000, Number(msg.ms) || 0)) };
    if (msg.to) {
      const to = toLayerPoint({ x: msg.to[0], y: msg.to[1] }, ctx);
      if (to && to.id === at.id) out.to = { x: to.x, y: to.y };
    }
    if (msg.rect) {
      const r = toLayerRect(msg.rect, ctx);
      if (r && r.id === at.id) out.rect = { x: r.x, y: r.y, width: r.width, height: r.height };
    }
    if (action === "scroll") out.amount = Number(msg.amount) || 0;
    if (action === "type") out.text = clip(msg.text, 40);
    if (msg.label) out.label = clip(msg.label, 80);
    const sends = [];
    if (state.cursorOn && state.cursorOn !== at.id && all.includes(state.cursorOn)) {
      sends.push([state.cursorOn, { op: "cursor-hide" }]);
    }
    state.cursorOn = at.id;
    sends.push([at.id, out]);
    return sends;
  }
  // ink
  const kind = INK_KINDS.has(msg.kind) ? msg.kind : null;
  if (!kind) return [];
  const at = toLayerPoint({ x: msg.x, y: msg.y }, ctx);
  if (!at) return [];
  const ink = { op: "ink", id: clip(msg.id, 40) || `i${Math.round(now)}`, kind, x: at.x, y: at.y, text: clip(msg.text, 200) };
  if (kind === "arrow" && msg.to) {
    const to = toLayerPoint({ x: msg.to[0], y: msg.to[1] }, ctx);
    if (to && to.id === at.id) ink.to = { x: to.x, y: to.y };
    else return [];
  }
  if (kind === "circle") {
    // A radius in physical pixels → DIPs on that display.
    const d = ctx.displays.find((dd) => String(dd.id) === at.id);
    ink.r = Math.max(8, Math.min(600, Math.round((Number(msg.r) || 40) / (d.scaleFactor || 1))));
  }
  return [[at.id, ink]];
}

module.exports = {
  STALE_MS, IDLE_CLOSE_MS, layerWindowOptions, displayKey, planLayers, toLayerPoint, toLayerRect, routeLayerEvent,
};
