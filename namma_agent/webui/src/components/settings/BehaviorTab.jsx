// Settings → BehaviorTab (split out of Settings.jsx, Phase 9 W1).

import { Section, Field, Input, Select, Toggle } from "./shared.jsx";
import { useEffect, useState } from "react";
import { Skeleton } from "../ui/index.js";
import { setVoicePrefs, speak, voiceStatus } from "../../voice.js";
import { fetchAutostart, openAgentBrowser, setAutostart } from "../../api.js";

// Phase 9: voice uses the operating system's own speech engines (Windows
// SAPI voices + dictation, macOS `say`, espeak-ng), with the browser's Web
// Speech API as a fallback or an explicit choice. Saves itself like the rest.
export function VoiceSettings({ cur, setC }) {
  const [st, setSt] = useState(null);
  const [testing, setTesting] = useState(false);
  useEffect(() => { voiceStatus(true).then(setSt); }, []);
  const set = (key, value) => { setC(`voice.${key}`, value); setVoicePrefs({ [key]: value }); };
  if (!st) return <Section title="Voice"><Skeleton lines={3} className="h-5 w-full" /></Section>;
  const voices = st.tts?.voices || [];
  const sttWhat = st.stt?.system ? "your system's speech recognition (offline)"
    : st.stt?.cloud ? "your cloud transcription service" : "the browser (Chrome works best)";
  const indicTts = cur("voice.tts_engine", "auto") === "indic";
  const indic = indicTts || cur("voice.stt_engine", "auto") === "indic";
  const ttsWhat = st.tts?.system ? `${voices.length} system voice${voices.length === 1 ? "" : "s"} on this computer` : "the browser's voices";
  return (
    <Section title="Voice" hint={`Dictation uses ${sttWhat}. Read-aloud uses ${ttsWhat}.`}>
      <Field label="Read aloud with">
        <Select value={cur("voice.tts_engine", "auto")} onChange={(v) => set("tts_engine", v)}
                options={["auto", "system", "browser", { value: "indic", label: "Indian languages (online)" }]} />
      </Field>
      {indic && <IndicVoiceFields st={st} cur={cur} set={set} />}
      {st.tts?.system && !indicTts && (
        <Field label="System voice">
          <select value={cur("voice.tts_voice", "")} onChange={(e) => set("tts_voice", e.target.value)}
                  className="w-full rounded-lg border border-border bg-bg px-2 py-1.5 outline-none focus:border-brand">
            <option value="">System default</option>
            {voices.map((v) => <option key={v.id} value={v.id}>{v.name}{v.lang ? ` (${v.lang})` : ""}</option>)}
          </select>
        </Field>
      )}
      {st.tts?.system && (
        <Field label={`Speed (${cur("voice.tts_rate", 0)})`}>
          <input type="range" min="-5" max="5" step="1" value={cur("voice.tts_rate", 0)} aria-label="Reading speed"
                 onChange={(e) => set("tts_rate", parseInt(e.target.value, 10))} className="w-full" />
        </Field>
      )}
      <div className="flex justify-end">
        <button type="button" disabled={testing}
                onClick={() => { setTesting(true); speak(`Hello, this is how I sound.`, { onEnd: () => setTesting(false) }); }}
                className="px-3 py-1.5 rounded-lg border border-border text-sm hover:bg-surface-sunken disabled:opacity-50">
          {testing ? "Speaking…" : "Test voice"}
        </button>
      </div>
      <Field label="Dictate with">
        <Select value={cur("voice.stt_engine", "auto")} onChange={(v) => set("stt_engine", v)}
                options={["auto", "system", "cloud", "browser", { value: "indic", label: "Indian languages (Whisper)" }]} />
      </Field>
      {cur("voice.stt_engine", "auto") === "indic" && !st.indic?.stt && (
        <div className="text-xs text-fg-muted">Indian-language dictation needs GROQ_API_KEY in .env (a free Groq key works).</div>
      )}
      {!st.stt?.system && st.platform === "Windows" && (
        <div className="text-xs text-fg-muted">No Windows speech recognizer is installed. Add one in Windows Settings → Time &amp; language → Speech.</div>
      )}
    </Section>
  );
}

// Phase 22.5: Indian-language voices: the language (or auto, which reads the script and
// lets Whisper detect it) and the voice. Code-mixed speech ("Kanglish") is fine.
function IndicVoiceFields({ st, cur, set }) {
  const langs = st.indic?.languages || {};
  return (
    <>
      <Field label="Language">
        <Select value={cur("voice.language", "auto")} onChange={(v) => set("language", v)}
                options={Object.entries(langs).map(([value, label]) => ({ value, label }))} />
      </Field>
      <Field label="Voice">
        <Select value={cur("voice.indic.voice_gender", "female")} onChange={(v) => set("indic.voice_gender", v)}
                options={[{ value: "female", label: "Female" }, { value: "male", label: "Male" }]} />
      </Field>
    </>
  );
}

