// Settings → Rules (Phase 17.7): the action gate's standing rules, its two
// switches (quote-bound check, taint) and the parts nobody can change (hard
// blocks, built-in defaults). Rules save together, after the server validates
// them; an invalid rule writes nothing.

import { useEffect, useState } from "react";
import { fetchPolicy, savePolicy } from "../../api.js";
import { Section, ToggleCard } from "./shared.jsx";

const LEVEL_LABEL = {
  auto: "Run without asking",
  only_when_asked: "Only when I asked",
  ask: "Ask me",
  never: "Never — hand to me",
};

const FIELDS = [
  ["tool", "Tool", "gmail_send or mcp_github_*"],
  ["connector", "Connector", "mail, github …"],
  ["domain", "Domain", "amazon.in"],
  ["recipient", "Recipient", "*@family.example"],
  ["amount_max", "Amount up to", ""],
  ["amount_min", "Amount from", ""],
];

const inputCls = "w-full rounded-lg border border-border bg-bg px-2.5 py-1 text-sm outline-none focus:border-brand";

const blankRule = () => ({ id: `rule-${Date.now().toString(36)}`, level: "ask", tool: "", enabled: true });

function RuleRow({ rule, index, data, onChange, onRemove }) {
  const set = (k, v) => onChange({ ...rule, [k]: v });
  return (
    <li className="rounded-xl border border-border p-3 space-y-2" data-rule={rule.id}>
      <div className="flex flex-wrap items-center gap-2">
        <input aria-label={`Rule ${index + 1} name`} value={rule.id || ""} onChange={(e) => set("id", e.target.value)}
               className={`${inputCls} max-w-[12rem] font-mono`} />
        <select aria-label={`Rule ${index + 1} level`} value={rule.level} onChange={(e) => set("level", e.target.value)}
                className={`${inputCls} max-w-[13rem]`}>
          {(data.levels || Object.keys(LEVEL_LABEL)).map((l) => <option key={l} value={l}>{LEVEL_LABEL[l] || l}</option>)}
        </select>
        <label className="flex items-center gap-1.5 text-xs text-fg-muted">
          <input type="checkbox" checked={rule.enabled !== false} onChange={(e) => set("enabled", e.target.checked)} />
          On
        </label>
        <button type="button" onClick={onRemove} className="ml-auto text-xs text-fg-subtle hover:text-danger underline">
          Remove
        </button>
      </div>
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
        {FIELDS.map(([k, label, ph]) => (
          <label key={k} className="text-xs text-fg-subtle space-y-0.5">
            <span>{label}</span>
            <input aria-label={`Rule ${index + 1} ${label.toLowerCase()}`} value={rule[k] ?? ""}
                   placeholder={ph} list={k === "tool" ? "policy-tools" : k === "connector" ? "policy-connectors" : undefined}
                   inputMode={k.startsWith("amount") ? "decimal" : undefined}
                   onChange={(e) => set(k, e.target.value)} className={inputCls} />
          </label>
        ))}
      </div>
      <input aria-label={`Rule ${index + 1} note`} value={rule.note || ""} placeholder="Note (optional)"
             onChange={(e) => set("note", e.target.value)} className={inputCls} />
    </li>
  );
}

export function RulesTab() {
  const [data, setData] = useState(null);
  const [rules, setRules] = useState([]);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState(null);

  const load = (d) => { if (d && d.ok) { setData(d); setRules(d.rules || []); setDirty(false); } };
  useEffect(() => { fetchPolicy().then(load); }, []);

  if (!data) return <div className="text-sm text-fg-subtle">Loading…</div>;

  const edit = (next) => { setRules(next); setDirty(true); setNote(null); };
  async function save() {
    setBusy(true); setNote(null);
    const clean = rules.map((r) => Object.fromEntries(Object.entries(r).filter(([, v]) => v !== "" && v != null)));
    const r = await savePolicy({ rules: clean });
    setBusy(false);
    if (r?.ok) { load(r); setNote({ ok: true, text: "Rules saved — they apply from the next tool call." }); }
    else setNote({ ok: false, text: (r?.errors || [r?.error || "Couldn't save the rules."]).join(" · ") });
  }
  async function toggle(key, value) {
    const r = await savePolicy({ [key]: value });
    if (r?.ok) setData((d) => ({ ...d, [key]: r[key] }));
  }

  return (
    <>
      <Section title="How actions are decided"
               hint="Before any tool runs, a gate decides: run it, ask you, or refuse and hand it to you.">
        <div className="text-sm leading-relaxed text-fg-soft space-y-1.5">
          <p>• With no rule of yours, tools that change things outside the chat <b>ask first</b> and the rest run.</p>
          <p>• In Auto mode and on your own remote channels, an action runs only when <b>your own words in the chat</b> ask for it — a separate check quotes them, and code confirms the quote is really yours.</p>
          <p>• A recipient, link, amount or file path that came from an email, web page or other outside content — not from you — <b>always asks</b>.</p>
        </div>
      </Section>

      <Section title="Checks">
        <ToggleCard rows={[
          { id: "quote", label: "Quote check — Auto mode runs only what you asked for (one extra model call per action)",
            checked: data.quote_check, onChange: (v) => toggle("quote_check", v) },
          { id: "taint", label: "Ask when a target came from outside content",
            checked: data.taint, onChange: (v) => toggle("taint", v) },
        ]} />
      </Section>

      <Section title="Your rules"
               hint="The most specific matching rule wins; when two are equally specific, the stricter one wins.">
        <datalist id="policy-tools">{(data.tools || []).map((t) => <option key={t} value={t} />)}</datalist>
        <datalist id="policy-connectors">{(data.connectors || []).map((t) => <option key={t} value={t} />)}</datalist>
        <ul className="space-y-2">
          {rules.map((r, i) => (
            <RuleRow key={i} rule={r} index={i} data={data}
                     onChange={(nr) => edit(rules.map((x, j) => (j === i ? nr : x)))}
                     onRemove={() => edit(rules.filter((_, j) => j !== i))} />
          ))}
        </ul>
        {!rules.length && <div className="text-sm text-fg-subtle">No rules yet — the defaults below apply.</div>}
        <div className="flex flex-wrap items-center gap-2 mt-2">
          <button type="button" onClick={() => edit([...rules, blankRule()])}
                  className="px-3 py-1.5 rounded-lg border border-border text-sm hover:bg-surface-hover">Add rule</button>
          <button type="button" onClick={save} disabled={!dirty || busy}
                  className="px-3 py-1.5 rounded-lg bg-brand text-white text-sm hover:bg-brand-deep disabled:opacity-40">
            {busy ? "Saving…" : "Save rules"}
          </button>
          {note && <span role="status" className={`text-xs ${note.ok ? "text-success" : "text-danger"}`}>{note.text}</span>}
        </div>
      </Section>

      <Section title="Built in" hint="These can't be changed.">
        <div className="rounded-xl border border-border divide-y divide-border text-sm">
          {(data.hard_blocks || []).map((h) => (
            <div key={h.id} className="px-3.5 py-2 flex items-center gap-2">
              <span className="text-danger font-medium">Never</span>
              <span className="text-fg-soft">{h.label}</span>
              <span className="ml-auto text-xs text-fg-subtle">always handed to you</span>
            </div>
          ))}
          {(data.builtin || []).map((r) => (
            <div key={r.id} className="px-3.5 py-2 flex items-center gap-2">
              <span className="font-medium text-fg">{LEVEL_LABEL[r.level] || r.level}</span>
              <span className="text-fg-soft">{r.note}</span>
            </div>
          ))}
        </div>
      </Section>
    </>
  );
}
