// Doom's panel (Phase 26.2): the small always-on-top bar at the top of the screen,
// rendered at /doom inside its own frameless window (desktop/src/main.js). The window
// can't take focus (so what the agent types goes to the app underneath) except while
// you type here; the shell then hands focus back. It never shows in screen captures.
//
// One ask runs as a Doom run (26.7): an agent turn in a Doom session, in the mode picked here
// (Guide / Background / Drive). The panel shows one line per step, asks for approvals in
// place, and ends with a Done card.
//
// 26.8: the shortcut opens the microphone (unless muted): the words show as you speak, the
// ask goes when you stop talking (or press the shortcut again / let go of a hold), and once
// the words are stable for 2 s the ask starts early — it may look and plan, but acts only when
// the final words match (doom_confirm); otherwise it is stopped and the final words run.

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchConfig, fetchDoomDestination, fetchDoomSettings, fetchProviders, saveDoomConsent, saveDoomSettings, wsURL } from "../api.js";
import {
  MODES, approvalDetail, coinState, costLine, countdownLeft, destinationLabel, elapsed, initialRun, isCarryOn, phaseLabel, providerLabel, reduceRun, runMessage, screenLine, shellPhase, startRun, undoHint,
} from "../doom.js";
import { earlyAsk, earlyOutcome, listen, spokenPhrase } from "../doomVoice.js";
import { speak, stopSpeaking } from "../voice.js";
import VoiceCoin from "./VoiceCoin.jsx";

const COLLAPSE_AFTER_MS = 8000;      // the Done card folds back to the bar
const NOTHING_CLOSE_MS = 3000;       // "Didn't catch that" (hold to talk)
const LIVE_PHASES = ["thinking", "acting", "needs-you", "paused"];

function StepIcon({ state }) {
  const map = { running: ["…", "text-brand"], ok: ["✓", "text-success"], fail: ["✕", "text-danger"], stopped: ["■", "text-fg-subtle"] };
  const [glyph, cls] = map[state] || map.running;
  return <span aria-hidden="true" className={`w-4 shrink-0 text-center ${cls}`}>{glyph}</span>;
}

// 26.12: the first-run card shows until "Got it" (kept in this window's storage).
const INTRO_KEY = "doom.intro.seen";
export function introSeen() {
  try { return window.localStorage.getItem(INTRO_KEY) === "1"; } catch { return true; }
}
export function markIntroSeen() {
  try { window.localStorage.setItem(INTRO_KEY, "1"); } catch { /* private window */ }
}

