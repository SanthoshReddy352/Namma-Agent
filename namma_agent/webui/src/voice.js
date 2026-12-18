// Phase 9: OS-native voice from the web UI.
//
// Dictation records the microphone as 16 kHz mono PCM WAV and sends it to the
// server, which transcribes it with the operating system's own engine
// (Windows SAPI) or the configured cloud endpoint. Read-aloud asks the server
// for a WAV in a system voice and plays it. Either falls back to the browser's
// Web Speech API when the server has no engine or the user picked "Browser"
// (Settings → Behavior → Voice).
import { getAuthToken } from "./api.js";

let statusPromise = null;
export function voiceStatus(refresh = false) {
  if (!statusPromise || refresh) {
    statusPromise = fetch("/api/voice", { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null)).catch(() => null);
  }
  return statusPromise;
}

// Settings changed a voice preference: apply it now (the server copy saves
// in the background), so the next read-aloud / dictation uses it.
export function setVoicePrefs(patch) {
  statusPromise = (statusPromise || voiceStatus()).then((st) => st && ({ ...st, prefs: { ...(st.prefs || {}), ...patch } }));
}

function authHeaders(extra = {}) {
  const t = getAuthToken();
  return t ? { ...extra, "X-Namma-Token": t } : extra;
}

const browserSttCtor = () => (typeof window !== "undefined" && (window.SpeechRecognition || window.webkitSpeechRecognition)) || null;
export const browserTtsSupported = () => typeof window !== "undefined" && "speechSynthesis" in window;

// Which engine dictation should use: "server" or "browser" (or null = none).
export async function dictationEngine() {
  const st = await voiceStatus();
  const pref = st?.prefs?.stt_engine || "auto";
  const micOk = typeof navigator !== "undefined" && !!navigator.mediaDevices?.getUserMedia;
  if (pref === "indic" && st?.indic?.stt && micOk) return "server";   // Phase 22.5: Whisper via the server
  const serverOk = !!(st?.stt?.system || st?.stt?.cloud);
  if (pref === "browser") return browserSttCtor() ? "browser" : (serverOk && micOk ? "server" : null);
  if (serverOk && micOk) return "server";
  return browserSttCtor() ? "browser" : null;
}

// Which engine read-aloud should use: "server" or "browser" (or null).
export async function speechEngine() {
  const st = await voiceStatus();
  const pref = st?.prefs?.tts_engine || "auto";
  if (pref === "indic" && st?.indic) return "server";               // Phase 22.5: Indian-language voices
  if (pref === "browser") return browserTtsSupported() ? "browser" : (st?.tts?.system ? "server" : null);
  if (st?.tts?.system) return "server";
  return browserTtsSupported() ? "browser" : null;
}

// ── WAV encoding ──────────────────────────────────────────────────────────

export function downsample(input, fromRate, toRate = 16000) {
  if (fromRate === toRate) return input;
  const ratio = fromRate / toRate;
  const out = new Float32Array(Math.floor(input.length / ratio));
  for (let i = 0; i < out.length; i++) {
    // Average the source samples that fold into this one (cheap low-pass).
    const start = Math.floor(i * ratio), end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j++) sum += input[j];
    out[i] = sum / Math.max(1, end - start);
  }
  return out;
}

export function encodeWav(samples, sampleRate = 16000) {
  const buf = new ArrayBuffer(44 + samples.length * 2);
  const v = new DataView(buf);
  const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  str(0, "RIFF"); v.setUint32(4, 36 + samples.length * 2, true); str(8, "WAVE");
  str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, sampleRate, true); v.setUint32(28, sampleRate * 2, true);
  v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, "data"); v.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Blob([buf], { type: "audio/wav" });
}

// ── microphone (pick the headset, not whatever Windows calls default) ──

const MIC_KEY = "voice.mic";

export function getMicId() {
  try { return localStorage.getItem(MIC_KEY) || ""; } catch { return ""; }
}

export function setMicId(id) {
  try { if (id) localStorage.setItem(MIC_KEY, id); else localStorage.removeItem(MIC_KEY); } catch { /* private mode */ }
}

/** getUserMedia's audio constraints: the chosen mic if it's still there (else the default). */
export function micConstraints() {
  const id = getMicId();
  return { channelCount: 1, echoCancellation: true, noiseSuppression: true, ...(id ? { deviceId: { ideal: id } } : {}) };
}

