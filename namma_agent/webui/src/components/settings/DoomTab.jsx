// Settings → Doom (Phase 26.12): the shortcut (desktop app), how runs go, voice, privacy and apps,
// and "Check my setup". The run settings are the server's (config.yaml `doom:`), so with a hosted
// agent they apply to the PC's hands too (26.11). The shortcut belongs to each PC's desktop app.
import { useEffect, useRef, useState } from "react";
import { Section, Field, Input, Toggle, _btn, _btnGhost } from "./shared.jsx";
import { DoomAppList, DoomShortcutSettings } from "./BehaviorTab.jsx";
import { fetchDoomCheckCost, fetchDoomSettings, runDoomCheck, saveDoomSettings } from "../../api.js";

const MODES = [
  { value: "guide", label: "Guide: points at things, never acts" },
  { value: "background", label: "Background: works through the apps' own controls" },
  { value: "drive", label: "Drive: uses the real mouse and keyboard" },
];
const SPEEDS = [
  { value: "deliberate", label: "Deliberate: the cursor glides so you can follow it" },
  { value: "balanced", label: "Balanced" },
  { value: "fast", label: "Fast: jumps straight to the target" },
];
const MARK = { ok: "✓", warn: "!", fail: "✗", skip: "–" };

/** The models Doom may use: ones known not to see pictures are left out (with why). */
export function doomModelOptions(models) {
  const opts = [{ value: "", label: "Same as the chat" }];
  for (const m of models || []) {
    if (m.vision === "no") continue;
    opts.push({ value: m.id, label: m.vision === "unknown" ? `${m.label} (checked on first use)` : m.label });
  }
  return opts;
}

/** A number saved when the field loses focus (within lo..hi). */
function NumberSetting({ label, value, lo, hi, step = 1, onSave }) {
  const [text, setText] = useState(String(value ?? ""));
  useEffect(() => setText(String(value ?? "")), [value]);
  return (
    <Field label={label}>
      <Input type="number" min={lo} max={hi} step={step} value={text} onChange={setText} aria-label={label}
             onBlur={() => {
               const n = Number(text);
               if (!Number.isFinite(n)) { setText(String(value ?? "")); return; }
               const v = Math.max(lo, Math.min(hi, n));
               setText(String(v));
               if (v !== value) onSave(v);
             }} />
    </Field>
  );
}

/** The mic's loudest level over ``ms`` (0–1), in the browser, where Doom's mic is. */
export async function micPeak(ms = 1500) {
  const md = typeof navigator !== "undefined" ? navigator.mediaDevices : null;
  if (!md?.getUserMedia || typeof window.AudioContext === "undefined") return null;
  const stream = await md.getUserMedia({ audio: true });
  const ctx = new window.AudioContext();
  try {
    const an = ctx.createAnalyser();
    an.fftSize = 1024;
    ctx.createMediaStreamSource(stream).connect(an);
    const buf = new Float32Array(an.fftSize);
    let peak = 0;
    const end = Date.now() + ms;
    while (Date.now() < end) {
      an.getFloatTimeDomainData(buf);
      for (const v of buf) peak = Math.max(peak, Math.abs(v));
      await new Promise((r) => setTimeout(r, 50));
    }
    return peak;
  } finally {
    stream.getTracks().forEach((t) => t.stop());
    ctx.close().catch(() => {});
  }
}

export function micResult(peak) {
  const title = "Microphone";
  if (peak === null) return { id: "mic", status: "skip", title, detail: "This window can't use the microphone." };
  if (peak < 0.01) return { id: "mic", status: "fail", title, detail: "No sound came in.", fix: "Check the mic isn't muted, or pick another in Windows' sound settings." };
  return { id: "mic", status: "ok", title, detail: `Heard you (level ${Math.round(peak * 100)} %).` };
}

function CheckResults({ results }) {
  if (!results?.length) return null;
  return (
    <ul className="space-y-1.5" aria-label="Setup check results">
      {results.map((r) => (
        <li key={r.id} className="text-sm">
          <span className={r.status === "ok" ? "text-emerald-600" : r.status === "fail" ? "text-red-600"
            : r.status === "warn" ? "text-amber-600" : "text-fg-subtle"}
                aria-label={r.status}>{MARK[r.status] || "?"}</span>{" "}
          <span className="font-medium text-fg">{r.title}</span>
          <span className="text-fg-subtle">: {r.detail}</span>
          {(r.status === "fail" || r.status === "warn") && r.fix && <div className="ml-5 text-xs text-fg-muted">{r.fix}</div>}
        </li>
      ))}
    </ul>
  );
}

