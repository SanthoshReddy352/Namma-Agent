// Settings → Spending (Phase 23.3–23.6): the payment ledger, the caps the gate
// enforces in code, card checkout (off by default, per card and per merchant),
// fingerprint approvals on the paired phone, and the actions that can still be
// undone. The agent never holds money, a PIN, a CVC or an OTP (D-5).

import { useEffect, useState } from "react";
import { fetchSpending, fetchUndo, revokeApprovalKey, runUndo, saveSpending, setApprovalMode } from "../../api.js";
import { Section, Toggle, _box, _btnGhost, _pinput } from "./shared.jsx";

const rupees = (n) => `₹${Number(n || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const when = (s) => (s ? new Date(s * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "");
const STATUS = { pending: "not paid yet", authorized: "approved", submitted: "sent to the bank", success: "paid",
                 paid: "paid", failure: "failed", cancelled: "cancelled", unknown: "outcome unknown" };

function AmountRow({ label, hint, value, onSave }) {
  const [v, setV] = useState(String(value ?? 0));
  useEffect(() => setV(String(value ?? 0)), [value]);
  const dirty = Number(v || 0) !== Number(value || 0);
  return (
    <div className="space-y-0.5">
      <label className="flex items-center justify-between gap-3">
        <span className="text-fg-muted">{label}</span>
        <span className="flex items-center gap-2 w-1/2">
          <span className="relative flex-1">
            <span className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle text-sm">₹</span>
            <input aria-label={label} inputMode="decimal" value={v} onChange={(e) => setV(e.target.value.replace(/[^0-9.]/g, ""))}
                   className={`${_pinput} pl-6`} />
          </span>
          <button type="button" disabled={!dirty} onClick={() => onSave(Number(v || 0))} className={`${_btnGhost} text-sm disabled:opacity-40`}>Save</button>
        </span>
      </label>
      {hint && <div className="text-xs text-fg-subtle">{hint}</div>}
    </div>
  );
}

function ListRow({ label, hint, value, onSave, placeholder }) {
  const [v, setV] = useState((value || []).join(", "));
  useEffect(() => setV((value || []).join(", ")), [value]);
  return (
    <div className="space-y-0.5">
      <div className="text-fg-muted text-sm">{label}</div>
      <div className="flex gap-2">
        <input aria-label={label} value={v} placeholder={placeholder} onChange={(e) => setV(e.target.value)} className={_pinput} spellCheck={false} />
        <button type="button" onClick={() => onSave(v)} className={`${_btnGhost} text-sm`}>Save</button>
      </div>
      {hint && <div className="text-xs text-fg-subtle">{hint}</div>}
    </div>
  );
}

export function SpendingTab() {
  const [d, setD] = useState(null);
  const [undo, setUndo] = useState([]);
  const [note, setNote] = useState("");
  const load = () => {
    fetchSpending().then(setD).catch(() => setNote("Couldn't load spending."));
    fetchUndo().then((r) => setUndo(r?.actions || [])).catch(() => null);
  };
  useEffect(load, []);
  if (!d) return <div className="text-sm text-fg-subtle">{note || "Loading…"}</div>;
  const caps = d.caps || {};
  const save = async (patch) => {
    const r = await saveSpending(patch).catch(() => null);
    if (r?.ok) setD(r); else setNote("Couldn't save.");
  };
  const toggleCard = (handle, on) => save({ cards: on ? [...(caps.cards || []), handle] : (caps.cards || []).filter((h) => h !== handle) });
  const ap = d.approvals || {};
  return (
    <div className="space-y-6">
      <p className="text-sm text-fg-subtle">
        The assistant prepares payments; you pay them. A UPI payment is a QR code or Pay link you pay in your own UPI app
        with your PIN. Card checkout, if you turn it on, needs your fingerprint on your phone and the card's security code
        every time. Every cap here is checked in code, before a card is shown and again before anything is paid.
      </p>
      {note && <div className="text-sm text-danger">{note}</div>}

      <Section title={`${rupees(d.month_spent)} this month`} hint={d.left != null ? `${rupees(d.left)} left of your monthly budget.` : "No monthly budget set."}>
        <Toggle label="Payments (off = the assistant can't prepare any payment)" checked={!!caps.payments_on} onChange={(v) => save({ payments_on: v })} />
        <AmountRow label="Monthly budget" hint="0 = no monthly budget" value={caps.monthly} onSave={(v) => save({ monthly: v })} />
        <AmountRow label="Most per payment" hint="0 = no cap (UPI's own limit still applies)" value={caps.per_payment} onSave={(v) => save({ per_payment: v })} />
        <AmountRow label="Always ask above" hint="A bigger payment is confirmed before its card is even made." value={caps.ask_above} onSave={(v) => save({ ask_above: v })} />
      </Section>

      <Section title="Approve on your phone" hint="Sends and payments are confirmed with your fingerprint on your paired phone, signed by a key in its secure hardware. A click on this computer can't approve them.">
        <label className="flex items-center justify-between gap-3">
          <span className="text-fg-muted">Ask for a fingerprint</span>
          <select aria-label="Ask for a fingerprint" value={ap.mode || "risky"} onChange={async (e) => { await setApprovalMode(e.target.value); load(); }}
                  className="w-1/2 rounded-lg border border-border bg-bg px-2 py-1.5">
            <option value="risky">Sends and payments</option>
            <option value="all">Every approval</option>
            <option value="off">Payments only</option>
          </select>
        </label>
        {(ap.keys || []).filter((k) => !k.revoked).map((k) => (
          <div key={k.device_id} className={`${_box} flex items-center justify-between text-sm`}>
            <span>{k.label || "Phone"} <span className="text-fg-subtle">· paired {when(k.created)}</span></span>
            <button type="button" onClick={async () => { await revokeApprovalKey(k.device_id); load(); }} className={`${_btnGhost} text-sm`}>Remove</button>
          </div>
        ))}
        {!ap.has_key && <div className="text-xs text-warning">No phone is paired for approvals yet. Open the app on your phone while it's linked to this assistant (Settings → Devices) and it registers its key.</div>}
      </Section>

      <Section title="Card checkout" hint="Only for sites where a card is the only way to pay. Off by default. The card's number and expiry come from the Vault; its security code is typed by you each time and never stored; the bank's OTP is read by a sealed reader the assistant never sees.">
        <Toggle label="Card checkout" checked={!!caps.card_checkout_on} onChange={(v) => save({ card_checkout_on: v })} />
        {(d.cards || []).length === 0 && <div className="text-xs text-fg-subtle">No cards in the Vault. Add one in Settings → Vault.</div>}
        {(d.cards || []).map((c) => (
          <Toggle key={c.handle} label={`Card ••${c.last4} (${c.expiry}) · ${(c.domains || []).join(", ")}`}
                  checked={(caps.cards || []).includes(c.handle)} onChange={(v) => toggleCard(c.handle, v)} />
        ))}
        <ListRow label="Merchants allowed" placeholder="amazon.in, irctc.co.in" value={caps.card_merchants}
                 hint="Banking, wallet, crypto and trading sites are never allowed." onSave={(v) => save({ card_merchants: v })} />
        <ListRow label="Your bank's OTP senders (optional)" placeholder="HDFCBK, alerts@icicibank.com" value={caps.otp_senders}
                 hint="Otherwise an OTP counts only if it names the card's last four digits." onSave={(v) => save({ otp_senders: v })} />
      </Section>

      <Section title="Undo" hint="Actions the assistant took that can still be taken back.">
        {undo.length === 0 && <div className="text-xs text-fg-subtle">Nothing to undo right now.</div>}
        {undo.map((u) => (
          <div key={u.id} className={`${_box} flex items-center justify-between gap-3 text-sm`}>
            <span className="min-w-0 truncate">{u.label} <span className="text-fg-subtle">· until {when(u.expires)}</span></span>
            <button type="button" onClick={async () => { const r = await runUndo(u.id).catch(() => null); setNote(r?.ok ? "" : (r?.error || r?.message || "Couldn't undo.")); load(); }}
                    className={`${_btnGhost} text-sm shrink-0`}>Undo</button>
          </div>
        ))}
      </Section>

      <Section title="Ledger">
        {(d.ledger || []).length === 0 && <div className="text-xs text-fg-subtle">No payments yet.</div>}
        <ul className="divide-y divide-border">
          {(d.ledger || []).map((r) => (
            <li key={r.id} className="py-2 text-sm flex items-baseline justify-between gap-3">
              <span className="min-w-0">
                <span className="font-medium">{r.currency === "INR" ? rupees(r.amount) : `${r.currency} ${Number(r.amount).toFixed(2)}`}</span>
                {" · "}{r.payee_name || r.payee}
                <span className="block text-xs text-fg-subtle">
                  {when(r.created)} · {r.kind === "card" ? `card ••${r.last4 || ""}` : "UPI"} · {STATUS[r.status] || r.status}
                  {r.order_id ? ` · order ${r.order_id}` : ""}{r.note ? ` · ${r.note}` : ""}
                </span>
              </span>
            </li>
          ))}
        </ul>
      </Section>
    </div>
  );
}
