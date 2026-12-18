// Phase 26.8: Doom's voice — the panel's microphone, live partial words, the silence end, an ask
// started early from stable partial speech, and the short spoken status phrases.
//
// Dictation is the path for every provider: the server's engine (Settings → Voice: system, cloud,
// Indian languages) or the browser's own recognizer. With a free local engine the recording is
// re-read every 2 s while you speak, so the words show up live (the composer's preview).
import { silenceGate } from "./voiceOrb.js";
import {
  PREVIEW_EVERY_MS, canPreviewDictation, dictationEngine, startBrowserDictation, startRecording, transcribe, voiceStatus,
} from "./voice.js";

/** The silence gate for Doom: you stop talking for 1.1 s and the ask goes (the voice orb's gate). */
export const DOOM_GATE = { hangMs: 1100, noSpeechMs: 7000, maxMs: 60000 };
/** An ask may start early once the partial words are stable and you've talked this long. */
export const EARLY_AFTER_MS = 2000;
const EARLY_MIN_WORDS = 3;

/** Two transcripts say the same thing (case, punctuation and spacing aside). */
export function sameAsk(a, b) {
  const norm = (t) => String(t || "").toLowerCase().replace(/[^\p{L}\p{N}\s]/gu, " ").replace(/\s+/g, " ").trim();
  return !!norm(a) && norm(a) === norm(b);
}

/** Whether to start the ask before you've finished: the last two partial transcripts agree, they
 * have a few words, and you've been talking at least EARLY_AFTER_MS. `partials` is
 * [{ text, at }] (ms since listening began); returns the text to start with, or "". */
export function earlyAsk(partials, spokeFor) {
  if (!Array.isArray(partials) || partials.length < 2 || !(spokeFor >= EARLY_AFTER_MS)) return "";
  const [a, b] = partials.slice(-2);
  const text = String(b?.text || "").trim();
  if (text.split(/\s+/).length < EARLY_MIN_WORDS) return "";
  return sameAsk(a?.text, text) ? text : "";
}

/** The final words against the ask started early: "confirm" it, or "restart" with the final words. */
export const earlyOutcome = (early, final) => (sameAsk(early, final) ? "confirm" : "restart");

/** A short phrase to say when the run changes (spoken replies, off by default), or "". */
export function spokenPhrase(prev, next) {
  if (!prev || !next || prev.phase === next.phase && !!prev.approval === !!next.approval) return "";
  if (next.approval && !prev.approval) return "Need you for this one.";
  if (next.phase === "paused" && prev.phase !== "paused") return "Paused. Say carry on when you're done.";
  if (next.phase === "error") return "Something went wrong.";
  if (next.phase === "done" && prev.phase !== "done") {
    if (next.notice === "Stopped.") return "Stopped.";
    const first = String(next.text || "").replace(/\s+/g, " ").trim().split(/(?<=[.!?])\s/)[0] || "";
    return first && first.length <= 120 ? first : "Done.";
  }
  if (next.phase === "thinking" && ["listening", "typing", "idle"].includes(prev.phase)) return "On it.";
  return "";
}

/** Listen once. Calls onPartial(text) while you speak (when the engine allows), onLevel(rms),
 * and onDone(text) when you stop ("" = nothing heard), or onError(message). Returns
 * { finish() — stop now and use what was said, cancel() — drop it }, or null when no engine. */
export async function listen({ onPartial, onLevel, onDone, onError, gate = DOOM_GATE } = {}) {
  const engine = await dictationEngine();
  if (!engine) return null;
  let over = false;
  const done = (text) => { if (!over) { over = true; onDone?.(String(text || "").trim()); } };
  const fail = (msg) => { if (!over) { over = true; onError?.(msg); } };

  if (engine === "browser") {
    let last = "";
    const rec = startBrowserDictation({
      onText: (text, final) => { last = text; if (!final) onPartial?.(text); },
      onEnd: () => done(last),
      onError: (e) => (e === "no-speech" ? done("") : fail("The microphone isn't available.")),
    });
    return { finish: () => rec.stop(), cancel: () => { over = true; rec.cancel(); } };
  }

  const st = await voiceStatus();
  const preview = canPreviewDictation(st);
  const g = silenceGate(gate);
  let rec = null;
  let timer = null;
  let busy = false;
  const stopPreview = () => { if (timer) clearInterval(timer); timer = null; };
  const end = async (how) => {
    if (over || !rec) return;
    const r = rec;
    rec = null;
    stopPreview();
    if (how === "cancel") { r.cancel(); done(""); return; }
    try {
      const wav = await r.stop();
      const { text } = await transcribe(wav);
      done(text);
    } catch (e) {
      fail(e?.message || "Dictation failed.");
    }
  };
  try {
    rec = await startRecording({
      onLevel: (lv) => {
        onLevel?.(lv);
        const r = g.push(lv, performance.now());
        if (r === "stop") end("stop");
        else if (r === "cancel") end("cancel");
      },
    });
  } catch {
    fail("The microphone isn't available.");
    return null;
  }
  if (preview && onPartial) {
    timer = setInterval(async () => {
      if (busy || !rec || !g.spoke) return;
      busy = true;
      try {
        const { text } = await transcribe(rec.snapshot());
        if (!over && text?.trim()) onPartial(text.trim());
      } catch { /* the final read still comes */ } finally { busy = false; }
    }, PREVIEW_EVERY_MS);
  }
  return {
    finish: () => end(g.spoke ? "stop" : "cancel"),
    cancel: () => { over = true; if (rec) { stopPreview(); rec.cancel(); rec = null; } },
  };
}

// ── the wake word's hand-off ──────────────────────────────────────────────
// "Hey {name}, …" opens the voice orb; when what you said is something to do on the screen,
// the orb hands it to Doom's panel instead of a chat (26.8). With a realtime voice model the
// model decides (ask_agent's `doom` flag); with dictation this check does.
const SCREEN_WORDS = new RegExp([
  String.raw`\b(click|double[- ]click|right[- ]click|tap on|scroll (up|down|left|right)|drag)\b`,
  String.raw`\b(on|in) (my|the|this) (screen|window|page|tab|dialog|form|app)\b`,
  String.raw`\bthis (window|page|tab|dialog|form|field|button|box)\b`,
  String.raw`\b(type|write|enter) .{1,60} (in|into) (the|this|that)\b`,
  String.raw`\b(fill (in|out)|tick|untick|check the box|press the|hit the) \b`,
  String.raw`\b(switch|go) to (the|my)? ?(other|next|previous|last)? ?(tab|window)\b`,
  String.raw`\b(close|minimi[sz]e|maximi[sz]e) (this|the|that) (tab|window|app|dialog)\b`,
  String.raw`\bopen .{1,40} (and|then) (click|type|turn|go|change|set|find|press|select)\b`,
  String.raw`\b(turn|switch) (on|off) .{1,40} in (the )?settings\b`,
  String.raw`\bshow me (how|where) to\b`,
].join("|"), "i");

/** Whether a spoken ask is a task to do on the computer's screen (it then goes to Doom). */
export function isScreenTask(text) {
  const t = String(text || "").trim();
  return t.length >= 4 && SCREEN_WORDS.test(t);
}
