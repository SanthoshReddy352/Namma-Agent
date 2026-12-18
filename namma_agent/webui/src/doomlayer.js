// Phase 26.3: the on-screen layer's state — the agent's cursor, the target it's about to act on,
// the "using your computer" border and Guide-mode ink. Events come from the shell, already in this
// window's own coordinates (DIPs, relative to its display).

export const HIGHLIGHT_MS = 600;     // a target stays outlined this long after the cursor lands
export const CURSOR_IDLE_MS = 4000;  // the cursor fades out after this long with nothing new
export const MAX_INK = 20;
export const INK_KINDS = ["pointer", "circle", "arrow", "note", "text"];

export const initialLayer = { cursor: null, highlight: null, border: { on: false, label: "" }, ink: [], seq: 0 };

const num = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);

/** Fold one shell event (`{type: "layer", op, …}`) into the layer's state. */
export function reduceLayer(state, ev) {
  if (!ev || typeof ev !== "object") return state;
  const seq = state.seq + 1;
  switch (ev.op) {
    case "cursor": {
      const prev = state.cursor;
      const cursor = {
        x: num(ev.x), y: num(ev.y),
        // Glide only from where the cursor was still showing; otherwise it appears in place.
        glide: prev && prev.visible ? Math.max(0, num(ev.ms)) : 0,
        action: ev.action || "move", to: ev.to || null, amount: num(ev.amount), text: ev.text || "",
        label: ev.label || "", visible: true, seq,
      };
      const highlight = ev.rect ? { ...ev.rect, until: cursor.glide + HIGHLIGHT_MS, seq } : null;
      return { ...state, cursor, highlight, seq };
    }
    case "cursor-hide":
      return state.cursor ? { ...state, cursor: { ...state.cursor, visible: false }, highlight: null, seq } : state;
    case "border":
      return { ...state, border: { on: !!ev.on, label: String(ev.label || "") }, seq };
    case "ink": {
      if (!INK_KINDS.includes(ev.kind)) return state;
      const item = { id: String(ev.id || `i${seq}`), kind: ev.kind, x: num(ev.x), y: num(ev.y),
        to: ev.to || null, r: num(ev.r) || 40, text: String(ev.text || "") };
      const ink = [...state.ink.filter((i) => i.id !== item.id), item].slice(-MAX_INK);
      return { ...state, ink, seq };
    }
    case "remove-ink":
      return { ...state, ink: state.ink.filter((i) => i.id !== ev.id), seq };
    case "clear":
      if (ev.what === "ink") return { ...state, ink: [], seq };
      return { ...state, ink: [], highlight: null, cursor: state.cursor ? { ...state.cursor, visible: false } : null, seq };
    default:
      return state;
  }
}

/** What the cursor shows when it lands: a ripple for clicks, a caret for typing, a direction for
 * scrolling, a trail for a drag. */
export function landingEffect(action, amount = 0) {
  if (action === "click" || action === "right_click" || action === "toggle" || action === "select"
      || action === "expand" || action === "collapse") return { kind: "ripple", count: 1 };
  if (action === "double_click") return { kind: "ripple", count: 2 };
  if (action === "type" || action === "set_value" || action === "press" || action === "focus") return { kind: "caret" };
  if (action === "scroll") return { kind: "scroll", dir: amount < 0 ? "up" : "down" };
  if (action === "drag") return { kind: "drag" };
  return null;
}

/** The arrow head for an ink arrow from (x1, y1) to (x2, y2), as an SVG points string. */
export function arrowHead(x1, y1, x2, y2, size = 14) {
  const a = Math.atan2(y2 - y1, x2 - x1);
  const p = (ang) => `${(x2 - size * Math.cos(ang)).toFixed(1)},${(y2 - size * Math.sin(ang)).toFixed(1)}`;
  return `${x2},${y2} ${p(a - Math.PI / 7)} ${p(a + Math.PI / 7)}`;
}
