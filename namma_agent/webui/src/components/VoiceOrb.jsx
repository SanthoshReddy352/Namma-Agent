// Phase 22.3 / 22.4: the floating voice orb (the desktop's /orb window).
//
// "Hey <name>" opens it. It listens, shows what the assistant is doing on the
// persona coin (listening / thinking / acting / speaking), and speaks the answer.
// With a realtime provider (Gemini Live, OpenAI Realtime) the conversation is
// full duplex and you can talk over it; otherwise it records your question,
// sends it to the agent like any message, and reads the answer aloud. Esc or ×
// closes it; while it is hidden the microphone is off.
import { useCallback, useEffect, useRef, useState } from "react";
import { fetchConfig, getAuthToken, wsURL } from "../api.js";
import { initialAsk, reduceAsk } from "../quickAsk.js";
import { speak, startMicStream, startRecording, stopSpeaking, transcribe } from "../voice.js";
import { addCaption, COIN_LABEL, coinState, endCaption, floatToPcm16, realtimeURL, rms, silenceGate } from "../voiceOrb.js";
import { isScreenTask } from "../doomVoice.js";
import VoiceCoin from "./VoiceCoin.jsx";

function authHeaders() {
  const t = getAuthToken();
  return t ? { "X-Namma-Token": t } : {};
}

// Plays the realtime model's 24 kHz PCM16 back to back; stop() cuts it off (barge-in).
function createPlayer(rate = 24000) {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  const ctx = new Ctx({ sampleRate: rate });
  let next = 0;
  const live = new Set();
  return {
    play(i16) {
      const f = new Float32Array(i16.length);
      for (let i = 0; i < i16.length; i++) f[i] = i16[i] / 0x8000;
      const buf = ctx.createBuffer(1, f.length, rate);
      buf.copyToChannel(f, 0);
      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.connect(ctx.destination);
      const at = Math.max(ctx.currentTime + 0.02, next);
      src.start(at);
      next = at + buf.duration;
      live.add(src);
      src.onended = () => live.delete(src);
    },
    playing: () => ctx.currentTime < next,
    stop() { for (const s of live) { try { s.stop(); } catch { /* already ended */ } } live.clear(); next = 0; },
    close() { this.stop(); ctx.close().catch(() => {}); },
  };
}