// Phase 5: start-on-login. Self-contained — reads/writes /api/autostart (the
// HKCU Run key on Windows, an XDG autostart entry on Linux), so it needs no
// place in config.yaml and applies instantly, no Save required.
export function AutostartToggle() {
  const [st, setSt] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => { fetchAutostart().then(setSt).catch(() => setSt(null)); }, []);
  if (!st) return null;
  if (!st.supported) {
    return <div className="text-xs text-fg-subtle">
      Start on login isn't supported on {st.platform || "this OS"} yet.</div>;
  }
  const flip = async (v) => {
    setErr("");
    const r = await setAutostart(v).catch((e) => ({ ok: false, error: String(e) }));
    if (r?.ok) setSt((s) => ({ ...s, enabled: r.enabled }));
    else setErr(r?.error || "could not change start-on-login");
  };
  return (
    <>
      <Toggle label="Start when I sign in to this computer" checked={!!st.enabled} onChange={flip} />
      {err && <div className="text-xs text-red-500">{err}</div>}
    </>
  );
}

// Phase 19.1: the desktop's Quick Ask shortcut and whether it reads the selected
// text. Desktop only (window.nammaDesktop.quick); applies at once.
export function QuickAskSettings() {
  const quick = typeof window !== "undefined" ? window.nammaDesktop?.quick : null;
  const [st, setSt] = useState(null);
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  useEffect(() => { quick?.settings().then((s) => { setSt(s); setDraft(s?.shortcut || ""); }); }, [quick]);
  if (!quick || !st) return null;
  async function save(shortcut) {
    const r = await quick.set({ shortcut });
    const reg = r?.registered || {};
    setSt(r);
    if (reg.ok) { setNote(`${reg.accelerator} opens Quick Ask.`); setDraft(reg.accelerator); }
    else {
      const why = reg.error === "taken" ? "another app already uses it"
        : reg.error === "reserved" ? "it opens the full window"
        : reg.error === "used-by-doom" ? "Doom uses it" : "that isn't a shortcut (use a modifier and a key)";
      const free = (reg.suggestions || []).slice(0, 2).join(" or ");
      setNote(`${shortcut} can't be used: ${why}.${free ? ` Try ${free}.` : ""}`);
    }
  }
  const current = st.current || st.registered;
  return (
    <Section title="Quick Ask" hint="A small ask box over any app. Esc or a click outside hides it.">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Shortcut"><Input value={draft} onChange={setDraft} placeholder={st.defaultShortcut} /></Field>
        <button type="button" className="px-3 py-1.5 rounded-lg border border-border text-sm hover:bg-surface-raised"
                disabled={!draft.trim() || draft === current?.accelerator} onClick={() => save(draft.trim())}>Use it</button>
      </div>
      <div role="status" className="text-xs text-fg-subtle">
        {note || (current?.ok ? `${current.accelerator} opens Quick Ask.` : `Not set: ${current?.error || "no shortcut"}.`)}
      </div>
      <Toggle label="Read the selected text when it opens (copied, then your clipboard is put back)"
              checked={st.selection !== false}
              onChange={async (v) => setSt(await quick.set({ selection: v }))} />
    </Section>
  );
}

const DOOM_WHY = {
  taken: "another app already uses it",
  reserved: "it opens the full window",
  "used-by-quick-ask": "Quick Ask uses it",
  invalid: "that isn't a shortcut (use a modifier and a key)",
};

// Phase 26.1: Doom's shortcut — on/off, the chord, press-or-hold. Desktop only
// (window.nammaDesktop.doom); applies at once. Off until Doom's panel and run land.
// 26.9: one of Doom's app lists (blocked / only these), saved when the field loses focus.
export function parseAppList(text) {
  const out = [];
  for (const raw of String(text || "").split(/[,\n]/)) {
    const a = raw.trim().toLowerCase().replace(/\.exe$/, "");
    if (a && !out.includes(a)) out.push(a);
  }
  return out;
}

export function DoomAppList({ label, hint, value, onSave }) {
  const joined = (value || []).join(", ");
  const [text, setText] = useState(joined);
  useEffect(() => setText(joined), [joined]);
  return (
    <Field label={label}>
      <Input value={text} onChange={setText} placeholder={hint}
             onBlur={() => { const list = parseAppList(text); if (list.join(", ") !== joined) onSave(list); }} />
    </Field>
  );
}

