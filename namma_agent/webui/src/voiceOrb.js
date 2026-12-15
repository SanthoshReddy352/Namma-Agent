// Phase 22.3 / 22.4: the voice orb's logic, kept pure so it is tested without a mic.
//
// The orb opens on "Hey <name>" (desktop) and runs one of two paths:
//  - realtime (22.4): full-duplex speech with the provider's realtime API over
//    /ws/realtime; anything that needs tools is handed to the normal agent turn;
//  - fallback: record until you stop talking → dictation → the agent turn over /ws
//    → read the answer aloud.
// The coin shows listening / thinking / acting / speaking either way.

/** The coin's state from the orb's phase and the agent turn (quickAsk.js reduceAsk state). */
export function coinState(phase, ask) {
  if (phase === "error") return "error";
  if (phase === "listening") return "listening";
  if (phase === "speaking") return "speaking";
  if (phase === "transcribing") return "thinking";
  if (phase === "working") {
    if (ask?.approval) return "waiting";
    if (ask?.tools?.length && ask.status !== "streaming") return "acting";
    return "thinking";
  }
  return "idle";
}

export const COIN_LABEL = {
  listening: "Listening…", thinking: "Thinking…", acting: "Working on it…", speaking: "Speaking…",
  waiting: "Needs your approval", error: "Something went wrong", idle: "",
};

/**
 * End-of-question detector for the classic voice path. `push(level, now)` takes the mic's
 * RMS level and a timestamp in ms; it returns "continue", "stop" (send what was said) or
 * "cancel" (nothing was said).
 *
 * A click or the hiss of a fan isn't speech: the bar is the room's own level × `floorRatio`
 * (between `threshold` and `maxBar`), and speech counts only after `minSpeechMs` of sound above it.
 * Otherwise a noise right after the orb opens ends the recording, and dictation services
 * invent text for near-silence.
 */
export function silenceGate({ threshold = 0.02, hangMs = 1100, noSpeechMs = 7000, maxMs = 20000,
  minSpeechMs = 250, floorRatio = 3, maxBar = 0.05 } = {}) {
  let start = null, prev = null, loudMs = 0, lastLoud = null, floor = null;
  return {
    push(level, now) {
      if (start === null) start = now;
      const dt = prev === null ? 0 : Math.max(0, now - prev);
      prev = now;
      floor = floor === null ? level : Math.min(floor, level);   // the quietest moment = the room
      const bar = Math.max(threshold, Math.min(maxBar, floor * floorRatio));
      if (level >= bar) {
        loudMs += dt;
        lastLoud = now;
      }
      const spoke = loudMs >= minSpeechMs;
      if (now - start >= maxMs) return spoke ? "stop" : "cancel";
      if (!spoke) return now - start >= noSpeechMs ? "cancel" : "continue";
      return now - lastLoud >= hangMs ? "stop" : "continue";
    },
    get spoke() { return loudMs >= minSpeechMs; },
  };
}

export function rms(samples) {
  if (!samples?.length) return 0;
  let s = 0;
  for (let i = 0; i < samples.length; i++) s += samples[i] * samples[i];
  return Math.sqrt(s / samples.length);
}

/** Float32 [-1, 1] → Int16 PCM. */
export function floatToPcm16(f32) {
  const out = new Int16Array(f32.length);
  for (let i = 0; i < f32.length; i++) {
    const s = Math.max(-1, Math.min(1, f32[i]));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out;
}

/** Int16 PCM → Float32 [-1, 1]. */
export function pcm16ToFloat(i16) {
  const out = new Float32Array(i16.length);
  for (let i = 0; i < i16.length; i++) out[i] = i16[i] / 0x8000;
  return out;
}

/** The realtime socket next to the app's /ws (same token rules). */
export function realtimeURL(loc = location, token = "") {
  const proto = loc.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${loc.host}/ws/realtime${token ? `?token=${encodeURIComponent(token)}` : ""}`;
}

/** Captions: the last few lines of the conversation in the orb. */
export function addCaption(lines, who, text, max = 3) {
  const t = (text || "").trim();
  if (!t) return lines;
  const last = lines[lines.length - 1];
  // Realtime transcripts arrive in pieces: extend the speaker's current line.
  if (last && last.who === who && !last.done) {
    return [...lines.slice(0, -1), { ...last, text: `${last.text}${/^[\s.,!?]/.test(text) ? "" : " "}${t}`.trim() }];
  }
  return [...lines, { who, text: t, done: false }].slice(-max);
}

export function endCaption(lines) {
  if (!lines.length) return lines;
  return [...lines.slice(0, -1), { ...lines[lines.length - 1], done: true }];
}
