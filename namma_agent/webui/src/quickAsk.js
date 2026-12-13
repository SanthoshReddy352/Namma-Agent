import { attachmentBlock } from "./attachments.js";

// Quick Ask overlay (Phase 19.1): the turn state for one ask, driven by the same
// /ws events as the main chat. Pure, so it is tested without a socket.

export const initialAsk = { status: "idle", ref: null, sessionId: null, text: "", tools: [], error: "", approval: false };

/** Fold one server event into the ask. Events for other chats are ignored. */
export function reduceAsk(state, msg) {
  if (!msg || typeof msg !== "object") return state;
  if (msg.type === "session_started" && msg.client_ref && msg.client_ref === state.ref) {
    return { ...state, sessionId: msg.session_id };
  }
  const mine = state.sessionId ? msg.session_id === state.sessionId
    : (msg.client_ref && msg.client_ref === state.ref);
  if (!mine) return state;
  switch (msg.type) {
    case "token":
      return { ...state, status: "streaming", text: state.text + (msg.text || "") };
    case "tool_started":
      return { ...state, tools: [...state.tools, msg.name || "tool"].slice(-4) };
    case "approval_request":
      return { ...state, approval: true };
    case "approval_resolved":
      return { ...state, approval: false };
    case "turn_result":
      return { ...state, status: "done", text: msg.content ?? state.text, approval: false };
    case "error":
      return { ...state, status: "error", error: msg.message || "Something went wrong." };
    case "stopped":
      return { ...state, status: "done" };
    default:
      return state;
  }
}

/** The text sent as the user turn: the ticked context, the question, any screenshot. */
export function composeAsk({ context = "", question = "", attachments = [] }) {
  let out = [context, question.trim()].filter(Boolean).join("\n\n");
  if (attachments.length) {
    out += `\n\n${attachmentBlock(attachments)}`;
  }
  return out.trim();
}

/** Crop rectangle (in image pixels) from a drag on the shown preview. */
export function cropRect(drag, shown, natural) {
  if (!drag || !shown?.width || !shown?.height) return null;
  const sx = natural.width / shown.width, sy = natural.height / shown.height;
  const x = Math.max(0, Math.min(drag.x0, drag.x1)), y = Math.max(0, Math.min(drag.y0, drag.y1));
  const w = Math.abs(drag.x1 - drag.x0), h = Math.abs(drag.y1 - drag.y0);
  if (w < 8 || h < 8) return null;                           // a click, not a drag
  return {
    x: Math.round(x * sx), y: Math.round(y * sy),
    width: Math.min(natural.width - Math.round(x * sx), Math.round(w * sx)),
    height: Math.min(natural.height - Math.round(y * sy), Math.round(h * sy)),
  };
}