/** The microphones [{id, label}]. Labels need mic permission once; without it they're numbered. */
export async function listMics() {
  const md = typeof navigator !== "undefined" ? navigator.mediaDevices : null;
  if (!md?.enumerateDevices) return [];
  let devs = await md.enumerateDevices();
  if (devs.some((d) => d.kind === "audioinput" && !d.label) && md.getUserMedia) {
    try { (await md.getUserMedia({ audio: true })).getTracks().forEach((t) => t.stop()); devs = await md.enumerateDevices(); }
    catch { /* no permission: numbered names */ }
  }
  return devs.filter((d) => d.kind === "audioinput" && d.deviceId !== "default" && d.deviceId !== "communications")
    .map((d, i) => ({ id: d.deviceId, label: d.label || `Microphone ${i + 1}` }));
}

// ── dictation ─────────────────────────────────────────────────────────────

// Start recording the microphone. Returns { stop(): Promise<Blob WAV>, cancel() }.
export async function startRecording({ onLevel } = {}) {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: micConstraints(),
  });
  const Ctx = window.AudioContext || window.webkitAudioContext;
  const ctx = new Ctx();
  const source = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(4096, 1, 1);
  const chunks = [];
  proc.onaudioprocess = (e) => {
    const c = new Float32Array(e.inputBuffer.getChannelData(0));
    chunks.push(c);
    if (onLevel) {           // Phase 22.3: the orb stops when you stop talking
      let s = 0;
      for (let i = 0; i < c.length; i++) s += c[i] * c[i];
      onLevel(Math.sqrt(s / Math.max(1, c.length)));
    }
  };
  source.connect(proc);
  proc.connect(ctx.destination);
  const cleanup = () => {
    try { proc.disconnect(); source.disconnect(); } catch { /* already gone */ }
    stream.getTracks().forEach((t) => t.stop());
    ctx.close().catch(() => {});
  };
  const wavSoFar = () => {
    const total = chunks.reduce((n, c) => n + c.length, 0);
    const all = new Float32Array(total);
    let at = 0;
    for (const c of chunks) { all.set(c, at); at += c.length; }
    return encodeWav(downsample(all, ctx.sampleRate, 16000), 16000);
  };
  return {
    async stop() {
      cleanup();
      return wavSoFar();
    },
    // What was said so far, without stopping (the composer's live preview).
    snapshot: wavSoFar,
    cancel: cleanup,
  };
}

// Phase 22.4: stream the microphone as 16 kHz mono Float32 chunks (realtime voice).
// Returns { stop() }.
export async function startMicStream(onChunk) {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: micConstraints(),
  });
  const Ctx = window.AudioContext || window.webkitAudioContext;
  const ctx = new Ctx();
  const source = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(2048, 1, 1);
  proc.onaudioprocess = (e) => onChunk(downsample(new Float32Array(e.inputBuffer.getChannelData(0)), ctx.sampleRate, 16000));
  source.connect(proc);
  proc.connect(ctx.destination);
  return {
    stop() {
      try { proc.disconnect(); source.disconnect(); } catch { /* already gone */ }
      stream.getTracks().forEach((t) => t.stop());
      ctx.close().catch(() => {});
    },
  };
}

// Send a WAV to the server's dictation engine. Resolves { text, engine }.
export async function transcribe(wavBlob) {
  const r = await fetch("/api/voice/stt", {
    method: "POST", body: wavBlob, headers: authHeaders({ "Content-Type": "audio/wav" }),
  });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body?.detail || "Dictation failed.");
  return body;
}

// The browser's own recognizer (fallback). Like the phone's recogniser, the
// words stream in while you speak — onText(text, final) — and it ends by
// itself when you stop talking. Returns { stop(), cancel() }.
export function startBrowserDictation({ onText, onEnd, onError, lang = navigator.language || "en-US" }) {
  const SR = browserSttCtor();
  const rec = new SR();
  rec.lang = lang;
  rec.interimResults = true;
  rec.continuous = false;
  let cancelled = false;
  rec.onresult = (e) => {
    if (cancelled) return;
    let said = "";
    let final = true;
    for (let i = 0; i < e.results.length; i++) {
      said += e.results[i][0].transcript;
      if (!e.results[i].isFinal) final = false;
    }
    onText(said.trim(), final);
  };
  rec.onend = () => onEnd?.();
  rec.onerror = (e) => { if (!cancelled) onError?.(e?.error || "error"); };
  rec.start();
  return { stop: () => rec.stop(), cancel: () => { cancelled = true; try { rec.abort(); } catch { rec.stop(); } } };
}

// ── dictation, the phone's way ────────────────────────────────────────────
// The phone's recogniser ends 1.8 s after you stop talking
// (EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS); the composer's recorder
// does the same with the voice orb's silence gate (voiceOrb.js).
export const DICTATION_GATE = { hangMs: 1800, noSpeechMs: 7000, maxMs: 120000 };
// How often the live preview re-reads the recording while you speak.
export const PREVIEW_EVERY_MS = 2000;
export const DIDNT_CATCH = "Didn't catch that. Click the mic and try again.";