export default function DoomPanel() {
  const desk = typeof window !== "undefined" ? window.nammaDesktop : null;
  const panel = desk?.doomPanel;
  const [name, setName] = useState("the assistant");
  const [draft, setDraft] = useState("");
  const [run, setRun] = useState(initialRun);
  const [collapsed, setCollapsed] = useState(false);
  const [connected, setConnected] = useState(false);
  const [provider, setProvider] = useState("");
  const [mode, setMode] = useState("background");
  const [allowDrive, setAllowDrive] = useState(false);
  const [askDrive, setAskDrive] = useState(false);
  const [intro, setIntro] = useState(() => !introSeen());   // 26.12: the first-run card
  const modeRef = useRef(mode);
  modeRef.current = mode;
  const [listenOn, setListenOn] = useState(true);       // 26.8: off = muted (the shortcut opens typing)
  const [speakOn, setSpeakOn] = useState(false);        // 26.8: short spoken phrases (off by default)
  const [listening, setListening] = useState(false);
  const [heard, setHeard] = useState("");
  const [level, setLevel] = useState(0);
  const listenRef = useRef({ on: true, handle: null, partials: [], startedAt: 0, early: null, confirmRef: null, orphans: new Set() });
  listenRef.current.on = listenOn;
  const [, tick] = useState(0);
  const ws = useRef(null);
  const root = useRef(null);
  const input = useRef(null);
  const runRef = useRef(run);
  runRef.current = run;
  const draftRef = useRef(draft);
  draftRef.current = draft;

  useEffect(() => {
    document.documentElement.classList.add("quick-ask", "doom-panel");
    fetchConfig().then((c) => c?.assistant_name && setName(c.assistant_name)).catch(() => {});
    fetchProviders().then((p) => setProvider((cur) => cur || providerLabel(p))).catch(() => {});
    // 26.10: the label says where pictures really go ("this PC" for a local model).
    fetchDoomDestination().then((d) => { const l = destinationLabel(d); if (l) setProvider(l); }).catch(() => {});
    fetchDoomSettings().then((d) => {
      if (!d) return;
      setAllowDrive(!!d.allow_drive);
      if (typeof d.listen === "boolean") setListenOn(d.listen);
      if (typeof d.speak === "boolean") setSpeakOn(d.speak);
      if (MODES.some((m) => m.id === d.mode) && (d.mode !== "drive" || d.allow_drive)) setMode(d.mode);
    }).catch(() => {});
    let stop = false;
    const open = () => {
      const s = new WebSocket(wsURL());
      ws.current = s;
      s.onopen = () => setConnected(true);
      s.onclose = () => { setConnected(false); if (!stop) setTimeout(open, 1500); };
      s.onmessage = (e) => {
        let msg; try { msg = JSON.parse(e.data); } catch { return; }
        if (msg.type === "hello") { s.send(JSON.stringify({ type: "resume", from_seq: msg.seq, boot: msg.boot })); return; }
        if (msg.type === "session_started" && msg.client_ref) {     // 26.8: settle an early ask
          const v = listenRef.current;
          if (v.orphans.has(msg.client_ref)) {
            v.orphans.delete(msg.client_ref);
            s.send(JSON.stringify({ type: "stop", session_id: msg.session_id }));
          } else if (v.confirmRef === msg.client_ref) {
            v.confirmRef = null;
            s.send(JSON.stringify({ type: "doom_confirm", session_id: msg.session_id }));
          }
        }
        setRun((r) => reduceRun(r, msg));
      };
    };
    open();
    return () => { stop = true; ws.current?.close(); };
  }, []);

  // Tell the shell what a shortcut press means now.
  useEffect(() => { panel?.state(listening ? "listening" : shellPhase(run.phase)); }, [panel, run.phase, listening]);

  // 26.8: spoken replies — a short phrase when the run changes, when turned on.
  const prevRun = useRef(run);
  useEffect(() => {
    const phrase = speakOn ? spokenPhrase(prevRun.current, run) : "";
    prevRun.current = run;
    if (phrase) speak(phrase).catch?.(() => {});
  }, [run, speakOn]);

  // A ticking clock while a run is going.
  const live = ["thinking", "acting", "needs-you", "paused"].includes(run.phase);
  const counting = !!run.countdown;
  useEffect(() => {
    if (!live && !counting) return undefined;
    const t = setInterval(() => tick((n) => n + 1), counting ? 250 : 1000);
    return () => clearInterval(t);
  }, [live, counting]);

  // The Done card folds back to the bar after 8 s; "Didn't catch that" closes the panel.
  useEffect(() => {
    if (run.phase === "done" || run.phase === "error") {
      setCollapsed(false);
      const t = setTimeout(() => setCollapsed(true), COLLAPSE_AFTER_MS);
      return () => clearTimeout(t);
    }
    if (run.notice === "nothing") {
      // …unless you've started typing instead.
      const t = setTimeout(() => { if (!draftRef.current.trim()) { setRun(initialRun); panel?.hide(); } }, NOTHING_CLOSE_MS);
      return () => clearTimeout(t);
    }
    return undefined;
  }, [run.phase, run.notice, panel]);

  // The window follows the card's height.
  useEffect(() => {
    if (!panel?.resize || !root.current || typeof ResizeObserver === "undefined") return undefined;
    const ro = new ResizeObserver(() => panel.resize(Math.ceil(root.current.getBoundingClientRect().height) + 12));
    ro.observe(root.current);
    return () => ro.disconnect();
  }, [panel]);

  const beginTyping = useCallback(() => {
    panel?.typing(true);
    setTimeout(() => input.current?.focus(), 0);
  }, [panel]);

  const resumeRun = useCallback(() => {
    if (ws.current?.readyState === 1) ws.current.send(JSON.stringify({ type: "doom_resume" }));
  }, []);

  const send = useCallback((text) => {
    const ask = (text ?? draftRef.current).trim();
    if (!ask || !ws.current || ws.current.readyState !== 1) return false;
    if (runRef.current.phase === "paused" && isCarryOn(ask)) {   // 26.6: "carry on" resumes
      resumeRun();
      setDraft("");
      panel?.typing(false);
      return true;
    }
    const next = startRun(ask, Date.now(), modeRef.current);
    setRun(next);
    setCollapsed(false);
    ws.current.send(JSON.stringify(runMessage(next)));
    setDraft("");
    panel?.typing(false);          // focus goes back to the app the agent works in
    return true;
  }, [panel, resumeRun]);

  // ── 26.8: voice ──────────────────────────────────────────────────────────
  const sendMsg = (m) => { if (ws.current?.readyState === 1) ws.current.send(JSON.stringify(m)); };

  const dropEarly = useCallback(() => {
    const v = listenRef.current;
    const e = v.early;
    v.early = null;
    if (!e) return;
    const r = runRef.current;
    if (r.ref === e.ref && r.sessionId) sendMsg({ type: "stop", session_id: r.sessionId });
    else v.orphans.add(e.ref);                  // stopped as soon as its session is known
    if (v.confirmRef === e.ref) v.confirmRef = null;
  }, []);

  const heardAll = useCallback((text) => {
    const v = listenRef.current;
    v.handle = null;
    setListening(false);
    setLevel(0);
    setHeard("");
    const e = v.early;
    if (!text) {
      dropEarly();
      setRun({ ...initialRun, phase: "typing", notice: "nothing" });
      return;
    }
    if (e && earlyOutcome(e.text, text) === "confirm") {
      v.early = null;
      const r = runRef.current;
      if (r.ref === e.ref && r.sessionId) sendMsg({ type: "doom_confirm", session_id: r.sessionId });
      else v.confirmRef = e.ref;
      return;
    }
    dropEarly();
    send(text);
  }, [dropEarly, send]);

  const startEarly = useCallback((text) => {
    const next = { ...startRun(text, Date.now(), modeRef.current), provisional: true };
    listenRef.current.early = { text, ref: next.ref };
    setRun(next);
    sendMsg({ ...runMessage(next), doom_provisional: true });
  }, []);

  const startListening = useCallback(async () => {
    const v = listenRef.current;
    if (v.handle) return;
    if (!v.on) { setRun((r) => (LIVE_PHASES.includes(r.phase) ? r : { ...initialRun, phase: "typing" })); beginTyping(); return; }
    stopSpeaking();
    setCollapsed(false);
    setHeard("");
    setListening(true);
    v.partials = [];
    v.startedAt = performance.now();
    v.early = null;
    if (!LIVE_PHASES.includes(runRef.current.phase)) setRun(initialRun);
    const handle = await listen({
      onLevel: setLevel,
      onPartial: (text) => {
        setHeard(text);
        v.partials.push({ text, at: performance.now() - v.startedAt });
        const early = !v.early && !LIVE_PHASES.includes(runRef.current.phase)
          ? earlyAsk(v.partials, performance.now() - v.startedAt) : "";
        if (early) startEarly(early);
      },
      onDone: heardAll,
      onError: () => { v.handle = null; setListening(false); dropEarly(); setRun({ ...initialRun, phase: "typing", notice: "nomic" }); beginTyping(); },
    });
    if (!handle) {                      // no microphone or no dictation engine: type instead
      setListening(false);
      setRun({ ...initialRun, phase: "typing", notice: "nomic" });
      beginTyping();
      return;
    }
    v.handle = handle;
  }, [beginTyping, dropEarly, heardAll, startEarly]);

  const stopListening = useCallback((use = true) => {
    const h = listenRef.current.handle;
    if (!h) return false;
    if (use) h.finish();
    else { listenRef.current.handle = null; h.cancel(); dropEarly(); setListening(false); setHeard(""); setLevel(0); setRun(initialRun); }
    return true;
  }, [dropEarly]);

  function toggleMic() {
    const on = !listenOn;
    setListenOn(on);
    if (!on) stopListening(false);
    saveDoomSettings({ listen: on }).catch(() => {});
  }

  const stopRun = useCallback(() => {
    const r = runRef.current;
    if (ws.current?.readyState === 1 && (r.sessionId || r.ref)) {
      ws.current.send(JSON.stringify({ type: "stop", session_id: r.sessionId }));
    }
  }, []);

  // The shell: open (typing), the shortcut again (send / stop), a hold with nothing heard.
  useEffect(() => {
    if (!desk?.onEvent) return undefined;
    return desk.onEvent((ev) => {
      if (ev?.type === "doom-listen") {                 // 26.8: the shortcut opens the mic
        if (LIVE_PHASES.includes(runRef.current.phase)) { setCollapsed(false); return; }
        startListening();
      } else if (ev?.type === "doom-release") {         // a hold let go: a tap types, else send
        if (ev.tap) { stopListening(false); setRun({ ...initialRun, phase: "typing" }); beginTyping(); } else stopListening(true);
      } else if (ev?.type === "doom-ask" && typeof ev.text === "string") {   // the wake word's hand-off
        setCollapsed(false);
        send(ev.text);
      } else if (ev?.type === "doom-open") {
        setCollapsed(false);
        if (!["thinking", "acting", "needs-you", "paused"].includes(runRef.current.phase)) {
          setRun((r) => (r.phase === "done" || r.phase === "error" ? r : { ...initialRun, phase: "typing" }));
        }
        beginTyping();
      } else if (ev?.type === "doom-send") {
        if (!stopListening(true) && !send()) beginTyping();
      } else if (ev?.type === "doom-stop") {
        stopRun();
      } else if (ev?.type === "doom-nothing") {
        setRun({ ...initialRun, phase: "typing", notice: "nothing" });
      }
    });
  }, [desk, beginTyping, send, stopRun, startListening, stopListening]);

  // 26.7: the mode picker. Drive needs "Allow Drive mode" once (asked here, saved in Settings).
  function pickMode(id) {
    if (id === "drive" && !allowDrive) { setAskDrive(true); return; }
    setAskDrive(false);
    setMode(id);
    saveDoomSettings({ mode: id }).catch(() => {});
  }

  function allowDriveNow() {
    setAllowDrive(true);
    setAskDrive(false);
    setMode("drive");
    saveDoomSettings({ allow_drive: true, mode: "drive" }).catch(() => {});
  }

  function onKeyDown(e) {
    if (e.key === "Escape") {
      e.preventDefault();
      // Esc never stops a run (that's Esc twice anywhere, 26.6). Text → clear; empty → minimise.
      if (draft) setDraft(""); else { stopListening(false); panel?.typing(false); panel?.hide(); }
    }
  }

  // 26.10: "Allow" on the once-per-provider card, then the same ask again.
  async function allowScreen() {
    const c = run.consent;
    if (!c) return;
    try { await saveDoomConsent(c.provider, true); } catch { return; }
    const ask = run.ask;
    setRun((r) => ({ ...r, consent: null }));
    if (ask) send(ask);
  }

  // 26.9: the countdown pill's Cancel / Now.
  function answerCountdown(how) {
    const cd = run.countdown;
    if (!cd || ws.current?.readyState !== 1) return;
    ws.current.send(JSON.stringify({ type: "doom_countdown_answer", id: cd.id, answer: how }));
    setRun((r) => ({ ...r, countdown: null }));
  }

  function answer(approved, scope = "once") {
    const a = run.approval;
    if (!a || ws.current?.readyState !== 1) return;
    ws.current.send(JSON.stringify({ type: "approval_response", id: a.id, approved, scope }));
    setRun((r) => ({ ...r, approval: null, phase: "thinking" }));
  }

  const ended = run.phase === "done" || run.phase === "error";
  const showLog = !collapsed && (run.steps.length > 0 || ended || run.approval || run.countdown || run.consent);
  const cost = costLine(run);
  const time = elapsed(run);
  const undo = ended ? undoHint(run) : "";
  // The panel window is only as tall as its content, so the log's limit comes from the
  // screen (the shell caps the window at 40 % of it), not from the window's own height.
  const logMax = Math.max(120, Math.round((window.screen?.availHeight || 800) * 0.4) - 80);
  const detail = run.approval ? approvalDetail(run.approval.args) : "";
  const screen = screenLine(run, provider);
  return (
    <div className="p-1.5">
      <div ref={root} role="dialog" aria-label="Doom"
           className="rounded-2xl border border-border bg-surface/95 text-fg shadow-2xl overflow-hidden backdrop-blur">
        <div className="flex items-center gap-3 px-3 py-2">
          <div className="app-drag cursor-move shrink-0" title="Drag to move">
            <VoiceCoin state={listening ? "listening" : coinState(run.phase)} size={36}
                       label={listening ? "Listening" : phaseLabel(run)} level={listening ? level : undefined} />
          </div>
          <div className="min-w-0 flex-1">
            {listening ? (
              <div className="min-w-0">
                <p className="truncate text-sm font-medium" role="status">Listening</p>
                <p className="truncate text-xs text-fg-subtle" aria-live="polite">{heard || `Say what ${name} should do…`}</p>
              </div>
            ) : run.phase === "typing" || run.phase === "idle" || ended ? (
              <form onSubmit={(e) => { e.preventDefault(); send(); }} className="flex items-center gap-2">
                <input ref={input} value={draft} onChange={(e) => setDraft(e.target.value)} onKeyDown={onKeyDown}
                       onMouseDown={() => panel?.typing(true)} aria-label="What should I do?"
                       placeholder={run.notice === "nothing" ? "Didn't catch that — type it instead"
                         : run.notice === "nomic" ? "The microphone isn't available — type it instead"
                         : ended ? "Ask again, or something new…" : `What should ${name} do on your screen?`}
                       className="w-full bg-transparent text-sm outline-none focus-visible:outline-none placeholder:text-fg-subtle" />
                <button type="submit" disabled={!draft.trim() || !connected}
                        className="rounded-lg bg-brand px-3 py-1 text-xs text-white disabled:opacity-40">Go</button>
              </form>
            ) : (
              <div className="min-w-0">
                <p className="truncate text-sm font-medium" role="status">{phaseLabel(run)}</p>
                <p className="truncate text-xs text-fg-subtle" title={run.ask}>
                  {run.phase === "paused" ? "Resume when you're done (or say carry on)" : run.ask}</p>
              </div>
            )}
          </div>
          {(time || cost) && <span className="shrink-0 text-2xs tabular-nums text-fg-subtle">{[time, cost].filter(Boolean).join(" · ")}</span>}
          {listening && (
            <button type="button" onClick={() => stopListening(true)}
                    className="shrink-0 rounded-lg bg-brand px-2.5 py-1 text-xs text-white">Send</button>
          )}
          <button type="button" onClick={toggleMic} aria-pressed={!listenOn}
                  aria-label={listenOn ? "Mute the microphone" : "Unmute the microphone"}
                  title={listenOn ? "The shortcut listens. Click to type instead." : "Muted: the shortcut opens typing. Click to listen."}
                  className={`shrink-0 rounded-lg px-1.5 py-1 text-xs ${listenOn ? "text-fg-soft hover:text-fg" : "text-danger"}`}>
            {listenOn ? "🎤" : "🔇"}</button>
          {run.phase === "paused" && (
            <button type="button" onClick={resumeRun}
                    className="shrink-0 rounded-lg bg-brand px-2.5 py-1 text-xs text-white">Resume</button>
          )}
          {live && (
            <button type="button" onClick={stopRun}
                    className="shrink-0 rounded-lg border border-danger/50 px-2.5 py-1 text-xs text-danger hover:bg-danger/10">Stop</button>
          )}
          {ended && collapsed && (
            <button type="button" onClick={() => setCollapsed(false)} className="shrink-0 text-2xs underline text-fg-subtle">Details</button>
          )}
        </div>
        {(run.phase === "typing" || run.phase === "idle" || ended) && (
          <div className="flex items-center gap-1 border-t border-border px-3 py-1 text-2xs" role="radiogroup" aria-label="Mode">
            {MODES.map((m) => (
              <button key={m.id} type="button" role="radio" aria-label={`${m.label}: ${m.hint}`}
                      aria-checked={mode === m.id} title={m.hint}
                      onMouseDown={(e) => e.preventDefault()} onClick={() => pickMode(m.id)}
                      className={`rounded-md px-2 py-0.5 ${mode === m.id ? "bg-brand/15 text-fg font-medium" : "text-fg-subtle hover:text-fg"}`}>
                {m.label}</button>
            ))}
            <span className="ml-auto truncate text-fg-subtle">{MODES.find((m) => m.id === mode)?.hint}</span>
          </div>
        )}
        {intro && (run.phase === "typing" || run.phase === "idle") && (
          <section aria-label="About Doom" className="border-t border-border px-3 py-2 text-xs space-y-1.5">
            <p>{name} does what you ask, on your screen. Three ways to work:</p>
            <ul className="list-disc pl-4 space-y-0.5 text-fg-muted">
              <li>Guide points at things and never acts.</li>
              <li>Background, the default, works through the apps' own buttons and boxes.</li>
              <li>Drive uses your real mouse and keyboard, once you allow it.</li>
            </ul>
            <p>To stop, press Esc twice. Touch your mouse or keys to pause. Anything risky asks first.</p>
            <p className="text-fg-muted">What leaves this PC: pictures of your screen, only while {name} works,
              go to {provider || "your model"}. They're kept in memory for a moment, never saved.</p>
            <button type="button" onClick={() => { markIntroSeen(); setIntro(false); }}
                    className="rounded-lg bg-brand px-2.5 py-1 text-xs text-white">Got it</button>
          </section>
        )}
        {askDrive && (
          <div role="alert" className="border-t border-border px-3 py-2 text-xs space-y-1.5">
            <p>Drive mode lets {name} use your real mouse and keyboard. Your own mouse or keys pause it;
              Esc twice stops it. Allow it?</p>
            <div className="flex gap-2">
              <button type="button" onClick={allowDriveNow} className="rounded bg-brand px-2 py-0.5 text-white">Allow Drive mode</button>
              <button type="button" onClick={() => setAskDrive(false)} className="rounded border border-border px-2 py-0.5">Not now</button>
            </div>
          </div>
        )}
        {showLog && (
          <div className="border-t border-border px-3 py-2 space-y-1.5 overflow-y-auto" style={{ maxHeight: logMax }}>
            {screen && <p className="text-2xs text-fg-subtle" title="A picture of your screen went to the model">{screen}</p>}
            {run.steps.length > 0 && (
              <ol aria-label="Steps" className="space-y-0.5 text-xs">
                {run.steps.map((t) => (
                  <li key={t.id} className="flex gap-1.5"><StepIcon state={t.state} /><span className="min-w-0 break-words">{t.line}</span></li>
                ))}
              </ol>
            )}
            {run.consent && (
              <div role="alert" aria-label="Screen pictures"
                   className="rounded-lg border border-brand/40 bg-brand/5 p-2 text-xs space-y-1.5">
                <p>{run.consent.text}</p>
                <div className="flex gap-2">
                  <button type="button" onClick={allowScreen} className="rounded bg-brand px-2 py-0.5 text-white">
                    Allow for {run.consent.label || "this provider"}</button>
                  <button type="button" onClick={() => setRun((r) => ({ ...r, consent: null }))}
                          className="rounded border border-border px-2 py-0.5">Not now</button>
                </div>
              </div>
            )}
            {run.countdown && (
              <div role="alert" aria-label="Countdown"
                   className="flex items-center gap-2 rounded-full border border-warning/50 bg-warning/10 px-3 py-1 text-xs">
                <span className="min-w-0 flex-1 truncate">{run.countdown.text.replace(/ in 3 s$/, "")} in {countdownLeft(run.countdown)} s</span>
                <button type="button" onClick={() => answerCountdown("cancel")} className="rounded border border-border px-2 py-0.5">Cancel</button>
                <button type="button" onClick={() => answerCountdown("now")} className="rounded bg-brand px-2 py-0.5 text-white">Now</button>
              </div>
            )}
            {run.approval && (
              <div role="alert" className="rounded-lg border border-warning/50 bg-warning/10 p-2 text-xs space-y-1.5">
                <p><span className="font-medium">Allow {String(run.approval.tool || "this").replace(/_/g, " ")}?</span>
                  {run.approval.reason && <span className="text-fg-soft"> {run.approval.reason}</span>}</p>
                {detail && <pre className="whitespace-pre-wrap break-all rounded bg-surface-raised px-1.5 py-1 font-mono text-2xs">{detail}</pre>}
                <div className="flex gap-2">
                  <button type="button" onClick={() => answer(true)} className="rounded bg-brand px-2 py-0.5 text-white">Allow once</button>
                  <button type="button" onClick={() => answer(false)} className="rounded border border-border px-2 py-0.5">Deny</button>
                </div>
              </div>
            )}
            {ended && run.text && !run.consent && <p className="text-sm whitespace-pre-wrap">{run.text}</p>}
            {run.phase === "error" && <p role="alert" className="text-sm text-danger">{run.error}</p>}
            {undo && <p className="text-xs text-fg-soft">To undo: {undo}</p>}
            {ended && (
              <div className="flex items-center gap-3 pt-0.5 text-xs">
                {run.sessionId && <button type="button" className="underline text-fg-soft hover:text-fg"
                                          onClick={() => panel?.openFull(run.sessionId)}>Open in full chat</button>}
                {run.ask && <button type="button" className="underline text-fg-soft hover:text-fg" onClick={() => send(run.ask)}>Again</button>}
                <span className="ml-auto text-fg-subtle">Esc to hide</span>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
