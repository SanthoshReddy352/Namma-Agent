// Settings → Vault (Phase 17.5): saved logins, cards, one-time codes and cookies
// the agent can use without seeing. The agent gets a handle (vault://site/login);
// the browser fills the value on that site only. Values are never shown again,
// and a card's security code is never stored.

import { useEffect, useState } from "react";
import { addVaultEntry, fetchVaultEntries, removeVaultEntry, updateVaultEntry } from "../../api.js";
import { Section } from "./shared.jsx";

const TYPE_LABEL = { login: "Login", card: "Card", totp: "One-time code", cookies: "Signed-in session" };

const FORMS = {
  login: [["domain", "Site", "amazon.in"], ["username", "Username or email", ""], ["password", "Password", "", true]],
  card: [["number", "Card number", "", true], ["expiry", "Expiry", "MM/YY"], ["name", "Name on card", ""],
         ["domains", "Sites that may use it", "amazon.in, flipkart.com"]],
  totp: [["domain", "Site", "github.com"], ["seed", "Setup key (base32)", "", true], ["label", "Label", ""]],
  cookies: [["domain", "Site", "example.com"], ["identity", "Identity", "work"], ["cookies", "Cookies (JSON list)", '[{"name":"sid","value":"…"}]', true]],
};

const inputCls = "w-full rounded-lg border border-border bg-bg px-3 py-1.5 text-sm outline-none focus:border-brand";
const fmtAt = (s) => (s ? new Date(s * 1000).toLocaleString() : "");

function FieldGrid({ kind, vals, setVals, editing = false }) {
  return (
    <div className="grid sm:grid-cols-2 gap-2">
      {FORMS[kind].map(([k, label, ph, secret]) => {
        const hint = editing ? (secret ? "unchanged — type to replace" : "unchanged") : ph;
        return (
          <label key={k} className="text-xs text-fg-subtle space-y-0.5">
            <span>{label}</span>
            {k === "cookies"
              ? <textarea aria-label={label} value={vals[k] || ""} placeholder={hint} rows={3} spellCheck={false}
                          onChange={(e) => setVals({ ...vals, [k]: e.target.value })} className={`${inputCls} font-mono`} />
              : <input aria-label={label} value={vals[k] || ""} placeholder={hint} spellCheck={false}
                       type={secret ? "password" : "text"} autoComplete={secret ? "new-password" : "off"}
                       onChange={(e) => setVals({ ...vals, [k]: e.target.value })} className={inputCls} />}
          </label>
        );
      })}
    </div>
  );
}

// Edit: every field starts blank and blank means "keep" — so a stored value is never
// shown or round-tripped. Only what the user types is sent.
function EditEntry({ e, onDone, onCancel }) {
  const [vals, setVals] = useState(() => (
    e.type === "card" ? { domains: (e.domains || []).join(", ") }
      : e.type === "totp" ? { label: e.label || "" } : {}));
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState(null);
  async function save(ev) {
    ev.preventDefault();
    const body = Object.fromEntries(Object.entries(vals).filter(([, v]) => String(v).trim()));
    setBusy(true); setNote(null);
    const r = await updateVaultEntry(e.handle, body);
    setBusy(false);
    if (r?.ok) onDone?.(r);
    else setNote(r?.error || "Couldn't save it.");
  }
  return (
    <form onSubmit={save} className="mt-2 rounded-xl border border-border p-3 space-y-2" aria-label={`Edit ${e.handle}`}>
      <FieldGrid kind={e.type} vals={vals} setVals={setVals} editing />
      <div className="flex items-center gap-2">
        <button type="submit" disabled={busy}
                className="px-3 py-1.5 rounded-lg bg-brand text-white text-sm hover:bg-brand-deep disabled:opacity-40">
          {busy ? "Saving…" : "Save changes"}
        </button>
        <button type="button" onClick={onCancel} className="px-3 py-1.5 rounded-lg border border-border text-sm">Cancel</button>
        {note && <span role="status" className="text-xs text-danger">{note}</span>}
      </div>
    </form>
  );
}

