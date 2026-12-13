// Settings → PersonaTab (split out of Settings.jsx, Phase 9 W1).

import { useEffect, useRef, useState } from "react";
import { deletePersona, fetchPersona, fetchPersonas, generatePersona, savePersona, saveSettings, setPersona } from "../../api.js";
import { _pinput, Section, _btn } from "./shared.jsx";
import PersonaPortrait from "../PersonaPortrait.jsx";

export function PersonaTab({ onAssistantNameChanged }) {
  const [list, setList] = useState(null);
  const [active, setActive] = useState("");
  const [name, setName] = useState("");
  const [nameSaved, setNameSaved] = useState(false);
  const savedName = useRef(null);  // last saved name, so a blur without edits writes nothing
  const [showManual, setShowManual] = useState(false);
  const blankDraft = { id: "", name: "", identity: "", tone: "", dos: "", donts: "" };
  const [draft, setDraft] = useState(blankDraft);
  const [desc, setDesc] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");

  useEffect(() => {
    const sync = () => fetchPersonas().then((r) => { if (r) setActive(r.active || ""); });
    window.addEventListener("namma-personas-changed", sync);
    fetchPersonas().then((r) => {
      if (!r) return;
      setList(r.personas || []); setActive(r.active || "");
      if (r.assistant_name) { setName(r.assistant_name); savedName.current = r.assistant_name; }
    });
    return () => window.removeEventListener("namma-personas-changed", sync);
  }, []);

  async function choosePersona(id) {
    setActive(id);
    await setPersona(id);
    const p = (list || []).find((x) => x.id === id);
    window.dispatchEvent(new CustomEvent("namma-personas-changed",   // the sidebar rail + the chat divider
      { detail: { switched: id, name: p ? `${p.name}${p.title ? `, ${p.title}` : ""}` : id } }));
  }
  async function saveName() {
    const n = name.trim(); if (!n || n === savedName.current) return;
    savedName.current = n;
    await saveSettings({ assistant: { name: n } }, {});
    onAssistantNameChanged?.(n);
    setNameSaved(true); setTimeout(() => setNameSaved(false), 2000);
  }
  async function generate() {
    setBusy(true); setMsg("");
    const r = await generatePersona(desc);
    setBusy(false);
    if (r?.ok && r.persona) {
      const p = r.persona;
      setDraft({ id: "", name: p.name || "", identity: p.identity || "", tone: p.tone || "",
                 dos: (p.dos || []).join("\n"), donts: (p.donts || []).join("\n") });
      setShowManual(true); setMsg("Drafted below — review, tweak, then Save persona.");
    } else setMsg(r?.error || "couldn't generate a persona");
  }
  async function editPersona(id) {
    setMsg("");
    const r = await fetchPersona(id);
    if (r?.ok && r.persona) {
      const p = r.persona;
      // Keep the id so saving edits this persona in place (editing a built-in
      // writes an editable copy that overrides it).
      setDraft({ id: p.id, name: p.name || "", identity: p.identity || "", tone: p.tone || "",
                 dos: (p.dos || []).join("\n"), donts: (p.donts || []).join("\n") });
      setShowManual(true);
      if (p.source === "builtin") setMsg("Editing a built-in saves your own editable copy that overrides it.");
    } else setMsg("couldn't load that persona");
  }
  function newDraft() { setDraft(blankDraft); setShowManual(true); setMsg(""); }
  async function saveDraft() {
    setBusy(true); setMsg("");
    const r = await savePersona(draft);
    setBusy(false);
    if (r?.ok) {
      setList(r.personas || list);
      setDraft(blankDraft); setDesc(""); setShowManual(false); setMsg("");
      if (r.saved?.id) choosePersona(r.saved.id);
    } else setMsg(r?.error || "couldn't save the persona");
  }
  async function remove(id) {
    const r = await deletePersona(id);
    if (r) { setList(r.personas || []); setActive(r.active || active); window.dispatchEvent(new CustomEvent("namma-personas-changed")); }
  }

  if (list === null) return <div className="text-ink-faint">Loading…</div>;
  return (
    <div className="space-y-5">
      <Section title="Assistant name" hint="What your assistant is called everywhere — chat, voice, Telegram, the window title.">
        <div className="flex gap-2">
          <input value={name} onChange={(e) => setName(e.target.value)} aria-label="Assistant name"
                 onBlur={saveName} onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }}
                 placeholder="e.g. Heaven, Jarvis, Aria" className={_pinput} />
        </div>
        {nameSaved && <div role="status" className="text-success text-sm">Saved — applied live.</div>}
      </Section>

      <div className="border-t border-border" />

      <PersonaExplainer name={name || "your assistant"} />

      <Section title="Choose a persona" hint="Switching applies immediately, in every chat and mode.">
        <div role="radiogroup" aria-label="Active persona" className="grid grid-cols-[minmax(0,1fr)] gap-2">
          {list.map((p) => (
            <div key={p.id} role="radio" aria-checked={p.id === active} tabIndex={0}
                 onClick={() => choosePersona(p.id)}
                 onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choosePersona(p.id); } }}
                 className={`flex items-center gap-3 rounded-xl border p-2.5 cursor-pointer transition ${p.id === active
                   ? "border-brand ring-2 ring-brand/25 bg-accent-wash" : "border-border hover:border-brand/50"}`}
                 data-persona={p.id}>
              <PersonaPortrait persona={p} size={44} />
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline gap-1.5 min-w-0">
                  <span className="font-medium text-fg truncate">{p.name}</span>
                  {p.title && <span className="text-xs text-fg-subtle shrink-0">{p.title}</span>}
                  {p.id === active && <span className="text-2xs font-semibold uppercase tracking-wider text-accent shrink-0">active</span>}
                </div>
                {p.best_for && <div className="text-xs text-fg-soft truncate">Best for {p.best_for}</div>}
                {p.tone && <div className="text-2xs text-fg-subtle truncate">Tone: {p.tone}</div>}
              </div>
              <button onClick={(e) => { e.stopPropagation(); editPersona(p.id); }} title="Edit / view full instructions"
                      className="text-xs underline text-fg-subtle hover:text-fg shrink-0">
                {p.source === "user" ? "edit" : "view"}
              </button>
              {p.source === "user"
                ? <button onClick={(e) => { e.stopPropagation(); remove(p.id); }} title="Delete persona" aria-label={`Delete ${p.name}`}
                          className="px-1 text-ink-faint hover:text-red-500 text-base leading-none shrink-0">×</button>
                : <span className="text-2xs text-fg-subtle shrink-0">built-in</span>}
            </div>
          ))}
        </div>
      </Section>

      <div className="border-t border-border" />

      <Section title="Create a persona" hint="Describe one and let your assistant draft it, or write the instructions yourself.">
        <div className="flex gap-2">
          <input value={desc} onChange={(e) => setDesc(e.target.value)}
                 onKeyDown={(e) => { if (e.key === "Enter" && desc.trim()) generate(); }}
                 placeholder="Describe it, e.g. “a calm stoic mentor who teaches by asking questions”"
                 className={_pinput} />
          <button onClick={generate} disabled={busy || !desc.trim()} className={_btn}>
            {busy ? "…" : "Generate"}
          </button>
        </div>
        <button type="button" onClick={() => (showManual ? setShowManual(false) : newDraft())}
                className="text-sm underline text-fg-subtle">
          {showManual ? "hide editor" : "or write it manually"}
        </button>

        {showManual && (
          <div className="space-y-2 rounded-xl border border-border p-3">
            <div className="text-xs text-fg-subtle">
              {draft.id ? `Editing “${draft.id}”` : "New persona"}
            </div>
            <input value={draft.name} onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
                   placeholder="Persona name (e.g. “Sage”)" className={_pinput} />
            <textarea value={draft.identity} onChange={(e) => setDraft((d) => ({ ...d, identity: e.target.value }))}
                      rows={4} placeholder="Identity — the “You are …” system-prompt text. Use {name} where the assistant's name should appear."
                      className={`${_pinput} resize-y`} />
            <input value={draft.tone} onChange={(e) => setDraft((d) => ({ ...d, tone: e.target.value }))}
                   placeholder="Tone (comma-separated, e.g. warm, witty, capable)" className={_pinput} />
            <div className="flex gap-2">
              <textarea value={draft.dos} onChange={(e) => setDraft((d) => ({ ...d, dos: e.target.value }))}
                        rows={3} placeholder="Do — one rule per line" className={`${_pinput} resize-y`} />
              <textarea value={draft.donts} onChange={(e) => setDraft((d) => ({ ...d, donts: e.target.value }))}
                        rows={3} placeholder="Don't — one rule per line" className={`${_pinput} resize-y`} />
            </div>
            <button onClick={saveDraft} disabled={busy || !draft.name.trim() || !draft.identity.trim()} className={_btn}>
              {busy ? "Saving…" : "Save persona"}
            </button>
          </div>
        )}
        {msg && <div className="text-sm text-brand-deep dark:text-emerald-400">{msg}</div>}
      </Section>
    </div>
  );
}

