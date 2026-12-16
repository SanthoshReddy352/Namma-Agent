// Settings → Vault (Phase 17.5): saved logins, cards, one-time codes and cookies
// the agent can use without seeing. The agent gets a handle (vault://site/login);
// the browser fills the value on that site only. Values are never shown again,
// and a card's security code is never stored.

import { useEffect, useState } from "react";
import { IconClock, IconCookie, IconCreditCard, IconKey, IconLock, IconX } from "@tabler/icons-react";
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

const inputCls = "w-full rounded-xl border border-border bg-surface-sunken px-3 py-2.5 text-sm outline-none focus:border-brand focus:ring-1 focus:ring-brand";
const KIND_ICON = { login: IconKey, card: IconCreditCard, totp: IconClock, cookies: IconCookie };
const KIND_HINT = { login: "Sign in to a site", card: "Pay at checkout", totp: "2-step codes", cookies: "A signed-in session" };

// ── the card form (owner feedback 2026-12-16: the plain fields were hard to use) ──
export const digitsOnly = (v) => String(v || "").replace(/\D/g, "");
export function luhnOk(num) {
  const d = digitsOnly(num);
  if (d.length < 12 || d.length > 19) return false;
  let sum = 0;
  for (let i = 0; i < d.length; i++) {
    let n = Number(d[d.length - 1 - i]);
    if (i % 2) { n *= 2; if (n > 9) n -= 9; }
    sum += n;
  }
  return sum % 10 === 0;
}
export const brand = (num) => {
  const d = digitsOnly(num);
  if (/^4/.test(d)) return "Visa";
  if (/^(5[1-5]|2(2[2-9]|[3-6]\d|7[01]|720))/.test(d)) return "Mastercard";
  if (/^(60|65|81|82|508|353|356)/.test(d)) return "RuPay";
  if (/^3[47]/.test(d)) return "Amex";
  return "";
};
export const groupCard = (num) => {
  const d = digitsOnly(num).slice(0, 19);
  const sizes = /^3[47]/.test(d) ? [4, 6, 5] : [4, 4, 4, 4, 3];
  const out = [];
  let i = 0;
  for (const n of sizes) { if (i >= d.length) break; out.push(d.slice(i, i + n)); i += n; }
  return out.join(" ");
};
// "1" → "1", "4" → "04/", "12" → "12/", "123" → "12/3"; deleting the slash drops the month's last digit.
export function formatExpiry(next, prev = "") {
  let d = digitsOnly(next).slice(0, 4);
  if (next.length < prev.length && prev.endsWith("/") && !next.includes("/")) d = d.slice(0, -1);
  else if (d.length === 1 && d > "1") d = "0" + d;
  if (d.length < 2) return d;
  if (d.length === 2 && next.length >= prev.length) return d + "/";
  return d.length === 2 ? d : `${d.slice(0, 2)}/${d.slice(2)}`;
}
export function expiryProblem(exp, required = true, now = new Date()) {
  if (!exp) return required ? "Needed" : null;
  const m = /^(\d{2})\/(\d{2})$/.exec(exp);
  if (!m) return "Use MM/YY";
  const mm = Number(m[1]), yy = 2000 + Number(m[2]);
  if (mm < 1 || mm > 12) return "The month is 01 to 12";
  if (yy < now.getFullYear() || (yy === now.getFullYear() && mm < now.getMonth() + 1)) return "This card has expired";
  return null;
}
const cleanSite = (raw) => String(raw || "").trim().toLowerCase().replace(/^[a-z]+:\/\//, "").split(/[/?#]/)[0].replace(/^www\./, "").replace(/[,.\s]+$/, "");

function CardPreview({ number, last4, expiry, name }) {
  const d = digitsOnly(number);
  const l4 = d.length >= 4 ? d.slice(-4) : last4 || "····";
  return (
    <div className="relative rounded-2xl bg-gradient-to-br from-brand to-brand-deep text-white p-4 h-40 w-full max-w-[20rem] shadow-sm" aria-hidden="true">
      <IconCreditCard size={22} />
      <span className="absolute top-4 right-4 text-sm font-semibold">{brand(d) || "Card"}</span>
      <div className="absolute bottom-4 left-4 right-4 space-y-1.5">
        <div className="font-mono text-lg tracking-wider">•••• •••• •••• {l4}</div>
        <div className="flex justify-between text-xs opacity-90">
          <span className="uppercase truncate mr-2">{name || "Name on card"}</span>
          <span className="font-mono">{expiry || "MM/YY"}</span>
        </div>
      </div>
    </div>
  );
}

function SiteChips({ sites, onChange }) {
  const [text, setText] = useState("");
  const add = () => {
    const s = cleanSite(text);
    if (s && !sites.includes(s)) onChange([...sites, s]);
    setText("");
  };
  return (
    <div className="space-y-1.5">
      <div className="text-xs font-medium text-fg">Shops that may use this card</div>
      {sites.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {sites.map((s) => (
            <span key={s} className="inline-flex items-center gap-1 rounded-full bg-accent-wash text-brand-deep dark:text-brand pl-3 pr-1 py-0.5 text-sm">
              {s}
              <button type="button" aria-label={`Remove ${s}`} onClick={() => onChange(sites.filter((x) => x !== s))}
                      className="p-0.5 rounded-full hover:bg-brand/10"><IconX size={13} /></button>
            </span>
          ))}
        </div>
      )}
      <div className="flex gap-2">
        <input aria-label="Sites that may use it" value={text} placeholder={sites.length ? "Add another" : "amazon.in"} spellCheck={false}
               onChange={(e) => { const v = e.target.value; if (/[,\s]$/.test(v)) { setText(v.slice(0, -1)); setTimeout(add, 0); } else setText(v); }}
               onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }}
               onBlur={() => text.trim() && add()} className={inputCls} />
        <button type="button" onClick={add} disabled={!cleanSite(text)}
                className="px-3 rounded-xl bg-accent-wash text-brand-deep dark:text-brand text-sm disabled:opacity-40">Add</button>
      </div>
      <div className="text-xs text-fg-subtle">Only these shops can use the card. For a test shop on this computer, add 127.0.0.1.</div>
    </div>
  );
}