function AddEntry({ onDone }) {
  const [kind, setKind] = useState("login");
  const [vals, setVals] = useState({});
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState(null);
  async function save(e) {
    e.preventDefault();
    setBusy(true); setNote(null);
    const r = await addVaultEntry({ type: kind, ...vals });
    setBusy(false);
    if (r?.ok) { setVals({}); setNote({ ok: true, text: `Saved as ${r.added}` }); onDone?.(r); }
    else setNote({ ok: false, text: r?.error || "Couldn't save it." });
  }
  return (
    <form onSubmit={save} className="rounded-xl border border-border p-3 space-y-2" aria-label="Add to the vault">
      <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Entry type">
        {Object.keys(FORMS).map((k) => (
          <button key={k} type="button" role="radio" aria-checked={kind === k}
                  onClick={() => { setKind(k); setVals({}); setNote(null); }}
                  className={`px-2.5 py-1 rounded-lg text-sm border ${kind === k ? "border-brand bg-accent-wash text-fg" : "border-border text-fg-subtle"}`}>
            {TYPE_LABEL[k]}
          </button>
        ))}
      </div>
      <FieldGrid kind={kind} vals={vals} setVals={setVals} />
      {kind === "card" && (
        <div className="text-xs text-fg-subtle">The security code (CVC) is never stored — you type it at checkout.</div>
      )}
      <div className="flex items-center gap-2">
        <button type="submit" disabled={busy}
                className="px-3 py-1.5 rounded-lg bg-brand text-white text-sm hover:bg-brand-deep disabled:opacity-40">
          {busy ? "Saving…" : "Save to vault"}
        </button>
        {note && <span role="status" className={`text-xs ${note.ok ? "text-success" : "text-danger"}`}>{note.text}</span>}
      </div>
    </form>
  );
}

function EntryRow({ e, onRemoved }) {
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const fills = e.fills || [];
  const refused = fills.filter((f) => !f.ok).length;
  const detail = e.type === "login" ? e.username : e.type === "card" ? `•••• ${e.last4} · ${e.expiry}`
    : e.type === "totp" ? e.label : e.type === "cookies" ? `${e.identity} · ${e.count} cookies` : "";
  return (
    <li className="px-3.5 py-2.5" data-handle={e.handle}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-medium px-1.5 py-0.5 rounded bg-surface-hover text-fg-subtle">{TYPE_LABEL[e.type] || e.type}</span>
        <span className="text-sm text-fg">{(e.domains || []).join(", ")}</span>
        {detail && <span className="text-sm text-fg-subtle">{detail}</span>}
        <code className="text-xs text-fg-subtle">{e.handle}</code>
        <span className="ml-auto flex items-center gap-2">
          <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
                  className="text-xs text-fg-subtle hover:text-fg underline">
            {fills.length ? `Fill history (${fills.length}${refused ? `, ${refused} refused` : ""})` : "No fills yet"}
          </button>
          {!confirm && <button type="button" onClick={() => setEditing((v) => !v)} aria-expanded={editing}
                               className="text-xs text-fg-subtle hover:text-fg underline">Edit</button>}
          {!confirm && <button type="button" onClick={() => setConfirm(true)} className="text-xs text-fg-subtle hover:text-danger underline">Delete</button>}
          {confirm && (
            <>
              <span className="text-xs text-danger">Delete it? This can't be undone.</span>
              <button type="button" onClick={() => setConfirm(false)} className="text-xs px-2 py-0.5 rounded border border-border">Cancel</button>
              <button type="button" onClick={async () => onRemoved?.(await removeVaultEntry(e.handle))}
                      className="text-xs px-2 py-0.5 rounded bg-danger text-white">Delete</button>
            </>
          )}
        </span>
      </div>
      {editing && <EditEntry e={e} onCancel={() => setEditing(false)}
                             onDone={(r) => { setEditing(false); onRemoved?.(r); }} />}
      {open && fills.length > 0 && (
        <ul className="mt-1.5 ml-1 space-y-0.5 text-xs" aria-label={`Fill history for ${e.handle}`}>
          {fills.map((f, i) => (
            <li key={i} className={f.ok ? "text-fg-soft" : "text-danger"}>
              {fmtAt(f.at)} · {f.domain || "unknown site"} · {f.field} · {f.ok ? "filled" : `refused: ${f.reason}`}
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

export function VaultTab() {
  const [data, setData] = useState(null);
  const load = (d) => d && d.ok !== undefined && setData(d);
  useEffect(() => { fetchVaultEntries().then(load); }, []);
  if (!data) return <div className="text-sm text-fg-subtle">Loading…</div>;
  return (
    <>
      <Section title="How the vault works"
               hint={`Stored in the ${data.backend || "secret"} vault on this computer.`}>
        <div className="text-sm leading-relaxed text-fg-soft space-y-1.5">
          <p>• The assistant never sees a saved value. It gets a handle like <code>vault://example.com/login</code> and asks the browser to fill it.</p>
          <p>• A value is filled only on its own site, over HTTPS, in the page itself — never in an embedded frame. Anything else is refused and listed in the fill history.</p>
          <p>• Filling a form still goes through your rules: by default it asks you first.</p>
        </div>
      </Section>
      <Section title="Saved entries">
        <ul className="rounded-xl border border-border divide-y divide-border">
          {(data.entries || []).map((e) => <EntryRow key={e.handle} e={e} onRemoved={load} />)}
          {!(data.entries || []).length && <li className="px-3.5 py-3 text-sm text-fg-subtle">Nothing saved yet.</li>}
        </ul>
      </Section>
      <Section title="Add">
        <AddEntry onDone={load} />
      </Section>
    </>
  );
}
