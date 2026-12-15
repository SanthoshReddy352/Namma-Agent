// Phase 23.3: a UPI payment the agent prepared (```payment {json}```). Nothing is
// paid here: the user scans the QR with any UPI app (or taps Pay on a phone) and
// pays there with their own PIN. The agent never holds money or the PIN (D-5).

import { useMemo, useState } from "react";
import qrcode from "qrcode-generator";
import { IconCircleCheck, IconCurrencyRupee, IconX } from "@tabler/icons-react";
import { paymentResult } from "../api.js";

const money = (n) => Number(n || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function Qr({ text }) {
  const src = useMemo(() => {
    try {
      const qr = qrcode(0, "M");
      qr.addData(text);
      qr.make();
      return `data:image/svg+xml;utf8,${encodeURIComponent(qr.createSvgTag({ cellSize: 4, margin: 2, scalable: true }))}`;
    } catch {
      return "";
    }
  }, [text]);
  if (!src) return null;
  return <img src={src} alt="UPI payment QR code" width={168} height={168} className="rounded-lg bg-white p-1.5" style={{ imageRendering: "pixelated" }} />;
}

export default function PaymentCard({ source }) {
  const card = useMemo(() => { try { return JSON.parse(source); } catch { return null; } }, [source]);
  const [state, setState] = useState("");
  if (!card || !String(card.uri || "").startsWith("upi://pay?")) {
    return <div className="my-2 text-sm text-fg-subtle">A payment card couldn't be shown.</div>;
  }
  const phone = typeof navigator !== "undefined" && /Android|iPhone|iPad/i.test(navigator.userAgent || "");
  const mark = async (status) => {
    const r = await paymentResult(card.id, { status }).catch(() => null);
    setState(r?.ok ? status : "error");
  };
  return (
    <div className="my-2 rounded-2xl border border-border bg-surface p-4 max-w-md" role="group" aria-label={`UPI payment of ₹${money(card.amount)} to ${card.payee}`}>
      <div className="text-xs uppercase tracking-wide text-fg-subtle flex items-center gap-1"><IconCurrencyRupee size={13} aria-hidden="true" />UPI payment</div>
      <div className="mt-1 text-2xl font-semibold text-fg">₹{money(card.amount)}</div>
      <div className="text-sm text-fg">to {card.payee} <span className="text-fg-subtle">{card.vpa}</span></div>
      {card.note && <div className="text-sm text-fg-muted mt-0.5">“{card.note}”</div>}
      <div className="mt-3 flex flex-wrap items-center gap-4">
        <Qr text={card.uri} />
        <div className="text-xs text-fg-subtle max-w-[14rem] space-y-2">
          <p>Scan with any UPI app and pay there with your UPI PIN. The assistant never sees your PIN and can't pay for you.</p>
          {phone && <a href={card.uri} className="inline-block px-3 py-1.5 rounded-md bg-brand text-white text-sm font-medium">Pay ₹{money(card.amount)}</a>}
        </div>
      </div>
      <div className="mt-3 flex flex-wrap gap-2 text-sm">
        {state === "paid" ? <span className="text-success flex items-center gap-1"><IconCircleCheck size={15} aria-hidden="true" />Marked as paid</span>
          : state === "cancelled" ? <span className="text-fg-subtle flex items-center gap-1"><IconX size={15} aria-hidden="true" />Marked as not paid</span>
          : <>
              <button type="button" onClick={() => mark("paid")} className="px-2.5 py-1 rounded-md border border-border hover:bg-surface-hover">I paid it</button>
              <button type="button" onClick={() => mark("cancelled")} className="px-2.5 py-1 rounded-md text-fg-soft hover:bg-surface-hover">Didn't pay</button>
            </>}
        {state === "error" && <span className="text-danger">Couldn't update the ledger.</span>}
      </div>
    </div>
  );
}