// A card: live preview, number in groups of four with a check as you type, MM/YY
// written for you, the name, and the shops as chips. Editing: blank keeps what's saved.
function CardFields({ vals, setVals, editing = false, saved = {} }) {
  const num = digitsOnly(vals.number);
  const numErr = num.length >= 15 && !luhnOk(num) ? "That number doesn't check out. Look at it again." : null;
  const expErr = (vals.expiry || "").length === 5 ? expiryProblem(vals.expiry, !editing) : null;
  const sites = vals.sites || [];
  return (
    <div className="space-y-4">
      <CardPreview number={num} last4={saved.last4} expiry={vals.expiry || saved.expiry} name={vals.name} />
      <div className="space-y-3 min-w-0">
        <label className="block space-y-1">
          <span className="text-xs font-medium text-fg">Card number</span>
          <input aria-label="Card number" type="password" autoComplete="off" inputMode="numeric" spellCheck={false}
                 value={groupCard(num)} placeholder={editing ? "unchanged — type to replace" : "1234 5678 9012 3456"}
                 onChange={(e) => setVals({ ...vals, number: digitsOnly(e.target.value).slice(0, 19) })}
                 className={`${inputCls} font-mono tracking-wider ${numErr ? "border-danger" : ""}`} />
          <span className={`block text-xs ${numErr ? "text-danger" : "text-fg-subtle"}`}>
            {numErr || (num.length >= 12 && luhnOk(num) ? `✓ Looks right · ${brand(num) || "card"} ending ${num.slice(-4)}`
              : num.length ? `${num.length} digits so far` : "Hidden as you type.")}
          </span>
        </label>
        <div className="grid grid-cols-[7rem,1fr] gap-3">
          <label className="block space-y-1">
            <span className="text-xs font-medium text-fg">Expiry</span>
            <input aria-label="Expiry" inputMode="numeric" value={vals.expiry || ""} placeholder={editing ? saved.expiry || "MM/YY" : "MM/YY"}
                   onChange={(e) => setVals({ ...vals, expiry: formatExpiry(e.target.value, vals.expiry || "") })}
                   className={`${inputCls} font-mono ${expErr ? "border-danger" : ""}`} />
            {expErr && <span className="block text-xs text-danger">{expErr}</span>}
          </label>
          <label className="block space-y-1">
            <span className="text-xs font-medium text-fg">Name on card</span>
            <input aria-label="Name on card" value={vals.name || ""} placeholder={editing ? "unchanged" : "As printed"} autoComplete="off"
                   onChange={(e) => setVals({ ...vals, name: e.target.value.toUpperCase() })} className={inputCls} />
          </label>
        </div>
        <SiteChips sites={sites} onChange={(v) => setVals({ ...vals, sites: v })} />
        <div className="flex items-center gap-2 rounded-xl bg-surface-sunken px-3 py-2 text-xs text-fg-subtle">
          <IconLock size={14} /> The security code (CVC) is never stored — you type it each time you pay.
        </div>
      </div>
    </div>
  );
}