export function DoomShortcutSettings() {
  const api = typeof window !== "undefined" ? window.nammaDesktop?.doom : null;
  const [st, setSt] = useState(null);
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  useEffect(() => { api?.settings().then((s) => { setSt(s); setDraft(s?.shortcut || ""); }); }, [api]);
  if (!api || !st) return null;
  async function change(opts) {
    const r = await api.set(opts);
    if (!r) return;
    setSt(r);
    const reg = r.registered || {};
    if (typeof opts.shortcut === "string") {
      if (reg.ok) { setNote(`${reg.accelerator} starts Doom.`); setDraft(reg.accelerator); }
      else {
        const free = (r.suggestions || []).slice(0, 2).join(" or ");
        setNote(`${opts.shortcut} can't be used: ${DOOM_WHY[reg.error] || "it couldn't be set"}.${free ? ` Try ${free}.` : ""}`);
      }
    } else setNote("");
  }
  const current = st.current || st.registered;
  const hold = st.hold || {};
  const firstFree = (st.suggestions || [])[0];
  return (
    <Section title="Shortcut" hint="Press it anywhere to ask Doom; it opens the mic (or a box to type in).">
      <Toggle label="Turn on Doom's shortcut" checked={!!st.enabled} onChange={(v) => change({ enabled: v })} />
      {st.enabled && (
        <>
          <div className="flex flex-wrap items-end gap-2">
            <Field label="Shortcut"><Input value={draft} onChange={setDraft} placeholder={st.defaultShortcut} /></Field>
            <button type="button" className="px-3 py-1.5 rounded-lg border border-border text-sm hover:bg-surface-raised"
                    disabled={!draft.trim() || draft === current?.accelerator} onClick={() => change({ shortcut: draft.trim() })}>Use it</button>
            <button type="button" className="px-3 py-1.5 rounded-lg border border-border text-sm hover:bg-surface-raised"
                    disabled={current?.accelerator === st.defaultShortcut} onClick={() => change({ shortcut: st.defaultShortcut })}>Reset to default</button>
          </div>
          <div role="status" className="text-xs text-fg-subtle">
            {note || (current?.ok ? `${current.accelerator} starts Doom.` : `Not set: ${DOOM_WHY[current?.error] || current?.error || "no shortcut"}.`)}
          </div>
          {st.moved && (
            <div className="text-xs text-fg-subtle">
              {st.moved.reason === "taken" ? "Another app already uses" : "Quick Ask already uses"} {st.moved.from}, so
              Doom moved to {current?.accelerator}{st.moved.reason === "taken" ? " for now (it tries yours again at the next start)" : ""}.
            </div>
          )}
          {st.altgr && (
            <div className="text-xs text-amber-600">
              On your keyboard layout, AltGr with this key types a character, and Doom would take it.
              {firstFree && (
                <> <button type="button" className="underline" onClick={() => change({ shortcut: firstFree })}>Use {firstFree} instead</button></>
              )}
            </div>
          )}
          <fieldset className="space-y-1">
            <legend className="text-xs text-fg-subtle">How the shortcut works</legend>
            <label className="flex items-center gap-2 text-sm">
              <input type="radio" name="doom-trigger" checked={st.trigger !== "hold"} onChange={() => change({ trigger: "toggle" })} />
              Press to start, press again to send
            </label>
            <label className={`flex items-center gap-2 text-sm ${hold.available ? "" : "opacity-60"}`}>
              <input type="radio" name="doom-trigger" disabled={!hold.available} checked={st.trigger === "hold"}
                     onChange={() => change({ trigger: "hold" })} />
              Hold to talk, release to send
            </label>
            {!hold.available && hold.why && <div className="text-xs text-fg-subtle">{hold.why}</div>}
          </fieldset>
        </>
      )}
    </Section>
  );
}