/** The composer text while dictating: what was typed before, then what was heard. */
export function joinDictation(base, said) {
  const b = (base || "").trim();
  const s = (said || "").trim();
  return b && s ? `${b} ${s}` : b || s;
}

/** True when server dictation runs on this computer (free, local), so the
 * composer can preview the words while you speak, like the phone does. Cloud
 * and Whisper dictation are paid or rate-limited: those transcribe once, at the end. */
export function canPreviewDictation(st) {
  const pref = st?.prefs?.stt_engine || "auto";
  return !!st?.stt?.system && (pref === "auto" || pref === "system");
}

// ── read-aloud ────────────────────────────────────────────────────────────

// Strip markdown so the voice reads words, not symbols.
export function toPlainText(md) {
  return (md || "")
    .replace(/```[\s\S]*?```/g, ". code block. ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^\s{0,3}#{1,6}\s+/gm, "")
    .replace(/[*_>#]/g, "")
    .replace(/^\s*[-•]\s+/gm, "")
    .replace(/\n{2,}/g, ". ")
    .replace(/\s+/g, " ")
    .trim();
}

let current = null; // the one utterance playing app-wide
let reader = null;  // the reply being read as it streams (createStreamReader)

export function stopSpeaking() {
  if (reader) { const r = reader; reader = null; r.stop(); }
  if (current) { current.stop(); current = null; }
  if (browserTtsSupported()) window.speechSynthesis.cancel();
}

// Speak markdown text. Resolves when playback ends (or is stopped).
export async function speak(text, { onEnd } = {}) {
  stopSpeaking();
  const plain = toPlainText(text);
  if (!plain) { onEnd?.(); return; }
  const engine = await speechEngine();
  if (engine === "server") {
    try {
      const r = await fetch("/api/voice/tts", {
        method: "POST", headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ text: plain }),
      });
      if (r.ok) {
        const url = URL.createObjectURL(await r.blob());
        const audio = new Audio(url);
        const done = () => { URL.revokeObjectURL(url); if (current?.audio === audio) current = null; onEnd?.(); };
        audio.onended = done;
        audio.onerror = done;
        current = { audio, stop: () => { audio.pause(); done(); } };
        await audio.play();
        return;
      }
    } catch { /* fall through to the browser voice */ }
  }
  if (!browserTtsSupported()) { onEnd?.(); return; }
  const u = new SpeechSynthesisUtterance(plain);
  u.rate = 1.02;
  u.onend = () => onEnd?.();
  u.onerror = () => onEnd?.();
  current = { stop: () => { window.speechSynthesis.cancel(); onEnd?.(); } };
  window.speechSynthesis.speak(u);
}

// ── reading a reply while it is written (the phone's ReadAloud.stream) ──────
//
// The phone starts reading with the first finished sentence and keeps going as
// the reply streams; the composer's "Read replies aloud" switch does the same
// here. A reply is cut into parts (sentences, lines, whole code blocks), each
// spoken in turn; with the server's voice the next part is fetched while the
// current one plays, so there is no gap.

const FENCE = "```";
const SENTENCE_END = ".!?…।";
const hasWords = (s) => /[\p{L}]/u.test(s);

/**
 * The finished parts of `text` from index `from`: a part ends at a sentence end
 * (. ! ? … then a space), a line break, or the end of a code block. The unfinished
 * tail waits for more text unless `done`. Returns { parts: plain strings, next }.
 */
export function speechParts(text = "", from = 0, done = false) {
  const parts = [];
  const n = text.length;
  let start = from;
  let i = from;
  const push = (a, b) => { const p = toPlainText(text.slice(a, b)); if (p && hasWords(p)) parts.push(p); };
  while (i < n) {
    if (text.startsWith(FENCE, i)) {
      push(start, i);
      const end = text.indexOf(FENCE, i + FENCE.length);
      if (end < 0) {                      // a code block still being written: wait for its end
        if (done) { parts.push("Code block."); return { parts, next: n }; }
        return { parts, next: i };
      }
      parts.push("Code block.");
      i = end + FENCE.length;
      start = i;
      continue;
    }
    const c = text[i];
    if (c === "\n") {
      push(start, i);
      start = i + 1;
    } else if (SENTENCE_END.includes(c) && i + 1 < n && /\s/.test(text[i + 1]) && hasWords(text.slice(start, i))) {
      push(start, i + 1);
      start = i + 1;
    }
    i++;
  }
  if (done) { push(start, n); return { parts, next: n }; }
  return { parts, next: start };
}

/**
 * Reads a streaming reply part by part. `prepare(text)` returns (a promise of) a
 * handle { play(): Promise (resolves when it ends), pause(), resume(), stop() }
 * or null to skip the part. `onChange` gets { speaking, paused, index, total }.
 */
export function createStreamReader({ prepare, onChange, onEnd } = {}) {
  let text = "";
  let next = 0;
  const parts = [];
  let index = 0;
  let done = false;
  let paused = false;
  let ended = false;
  let playing = false;
  let current = null;
  let wake = null;
  const ready = new Map();

  const state = () => ({ speaking: !ended, paused, index: Math.min(index, parts.length), total: parts.length });
  const emit = () => { try { onChange?.(state()); } catch { /* the bar is advisory */ } };
  const take = (i) => {
    if (!ready.has(i)) ready.set(i, Promise.resolve().then(() => prepare(parts[i])).catch(() => null));
    return ready.get(i);
  };
  const end = () => {
    if (ended) return;
    ended = true;
    current = null;
    emit();
    try { onEnd?.(); } catch { /* ignore */ }
  };

  async function pump() {
    if (playing || paused || ended) return;
    if (index >= parts.length) { if (done) end(); return; }
    playing = true;
    const i = index;
    const h = await take(i);
    if (i + 1 < parts.length) take(i + 1);           // fetch the next part while this one plays
    ready.delete(i);
    while (paused && !ended) await new Promise((r) => { wake = r; });
    if (ended) { h?.stop?.(); playing = false; return; }
    current = h;
    if (h) { try { await h.play(); } catch { /* skip a part that can't play */ } }
    current = null;
    playing = false;
    if (ended) return;
    index = i + 1;
    emit();
    pump();
  }

  return {
    /** The reply so far; `finished` once it is complete. */
    feed(t, finished = false) {
      if (ended) return;
      t = t || "";
      if (!t.startsWith(text.slice(0, next))) {
        // The reply was rewritten (a progress line folded into the activity
        // timeline): carry on from where the old and new text part ways.
        let k = 0;
        const lim = Math.min(next, t.length);
        while (k < lim && t[k] === text[k]) k++;
        next = k;
      }
      text = t;
      const r = speechParts(text, next, finished);
      next = r.next;
      parts.push(...r.parts);
      if (finished) done = true;
      emit();
      pump();
    },
    pause() {
      if (ended || paused) return;
      paused = true;
      current?.pause?.();
      emit();
    },
    resume() {
      if (ended || !paused) return;
      paused = false;
      if (current) current.resume?.();
      if (wake) { const w = wake; wake = null; w(); }
      emit();
      pump();
    },
    stop() {
      if (ended) return;
      const h = current;
      for (const p of ready.values()) p.then((x) => x?.stop?.()).catch(() => {});
      ready.clear();
      end();
      h?.stop?.();
      if (wake) { const w = wake; wake = null; w(); }
    },
    get state() { return state(); },
  };
}

async function serverPart(text) {
  const r = await fetch("/api/voice/tts", {
    method: "POST", headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ text }),
  });
  if (!r.ok) throw new Error("tts failed");
  const url = URL.createObjectURL(await r.blob());
  const audio = new Audio(url);
  let finish;
  const over = new Promise((res) => { finish = res; });
  const done = () => { URL.revokeObjectURL(url); finish(); };
  audio.onended = done;
  audio.onerror = done;
  return {
    play: () => { audio.play().catch(done); return over; },
    pause: () => audio.pause(),
    resume: () => { audio.play().catch(done); },
    stop: () => { audio.pause(); done(); },
  };
}

function browserPart(text) {
  const synth = window.speechSynthesis;
  return {
    play: () => new Promise((res) => {
      const u = new SpeechSynthesisUtterance(text);
      u.rate = 1.02;
      u.onend = () => res();
      u.onerror = () => res();
      synth.speak(u);
    }),
    pause: () => synth.pause(),
    resume: () => synth.resume(),
    stop: () => synth.cancel(),
  };
}

/** Start reading a reply as it streams (stops anything else being read). Feed it with reader.feed(). */
export function readReplyAloud({ onChange } = {}) {
  stopSpeaking();
  const r = createStreamReader({
    prepare: async (part) => {
      const engine = await speechEngine();
      if (engine === "server") {
        try { return await serverPart(part); } catch { /* fall back to the browser voice */ }
      }
      return browserTtsSupported() ? browserPart(part) : null;
    },
    onChange,
    onEnd: () => { if (reader === r) reader = null; },
  });
  reader = r;
  return r;
}