export default function VoiceOrb() {
  const desk = typeof window !== "undefined" ? window.nammaDesktop : null;
  const orb = desk?.orb;
  const [name, setName] = useState("the assistant");
  const [phase, setPhase] = useState("idle");      // idle | listening | transcribing | working | speaking | error
  const [mode, setMode] = useState("");            // realtime | classic
  const [ask, setAsk] = useState(initialAsk);
  const [level, setLevel] = useState(0);
  const [captions, setCaptions] = useState([]);
  const [error, setError] = useState("");
  const ws = useRef(null);
  const rt = useRef(null);
  const mic = useRef(null);
  const player = useRef(null);
  const handoff = useRef(null);                    // {call_id, name} waiting for the agent's answer
  const phaseRef = useRef(phase);
  phaseRef.current = phase;
  const askRef = useRef(ask);
  askRef.current = ask;

  // The agent socket, as in Quick Ask: one chat per orb conversation.
  useEffect(() => {
    document.documentElement.classList.add("quick-ask");
    fetchConfig().then((c) => c?.assistant_name && setName(c.assistant_name)).catch(() => {});
    let stop = false;
    const open = () => {
      const s = new WebSocket(wsURL());
      ws.current = s;
      s.onclose = () => { if (!stop) setTimeout(open, 1500); };
      s.onmessage = (e) => {
        let msg; try { msg = JSON.parse(e.data); } catch { return; }
        if (msg.type === "hello") { s.send(JSON.stringify({ type: "resume", from_seq: msg.seq, boot: msg.boot })); return; }
        setAsk((a) => reduceAsk(a, msg));
      };
    };
    open();
    return () => { stop = true; ws.current?.close(); };
  }, []);

  const stopAll = useCallback(() => {
    try { mic.current?.cancel?.(); mic.current?.stop?.(); } catch { /* already stopped */ }
    mic.current = null;
    try { rt.current?.send(JSON.stringify({ type: "stop" })); rt.current?.close(); } catch { /* closed */ }
    rt.current = null;
    player.current?.close();
    player.current = null;
    handoff.current = null;
    stopSpeaking();
    setLevel(0);
  }, []);

  const close = useCallback(() => {
    stopAll();
    setPhase("idle");
    orb?.hide();
  }, [orb, stopAll]);

  const sendToAgent = useCallback((text) => {
    const s = ws.current;
    if (!s || s.readyState !== 1) { setError("Not connected to the assistant."); setPhase("error"); return; }
    const prev = askRef.current;
    const ref = prev.sessionId ? null : `v${Date.now().toString(36)}`;
    setAsk({ ...initialAsk, status: "thinking", ref: ref || prev.ref, sessionId: prev.sessionId });
    s.send(JSON.stringify({ type: "user_input", text, session_id: prev.sessionId, client_ref: ref, mode: "agent" }));
    setPhase("working");
  }, []);

  // ── fallback: record → dictation → agent → read aloud ─────────────────────
  const listenClassic = useCallback(async (followUp = false) => {
    setMode("classic");
    setPhase("listening");
    const gate = silenceGate(followUp ? { noSpeechMs: 5000 } : {});
    let done = false;
    const finish = async (how) => {
      if (done) return;
      done = true;
      const rec = mic.current;
      mic.current = null;
      setLevel(0);
      if (!rec) return;
      if (how === "cancel") { rec.cancel(); close(); return; }
      const wav = await rec.stop();
      setPhase("transcribing");
      try {
        const { text } = await transcribe(wav);
        if (!text?.trim()) { close(); return; }
        setCaptions((c) => endCaption(addCaption(c, "you", text)));
        // 26.8: a task on the screen goes to Doom's panel (when Doom is on) instead of a chat.
        if (isScreenTask(text) && orb?.toDoom && (await orb.toDoom(text.trim()))) { close(); return; }
        sendToAgent(text.trim());
      } catch (e) {
        setError(e.message || "Dictation failed.");
        setPhase("error");
      }
    };
    try {
      mic.current = await startRecording({
        onLevel: (lv) => { setLevel(lv); const r = gate.push(lv, performance.now()); if (r !== "continue") finish(r); },
      });
    } catch {
      setError("The microphone isn't available.");
      setPhase("error");
    }
  }, [close, sendToAgent, orb]);

  // ── realtime: full duplex with the provider's speech API ─────────────────
  const startRealtime = useCallback(() => new Promise((resolve) => {
    const sock = new WebSocket(realtimeURL(location, getAuthToken()));
    sock.binaryType = "arraybuffer";
    rt.current = sock;
    let settled = false;
    const settle = (ok) => { if (!settled) { settled = true; resolve(ok); } };
    sock.onclose = () => settle(false);
    sock.onerror = () => settle(false);
    sock.onmessage = async (e) => {
      if (typeof e.data !== "string") {
        if (!player.current) player.current = createPlayer(24000);
        player.current.play(new Int16Array(e.data));
        if (phaseRef.current !== "working") setPhase("speaking");
        return;
      }
      let ev; try { ev = JSON.parse(e.data); } catch { return; }
      if (ev.type === "unavailable") { settle(false); return; }
      if (ev.type === "ready") {
        settle(true);
        setMode("realtime");
        setPhase("listening");
        try {
          mic.current = await startMicStream((chunk) => {
            setLevel(rms(chunk));
            if (sock.readyState === 1) sock.send(floatToPcm16(chunk).buffer);
          });
        } catch { setError("The microphone isn't available."); setPhase("error"); }
      } else if (ev.type === "user_text") {
        setCaptions((c) => addCaption(c, "you", ev.text));
      } else if (ev.type === "assistant_text") {
        setCaptions((c) => addCaption(endCaption(c), "agent", ev.text));
      } else if (ev.type === "interrupted") {
        player.current?.stop();
        setPhase("listening");
      } else if (ev.type === "handoff") {
        // 26.8: the live model marked it a screen task: Doom's panel does it, in front of you.
        if (ev.doom && orb?.toDoom && (await orb.toDoom(ev.request || ""))) {
          sock.send(JSON.stringify({ type: "tool_result", call_id: ev.call_id, name: ev.name,
            text: "Doom is doing it on the screen now; the owner can watch it in Doom's panel." }));
          return;
        }
        handoff.current = { call_id: ev.call_id, name: ev.name };
        sendToAgent(ev.request || "");
      } else if (ev.type === "turn_done") {
        setCaptions((c) => endCaption(c));
        const back = () => (player.current?.playing() ? setTimeout(back, 200) : (phaseRef.current === "speaking" && setPhase("listening")));
        back();
      } else if (ev.type === "error") {
        setError(ev.message || "The realtime voice session ended.");
        setPhase("error");
      }
    };
  }), [sendToAgent, orb]);

  const start = useCallback(async () => {
    stopAll();
    setError(""); setCaptions([]); setAsk(initialAsk);
    const st = await fetch("/api/voice/realtime", { headers: authHeaders() }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    if (st?.available && await startRealtime()) return;
    rt.current = null;
    listenClassic();
  }, [listenClassic, startRealtime, stopAll]);

  // The agent finished: answer the realtime model's hand-off, or read the answer aloud.
  useEffect(() => {
    if (phase !== "working" || (ask.status !== "done" && ask.status !== "error")) return;
    const text = ask.status === "error" ? (ask.error || "That didn't work.") : (ask.text || "");
    if (mode === "realtime" && handoff.current && rt.current?.readyState === 1) {
      const h = handoff.current;
      handoff.current = null;
      rt.current.send(JSON.stringify({ type: "tool_result", call_id: h.call_id, name: h.name, text }));
      setPhase("listening");
      return;
    }
    setCaptions((c) => endCaption(addCaption(c, "agent", text)));
    setPhase("speaking");
    speak(text, { onEnd: () => { if (phaseRef.current === "speaking") listenClassic(true); } });
  }, [ask.status, ask.text, ask.error, phase, mode, listenClassic]);

  // Opened by the shell (wake word) / closed by it (screen locked); Esc closes.
  useEffect(() => {
    const off = desk?.onEvent?.((ev) => {
      if (ev?.type === "orb-open") start();
      else if (ev?.type === "orb-close") { stopAll(); setPhase("idle"); }
    });
    const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); close(); } };
    const onHide = () => { if (document.hidden) { stopAll(); setPhase("idle"); } };
    window.addEventListener("keydown", onKey);
    document.addEventListener("visibilitychange", onHide);
    if (!desk) start();                         // a plain browser tab at /orb: start at once
    return () => { off?.(); window.removeEventListener("keydown", onKey); document.removeEventListener("visibilitychange", onHide); };
  }, [desk, start, stopAll, close]);

  const coin = coinState(phase, ask);
  const status = error || COIN_LABEL[coin] || "";
  return (
    <div className="h-screen flex items-end justify-center p-3">
      <div role="dialog" aria-label={`${name} voice`}
           className="w-full rounded-3xl border border-border bg-surface/95 text-fg shadow-2xl px-5 py-4 flex items-center gap-4">
        <VoiceCoin state={coin} level={level} size={72} label={status} />
        <div className="flex-1 min-w-0">
          <div className="text-sm font-medium" aria-live="polite">{status}{mode === "realtime" && coin === "listening" ? " (talk any time)" : ""}</div>
          <div className="mt-1 space-y-0.5 text-sm text-fg-muted">
            {captions.map((l, i) => (
              <div key={i} className={`truncate ${l.who === "you" ? "italic" : "text-fg"}`}>{l.text}</div>
            ))}
            {coin === "acting" && ask.tools.length > 0 && <div className="truncate text-xs text-fg-subtle">{ask.tools[ask.tools.length - 1]}</div>}
          </div>
          {(ask.approval || coin === "error") && ask.sessionId && orb && (
            <button type="button" onClick={() => orb.openFull(ask.sessionId)} className="mt-2 text-xs text-brand underline">
              Open in full chat
            </button>
          )}
        </div>
        <button type="button" onClick={close} aria-label="Close" title="Close (Esc)"
                className="self-start rounded-full px-2 text-fg-subtle hover:text-fg">×</button>
      </div>
    </div>
  );
}