/** "Check my setup": the PC's parts (on this PC), the mic (here), and the model on request. */
export function DoomSetupCheck() {
  const desk = typeof window !== "undefined" ? window.nammaDesktop?.doom : null;
  const [busy, setBusy] = useState("");
  const [results, setResults] = useState([]);
  const [error, setError] = useState("");
  const [cost, setCost] = useState(null);          // the model part's price, asked before it runs
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);

  async function runPc() {
    setBusy("pc"); setError(""); setResults([]);
    try {
      const out = desk?.check ? await desk.check(null) : await runDoomCheck(null);
      if (!alive.current) return;
      if (!out || out.error) { setError(out?.error || "The check didn't run."); return; }
      let rows = out.results || [];
      setResults(rows);
      setBusy("mic");
      let peak = null;
      try { peak = await micPeak(); } catch { peak = -1; }
      const mic = peak === -1
        ? { id: "mic", status: "fail", title: "Microphone", detail: "The microphone was refused.", fix: "Allow the microphone for this app (Windows' privacy settings, or the browser's site settings)." }
        : micResult(peak);
      rows = [...rows, mic];
      if (alive.current) setResults(rows);
    } catch (e) {
      if (alive.current) setError(e.message || String(e));
    } finally {
      if (alive.current) setBusy("");
    }
  }

  async function askModel() {
    setError("");
    try { setCost(await fetchDoomCheckCost()); } catch (e) { setError(e.message || String(e)); }
  }

  async function runModel() {
    setCost(null); setBusy("model");
    try {
      const out = await runDoomCheck(["model"]);
      if (!alive.current) return;
      setResults((rows) => [...rows.filter((r) => r.id !== "model"), ...(out?.results || [])]);
    } catch (e) {
      if (alive.current) setError(e.message || String(e));
    } finally {
      if (alive.current) setBusy("");
    }
  }

  const price = cost && (cost.local ? "free (it runs on this computer)"
    : cost.inr == null ? "its price isn't known" : `about ₹${cost.inr}`);
  return (
    <Section title="Check my setup" hint="Checks that Doom can see the screen, read apps, type and notice you taking over.">
      <div className="text-xs text-fg-subtle">
        Keep your hands off the mouse and keyboard for a few seconds: the check opens a small window,
        types “doom” into it only, then closes it. Then say something, to check the microphone.
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={_btn} disabled={!!busy} onClick={runPc}>
          {busy === "pc" ? "Checking…" : busy === "mic" ? "Listening… say something" : "Check my setup"}
        </button>
        <button type="button" className={_btnGhost} disabled={!!busy || !!cost} onClick={askModel}>
          {busy === "model" ? "Testing the model…" : "Test Doom's model"}
        </button>
      </div>
      {cost && (
        <div role="alert" aria-label="Model test cost" className="rounded-lg border border-border p-3 text-sm space-y-2">
          <div>
            This sends one test picture (not your screen) to <span className="font-medium">{cost.label}</span>
            {cost.model ? ` (${cost.model})` : ""}: {price}.
          </div>
          <div className="flex gap-2">
            <button type="button" className={_btn} onClick={runModel}>Send it</button>
            <button type="button" className={_btnGhost} onClick={() => setCost(null)}>Cancel</button>
          </div>
        </div>
      )}
      {error && <div role="status" className="text-sm text-red-600">{error}</div>}
      <CheckResults results={results} />
    </Section>
  );
}