// What the server gets for a card: digits, MM/YY, the name and "a, b" sites.
const cardBody = (vals) => {
  const out = { number: digitsOnly(vals.number), expiry: vals.expiry || "", name: (vals.name || "").trim(),
                domains: (vals.sites || []).join(", ") };
  return Object.fromEntries(Object.entries(out).filter(([, v]) => v));
};
const cardReady = (vals, editing) => {
  const num = digitsOnly(vals.number);
  if (!editing && !luhnOk(num)) return false;
  if (editing && num && !luhnOk(num)) return false;
  if (expiryProblem(vals.expiry || "", !editing)) return false;
  return (vals.sites || []).length > 0;
};
const fmtAt = (s) => (s ? new Date(s * 1000).toLocaleString() : "");

function FieldGrid({ kind, vals, setVals, editing = false }) {
  return (
    <div className="grid sm:grid-cols-2 gap-3">
      {FORMS[kind].map(([k, label, ph, secret]) => {
        const hint = editing ? (secret ? "unchanged — type to replace" : "unchanged") : ph;
        return (
          <label key={k} className={`block space-y-1 ${k === "cookies" ? "sm:col-span-2" : ""}`}>
            <span className="text-xs font-medium text-fg">{label}</span>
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
    e.type === "card" ? { sites: [...(e.domains || [])] }
      : e.type === "totp" ? { label: e.label || "" } : {}));
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState(null);
  async function save(ev) {
    ev.preventDefault();
    const body = e.type === "card" ? cardBody(vals)
      : Object.fromEntries(Object.entries(vals).filter(([, v]) => String(v).trim()));
    setBusy(true); setNote(null);
    const r = await updateVaultEntry(e.handle, body);
    setBusy(false);
    if (r?.ok) onDone?.(r);
    else setNote(r?.error || "Couldn't save it.");
  }
  return (
    <form onSubmit={save} className="mt-2 rounded-2xl border border-border bg-surface p-4 space-y-3" aria-label={`Edit ${e.handle}`}>
      {e.type === "card"
        ? <CardFields vals={vals} setVals={setVals} editing saved={{ last4: e.last4, expiry: e.expiry }} />
        : <FieldGrid kind={e.type} vals={vals} setVals={setVals} editing />}
      <div className="flex items-center gap-2">
        <button type="submit" disabled={busy || (e.type === "card" && !cardReady(vals, true))}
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
    const r = await addVaultEntry({ type: kind, ...(kind === "card" ? cardBody(vals) : vals) });
    setBusy(false);
    if (r?.ok) { setVals({}); setNote({ ok: true, text: `Saved as ${r.added}` }); onDone?.(r); }
    else setNote({ ok: false, text: r?.error || "Couldn't save it." });
  }
  return (
    <form onSubmit={save} className="rounded-2xl border border-border bg-surface p-4 space-y-4" aria-label="Add to the vault">
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2" role="radiogroup" aria-label="Entry type">
        {Object.keys(FORMS).map((k) => {
          const Icon = KIND_ICON[k];
          return (
            <button key={k} type="button" role="radio" aria-checked={kind === k} aria-label={TYPE_LABEL[k]}
                    onClick={() => { setKind(k); setVals({}); setNote(null); }}
                    className={`text-left rounded-xl border px-3 py-2.5 transition-colors ${kind === k ? "border-brand border-2 bg-accent-wash" : "border-border hover:bg-surface-hover"}`}>
              <Icon size={18} className={kind === k ? "text-brand" : "text-fg-subtle"} aria-hidden="true" />
              <div className="text-sm font-medium text-fg mt-1">{TYPE_LABEL[k]}</div>
              <div className="text-xs text-fg-subtle">{KIND_HINT[k]}</div>
            </button>
          );
        })}
      </div>
      {kind === "card" ? <CardFields vals={vals} setVals={setVals} /> : <FieldGrid kind={kind} vals={vals} setVals={setVals} />}
      <div className="flex items-center gap-2">
        <button type="submit" disabled={busy || (kind === "card" && !cardReady(vals, false))}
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
  const detail = e.type === "login" ? e.username : e.type === "card" ? `•••• ${e.last4} · expires ${e.expiry}`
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
