// Doom's panel (Phase 26.2): the state of one run, driven by the same /ws events as the
// chat. Pure, so it is tested without a socket. Until Doom's own loop (26.7) a run is an
// ordinary agent turn in its own chat (titled from the ask), so history, audit and
// replay work as for any chat.

export const PHASES = ["idle", "listening", "typing", "thinking", "acting", "paused", "needs-you", "done", "error"];

// What the panel tells the shell (doom:state), so the shortcut knows what a press means.
export const shellPhase = (phase) => ({
  idle: "closed", listening: "listening", typing: "typing", done: "closed", error: "closed",
}[phase] || "running");

export const initialRun = {
  phase: "idle", ref: null, sessionId: null, ask: "", text: "", steps: [], approval: null,
  error: "", startedAt: null, endedAt: null, costInr: null, notice: "", screenSent: false,
  pausedFrom: null, pauseReason: "", countdown: null, consent: null,
};

const LIVE = new Set(["thinking", "acting", "needs-you", "paused"]);

/** "carry on", "go on", "continue", "resume" (and a few more): while paused, these resume the
 * run instead of starting a new one (typed now; spoken once Doom's voice lands, 26.8). */
export function isCarryOn(text) {
  const t = String(text || "").trim().toLowerCase().replace(/[.!,]+$/g, "").replace(/\s+/g, " ");
  return /^(ok(ay)?,? )?(please )?(carry on|go on|go ahead|continue|keep going|resume|you can continue)( please)?$/.test(t);
}

// Tools that send a picture of the screen to the model (26.4): after one, the panel says so.
export const SCREEN_TOOLS = new Set(["screen_look", "desktop_screenshot", "desktop_point", "doom_look", "doom_do"]);

/** "Screen → Anthropic" once a picture of the screen went to the model in this run, else "". */
export const screenLine = (run, provider) => (run.screenSent ? `Screen → ${provider || "the model"}` : "");

/** 26.10: the panel's label from /api/doom/destination: "this PC" for a local model. 26.11: with a
 *  hosted brain the pictures pass through the user's server ("your server → NVIDIA NIM"), and a
 *  model "on this PC" from the server's side is on the server. */
export function destinationLabel(dest) {
  if (!dest) return "";
  if (dest.via_server) return dest.local ? "your server" : `your server → ${dest.label || "the model"}`;
  return dest.local ? "this PC" : dest.label || "";
}

/** The active provider's name from /api/providers ({providers, active}). */
export function providerLabel(info) {
  const id = info?.active?.type || "";
  const p = (info?.providers || []).find((x) => x.id === id);
  return p?.label || id;
}

const STEP_CAP = 40;

const titleCase = (tool) => {
  const n = String(tool || "a tool").replace(/[_-]+/g, " ").trim();
  return n ? n[0].toUpperCase() + n.slice(1) : "A tool";
};

/** The one argument worth showing for a step ("notepad", "dark mode", a URL), shortened. */
/** One doom_do step in a few words: "click #4", "type “hello”", "press ctrl+s". */
export function doomStep(st) {
  if (!st || typeof st !== "object") return "";
  const where = st.mark != null && st.mark !== "" ? ` #${st.mark}` : (st.x != null ? ` (${st.x}, ${st.y})` : "");
  const label = typeof st.label === "string" && st.label.trim() ? ` ${st.label.trim()}` : "";
  if (st.do === "type") return `type “${String(st.text || "").slice(0, 24)}${String(st.text || "").length > 24 ? "…" : ""}”${where}`;
  if (["press", "hold", "release"].includes(st.do)) return `${st.do} ${st.key || ""}`.trim();
  if (st.do === "open") return `open ${st.app || ""}`.trim();
  if (st.do === "wait") return `wait ${st.ms ?? 500} ms`;
  return `${st.do || "step"}${where}${label}`;
}

export function argHint(args) {
  const a = args && typeof args === "object" ? args : {};
  if (Array.isArray(a.steps)) {        // 26.7: doom_do's batch
    const parts = a.steps.slice(0, 3).map(doomStep).filter(Boolean);
    const more = a.steps.length > 3 ? ` +${a.steps.length - 3}` : "";
    return parts.length ? `${parts.join(", ")}${more}` : "";
  }
  for (const k of ["name", "title", "app", "query", "url", "path", "city", "text", "summary", "command", "cmd"]) {
    const v = a[k];
    if (typeof v === "string" && v.trim()) {
      const t = v.trim().split("\n")[0];
      return t.length > 60 ? `${t.slice(0, 59)}…` : t;
    }
  }
  return "";
}