// Settings → Behavior: turn limits, model tuning, voice.
export function BehaviorTab({ form }) {
  const { data, cur, setC, env, setEnv, commitEnv } = form;
  return (
    <>
    <Section title="Behavior">
      <AutostartToggle />
      <Field label="Default mode"><Select value={cur("conversation.default_mode", "agent")} onChange={(v) => setC("conversation.default_mode", v)} options={["agent", "chat"]} /></Field>
      <Toggle label="Auto mode — run tools (incl. shell) without asking" checked={!!cur("conversation.auto_approve", false)} onChange={(v) => setC("conversation.auto_approve", v)} />
      <Field label="Tool step limit (0 = unlimited)"><Input type="number" value={cur("conversation.tool_loop_limit", 0)} onChange={(v) => setC("conversation.tool_loop_limit", parseInt(v || "0", 10))} /></Field>
      <Field label="Sub-agent step limit (0 = same as the tool step limit; 25 when that's unlimited)"><Input type="number" value={cur("delegation.max_steps", 0)} onChange={(v) => setC("delegation.max_steps", Math.max(0, parseInt(v || "0", 10) || 0))} /></Field>
      <Field label="Turn token budget (0 = off) — stop a turn before another tool round once it has used this many tokens"><Input type="number" value={cur("conversation.turn_token_budget", 0)} onChange={(v) => setC("conversation.turn_token_budget", parseInt(v || "0", 10))} /></Field>
      <Field label="History turns kept"><Input type="number" value={cur("conversation.max_history_turns", 12)} onChange={(v) => setC("conversation.max_history_turns", parseInt(v || "0", 10))} /></Field>
      <div className="pt-2 mt-1 border-t border-border" />
      <div className="text-xs text-fg-subtle">Model tuning (applies to every model)</div>
      <Field label="Max tokens"><Input type="number" value={cur("provider.max_tokens", 8192)} onChange={(v) => setC("provider.max_tokens", parseInt(v || "0", 10))} /></Field>
      <Field label={`Temperature (${cur("provider.temperature", 0.3)})`}>
        <input type="range" min="0" max="1" step="0.05" value={cur("provider.temperature", 0.3)}
               onChange={(e) => setC("provider.temperature", parseFloat(e.target.value))} className="w-full" />
      </Field>
      <Field label="Timeout (s)"><Input type="number" value={cur("provider.timeout_s", 60)} onChange={(v) => setC("provider.timeout_s", parseInt(v || "0", 10))} /></Field>
    </Section>
    <QuickAskSettings />
    <VoiceSettings cur={cur} setC={setC} />
    </>
  );
}

// Settings → Browser: which browser the agent drives, and how.
export function BrowserTab({ form }) {
  const { data, cur, setC, env, setEnv, commitEnv } = form;
  return (
    <Section title="Browser & media">
      <Field label="Preferred browser"><Select value={cur("browser.preferred", "auto")} onChange={(v) => setC("browser.preferred", v)} options={["auto", "chrome", "chromium", "brave", "edge", "vivaldi", "opera", "firefox"]} /></Field>
      <Toggle label="Reuse my real browser profile (sign-ins)" checked={!!cur("browser.use_system_profile", true)} onChange={(v) => setC("browser.use_system_profile", v)} />
      <Toggle label="Open videos fullscreen" checked={!!cur("browser.fullscreen", true)} onChange={(v) => setC("browser.fullscreen", v)} />
      <Toggle label="Headless (no visible window)" checked={!!cur("browser.headless", false)} onChange={(v) => setC("browser.headless", v)} />
      <Toggle label="Identify as an AI agent to websites (some sites block agents; videos may not play)" checked={!!cur("browser.identify_as_agent", false)} onChange={(v) => setC("browser.identify_as_agent", v)} />
      <AgentSignIn />
    </Section>
  );
}

// The agent works in its own browser, not yours, so sign in to sites there once. It
// opens in the live view (Take over, sign in, Hand back), so this works even when the
// browser runs hidden.
export function AgentSignIn() {
  const [site, setSite] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const open = (e) => {
    e?.preventDefault();
    setBusy(true);
    setMsg("Opening the agent's browser…");
    openAgentBrowser(site.trim()).then((d) => {
      setBusy(false);
      if (!d || !d.ok) { setMsg((d && d.detail) || "The agent's browser didn't open."); return; }
      setMsg(d.note || "Open in the live view: press Take over, sign in, then Hand back.");
      window.dispatchEvent(new CustomEvent("namma-open-live-browser"));
    });
  };
  return (
    <form onSubmit={open} className="flex flex-col gap-1.5 pt-2" aria-label="Sign in to sites in the agent's browser">
      <span className="text-sm font-medium text-fg">Sign in to sites in the agent's browser</span>
      <span className="text-xs text-fg-subtle">
        The agent shops, books and fills forms in its own browser, not yours. Sign in there once and it stays signed in.
      </span>
      <div className="flex gap-2">
        <input value={site} onChange={(e) => setSite(e.target.value)} aria-label="Site to sign in to"
               placeholder="swiggy.com"
               className="flex-1 rounded-lg border border-border bg-bg px-3 py-1.5 text-sm outline-none focus:border-accent" />
        <button type="submit" disabled={busy}
                className="rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-accent-fg disabled:opacity-60">Open</button>
      </div>
      {msg && <p className="text-xs text-fg-subtle" role="status">{msg}</p>}
    </form>
  );
}