// What a persona is, how it differs from a role, and how the main agent uses
// personas for sub-agents (owner request 2026-11-27: "explain the personas
// properly"). `name` is the configured assistant name, never hard-coded.
export function PersonaExplainer({ name }) {
  return (
    <section aria-labelledby="persona-explainer" className="rounded-xl border border-border bg-surface p-4 space-y-3 text-sm">
      <h3 id="persona-explainer" className="font-medium text-fg">What is a persona?</h3>
      <p className="text-fg-soft">
        A persona is the <b>manner</b> {name} speaks and works in: a tone, a short list of rules (do / don&apos;t)
        and the kind of work it is best at. It is not a different assistant. It is still {name}, with the same
        memory, tools, models and settings; only the voice and the way it approaches a task change.
      </p>
      <dl className="grid gap-2 sm:grid-cols-2">
        <div className="rounded-lg bg-bg/60 p-2.5">
          <dt className="text-xs font-semibold uppercase tracking-wider text-fg-subtle">Roles: what it is doing</dt>
          <dd className="mt-1 text-fg-soft">
            The mode you pick in the composer. <b>Imperator</b> (Agent) acts with tools, <b>Scriba</b> (Chat) only
            talks, <b>Architectus</b> (Setup) configures the app, and <b>Legatus</b> is a sub-agent doing delegated work.
          </dd>
        </div>
        <div className="rounded-lg bg-bg/60 p-2.5">
          <dt className="text-xs font-semibold uppercase tracking-wider text-fg-subtle">Personas: how it does it</dt>
          <dd className="mt-1 text-fg-soft">
            The character on top of any role. Caesar is decisive and plans campaigns, Cicero persuades, Augustus
            organises, Seneca advises, Aurelius reviews. The default persona is plain {name}.
          </dd>
        </div>
      </dl>
      <div className="space-y-1.5 text-fg-soft">
        <p><b>Your persona.</b> The one you choose below (or on the sidebar rail) shapes every reply in your chats.</p>
        <p>
          <b>Switching in the middle of a chat.</b> Your next message is answered by the new persona; a line in
          the chat marks where it changed. Earlier replies stay as they were, and the conversation, memory,
          tools and model carry on unchanged: only the manner of the replies changes. It applies to every chat,
          and a reply already being written finishes in the old persona.
        </p>
        <p>
          <b>Personas for sub-agents.</b> When Imperator delegates work, it can give each Legatus the persona whose
          strength fits the job, for example Cicero to draft a persuasive email or Seneca to weigh the risks of a
          plan. Open the side panel&apos;s <b>Runs</b> tab to see which persona each sub-agent used, the complete brief and
          system prompt Imperator gave it, every step it took, its result, and its full transcript.
        </p>
      </div>
    </section>
  );
}