/** A tool's summary (its first line) is shown only when it reads like a sentence: short, not raw
 * output (JSON, a fetched page, an error dump, a tool listing). */
function plainSummary(summary) {
  const s = typeof summary === "string" ? summary.trim().split("\n")[0].trim() : "";
  if (!s || s.length > 110) return "";
  if (/^[[{<]|^error\b|tool_call|https?:\/\//i.test(s)) return "";
  return s;
}

/** One line per step, in plain words: "Clicked Save in Notepad" when the tool says so, else
 * "Open app: notepad", with "— failed" / "— you declined" when it didn't happen. */
export function stepLine(tool, args, summary, state = "running") {
  const base = `${titleCase(tool)}${argHint(args) ? `: ${argHint(args)}` : ""}`;
  const said = plainSummary(summary);
  if (state === "fail") return /declin|denied|not approved/i.test(String(summary || "")) ? `${base} — you declined` : `${base} — failed`;
  if (state === "stopped") return `${base} — stopped`;
  if (said && /declin/i.test(said)) return `${base} — you declined`;
  return said || base;
}

/** Fold one server event into the run. Events for other chats are ignored. */
export function reduceRun(state, msg) {
  if (!msg || typeof msg !== "object") return state;
  // 26.6: the agent paused because you took over the computer (not tied to one chat: the
  // desktop has one user). Only a live run shows it.
  if (msg.type === "doom_pause") {
    if (msg.paused && LIVE.has(state.phase) && state.phase !== "paused") {
      return { ...state, phase: "paused", pausedFrom: state.phase, pauseReason: msg.reason || "" };
    }
    if (!msg.paused && state.phase === "paused") {
      return { ...state, phase: state.pausedFrom || "thinking", pausedFrom: null, pauseReason: "" };
    }
    return state;
  }
  if (msg.type === "session_started" && msg.client_ref && msg.client_ref === state.ref) {
    return { ...state, sessionId: msg.session_id };
  }
  const mine = state.sessionId ? msg.session_id === state.sessionId
    : (msg.client_ref && msg.client_ref === state.ref);
  if (!mine || state.phase === "idle") return state;
  const now = msg.__now ?? Date.now();
  // Once a run has ended (stopped, done, failed), late events can't restart it: seen live, a
  // token that was already on its way after Stop put the panel back to "Thinking".
  if ((state.phase === "done" || state.phase === "error") && msg.type !== "turn_result" && msg.type !== "turn_usage") {
    return state;
  }
  switch (msg.type) {
    case "thinking":
    case "preamble":
      return state.phase === "acting" || state.phase === "paused" ? state : { ...state, phase: "thinking" };
    case "token": {
      const phase = state.phase === "paused" ? "paused" : state.approval ? "needs-you" : "thinking";
      return { ...state, phase, text: state.text + (msg.text || "") };
    }
    case "tool_started": {
      const step = { id: msg.call_id || `s${state.steps.length}`, tool: msg.tool || msg.name, args: msg.args,
        line: stepLine(msg.tool || msg.name, msg.args, "", "running"), state: "running" };
      return { ...state, phase: state.phase === "paused" ? "paused" : "acting", steps: [...state.steps, step].slice(-STEP_CAP) };
    }
    case "tool_finished": {
      const steps = [...state.steps];
      const isRun = (t) => t.state === "running" && t.tool === msg.tool;
      let i = msg.call_id ? steps.findIndex((t) => isRun(t) && t.id === msg.call_id) : -1;
      if (i < 0) i = steps.findIndex(isRun);
      if (i >= 0) steps[i] = { ...steps[i], state: msg.ok ? "ok" : "fail",
        line: stepLine(steps[i].tool, steps[i].args, msg.summary, msg.ok ? "ok" : "fail"),
        undo: msg.undo || steps[i].undo };
      return { ...state, steps, screenSent: state.screenSent || (!!msg.ok && SCREEN_TOOLS.has(msg.tool)) };
    }
    case "doom_notice": {          // 26.7: a budget notice ("half of its time used")
      const step = { id: `n${state.steps.length}-${now}`, tool: "doom_notice", args: {}, line: msg.text || "", state: "ok" };
      return msg.text ? { ...state, steps: [...state.steps, step].slice(-STEP_CAP) } : state;
    }
    case "doom_consent":           // 26.10: the first run with this provider asks once
      return { ...state, consent: { provider: msg.provider, label: msg.label || "", text: msg.text || "" } };
    case "doom_countdown":         // 26.9: a close chord (or a step allowed for this chat) in 3 s
      return { ...state, countdown: { id: msg.id, text: msg.text || "", seconds: msg.seconds || 3, at: now } };
    case "doom_countdown_done":
      return state.countdown?.id === msg.id ? { ...state, countdown: null } : state;
    case "approval_request":
      return { ...state, phase: "needs-you", approval: { id: msg.id, tool: msg.tool, args: msg.args, reason: msg.reason || "" } };
    case "approval_resolved":
      return { ...state, phase: "thinking", approval: null };
    case "turn_result":
      return { ...state, countdown: null, phase: "done", pausedFrom: null, pauseReason: "", text: msg.content ?? state.text, approval: null, endedAt: now,
        costInr: typeof msg.cost_inr === "number" ? msg.cost_inr : state.costInr,
        steps: state.steps.map((t) => (t.state === "running" ? { ...t, state: "ok" } : t)) };
    case "turn_usage":
      return typeof msg.stats?.cost_inr === "number" ? { ...state, costInr: msg.stats.cost_inr } : state;
    case "error":
      return { ...state, phase: "error", error: msg.message || "Something went wrong.", approval: null, endedAt: now };
    case "stopped":
      return { ...state, phase: "done", notice: "Stopped.", pausedFrom: null, pauseReason: "", approval: null, endedAt: now,
        steps: state.steps.map((t) => (t.state === "running" ? { ...t, state: "stopped", line: stepLine(t.tool, t.args, "", "stopped") } : t)) };
    default:
      return state;
  }
}

/** A new run for an ask: a fresh chat each time (Doom runs are their own sessions). */
export function startRun(ask, now = Date.now(), mode = "background") {
  return { ...initialRun, phase: "thinking", ref: `d${now.toString(36)}`, ask: ask.trim(), startedAt: now, mode };
}

/** Doom's modes (26.7), in the picker's order. */
export const MODES = [
  { id: "guide", label: "Guide", hint: "Shows you where to click; never acts" },
  { id: "background", label: "Background", hint: "Acts through the apps' own controls; your mouse and keyboard stay yours" },
  { id: "drive", label: "Drive", hint: "Uses your real mouse and keyboard" },
];

/** The socket message that starts the run: a new chat, which the server titles from its
 * first exchange like any other. Approvals come back on this socket, so the panel answers them. */
export function runMessage(run) {
  return { type: "user_input", text: run.ask, session_id: null, client_ref: run.ref, mode: "agent",
           origin: "doom", doom_mode: run.mode || "background" };
}

/** "0:07" for the elapsed time. */
export function elapsed(run, now = Date.now()) {
  if (!run.startedAt) return "";
  const s = Math.max(0, Math.floor(((run.endedAt ?? now) - run.startedAt) / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** "₹0.42", or "" when the cost isn't known (yet). */
export const costLine = (run) => (typeof run.costInr === "number" ? `₹${run.costInr.toFixed(2)}` : "");

/** The state label next to the coin. */
export function phaseLabel(run) {
  return {
    idle: "Ready", listening: "Listening", typing: "Type what to do", thinking: "Thinking",
    acting: "Working", paused: "Paused — you're using the computer", "needs-you": "Needs you",
    done: run.notice || "Done", error: "Something went wrong",
  }[run.phase] || "";
}

/** The coin's animation for a phase (VoiceCoin states). */
export const coinState = (phase) => ({
  listening: "listening", thinking: "thinking", acting: "acting", "needs-you": "waiting", paused: "waiting",
}[phase] || "idle");

/** What an approval is for, so it can be judged: the command, the app, the text. */
export function approvalDetail(args) {
  const a = args && typeof args === "object" ? args : {};
  for (const k of ["command", "cmd", "code", "text", "url", "path", "app", "name"]) {
    if (typeof a[k] === "string" && a[k].trim()) {
      const v = a[k].trim();
      return v.length > 200 ? `${v.slice(0, 199)}…` : v;
    }
  }
  const j = JSON.stringify(a);
  return j && j !== "{}" ? (j.length > 200 ? `${j.slice(0, 199)}…` : j) : "";
}

/** The undo hint from the last step that offered one. */
export function undoHint(run) {
  for (let i = run.steps.length - 1; i >= 0; i--) {
    const u = run.steps[i].undo;
    if (u) return typeof u === "string" ? u : u.hint || u.label || "";
  }
  return "";
}

/** 26.9: whole seconds left on the countdown pill (never below 0). */
export function countdownLeft(cd, now = Date.now()) {
  if (!cd) return 0;
  return Math.max(0, Math.ceil(cd.seconds - (now - cd.at) / 1000));
}