export function DoomTab() {
  const desk = typeof window !== "undefined" ? window.nammaDesktop?.doom : null;
  const [st, setSt] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => { fetchDoomSettings().then((d) => d && setSt(d)).catch((e) => setError(e.message || String(e))); }, []);
  function save(change) {
    setSt((s) => ({ ...(s || {}), ...change }));
    setError("");
    saveDoomSettings(change).then((r) => {
      if (r && r.ok === false) setError(r.error || "Couldn't save that.");
    }).catch((e) => setError(e.message || String(e)));
  }
  return (
    <>
      {desk ? <DoomShortcutSettings /> : (
        <Section title="Doom" hint="Ask by voice and it works on your screen.">
          <div className="text-sm text-fg-muted">
            Doom works in the desktop app on Windows. The settings below apply to its runs, wherever they start.
          </div>
        </Section>
      )}
      {error && <div role="status" className="text-sm text-red-600">{error}</div>}
      {st && (
        <>
          <Section title="Runs" hint="How Doom works on your screen, and when it stops.">
            <Field label="Default mode">
              <select aria-label="Default mode" value={st.mode || "background"} onChange={(e) => save({ mode: e.target.value })}
                      className="w-full rounded-lg border border-border bg-bg px-2 py-1.5 outline-none focus:border-brand">
                {MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
              </select>
            </Field>
            <Toggle label="Allow Drive mode (Doom may use your real mouse and keyboard)" checked={!!st.allow_drive}
                    onChange={(v) => save({ allow_drive: v })} />
            <Field label="Action speed">
              <select aria-label="Action speed" value={st.action_speed || "balanced"} onChange={(e) => save({ action_speed: e.target.value })}
                      className="w-full rounded-lg border border-border bg-bg px-2 py-1.5 outline-none focus:border-brand">
                {SPEEDS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
              </select>
            </Field>
            <Field label="Model for Doom (it must see pictures)">
              <select aria-label="Model for Doom" value={st.model || ""} onChange={(e) => save({ model: e.target.value })}
                      className="w-full rounded-lg border border-border bg-bg px-2 py-1.5 outline-none focus:border-brand">
                {doomModelOptions(st.models).map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
              </select>
            </Field>
            {(st.models || []).some((m) => m.vision === "no") && (
              <div className="text-xs text-fg-subtle">
                Not offered: {(st.models || []).filter((m) => m.vision === "no").map((m) => `${m.label} (${m.why})`).join(", ")}.
              </div>
            )}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <NumberSetting label="Most actions in a run" value={st.max_steps} lo={1} hi={500} onSave={(v) => save({ max_steps: v })} />
              <NumberSetting label="Most minutes in a run" value={st.max_minutes} lo={1} hi={240} onSave={(v) => save({ max_minutes: v })} />
              <NumberSetting label="Most ₹ in a run (0 = no limit)" value={st.max_cost_inr} lo={0} hi={10000} step={0.5}
                             onSave={(v) => save({ max_cost_inr: v })} />
            </div>
            <div className="text-xs text-fg-subtle">
              Doom tells you at half of any limit, pauses at 80 % (Resume carries on) and stops at the limit.
              Risky steps (send, delete, buy) always ask first.
            </div>
            <div className="text-xs text-fg-subtle">
              Windows doesn't let Doom act in apps running as administrator, in its own sign-in and
              User Account Control prompts, or over a full-screen game: Doom says so and leaves those steps to you.
            </div>
          </Section>
          <Section title="Voice">
            <Toggle label="The shortcut listens (off: it opens for typing)" checked={st.listen !== false}
                    onChange={(v) => save({ listen: v })} />
            <Toggle label="Spoken replies (short phrases like “On it” and “Need you for this one”)"
                    checked={!!st.speak} onChange={(v) => save({ speak: v })} />
          </Section>
          <Section title="Privacy and apps">
            <Toggle label="Private mode: send only the window Doom works in (the rest is blacked out)"
                    checked={!!st.private} onChange={(v) => save({ private: v })} />
            <DoomAppList label="Apps Doom never touches" hint="Process names, separated by commas (excel, outlook)."
                         value={st.blocked_apps} onSave={(list) => save({ blocked_apps: list })} />
            <DoomAppList label="Only these apps (empty: any app)" hint="When set, Doom acts only in these apps."
                         value={st.only_apps} onSave={(list) => save({ only_apps: list })} />
            <div className="text-xs text-fg-subtle">Settings → Security shows where pictures of your screen go.</div>
          </Section>
        </>
      )}
      <DoomSetupCheck />
    </>
  );
}
