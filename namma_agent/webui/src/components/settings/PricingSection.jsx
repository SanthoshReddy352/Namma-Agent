// Settings → Model → Prices (Phase 15.4): the price table behind the cost shown
// under each reply. Claude models have built-in prices (shown read-only); any other
// model gets a row here, in US dollars per million tokens. Optional rupee rate.
import { useEffect, useState } from "react";
import { fetchPricing, savePricing } from "../../api.js";

const FIELDS = [
  ["input", "Input"],
  ["output", "Output"],
  ["cache_read", "Cache read"],
];

const toRows = (custom) =>
  Object.entries(custom || {}).map(([model, p]) => ({
    model,
    input: p.input ?? "", output: p.output ?? "", cache_read: p.cache_read ?? "",
  }));

export function rowsToTable(rows) {
  const out = {};
  for (const r of rows) {
    const name = (r.model || "").trim();
    if (!name) continue;
    const entry = {};
    for (const [k] of FIELDS) {
      if (r[k] !== "" && r[k] != null) entry[k] = Number(r[k]);
    }
    out[name] = entry;
  }
  return out;
}

export default function PricingSection() {
  const [data, setData] = useState(null);
  const [rows, setRows] = useState([]);
  const [rate, setRate] = useState("");
  const [state, setState] = useState("");   // "" | "saving" | "saved" | error text

  useEffect(() => {
    fetchPricing().then((r) => {
      setData(r || { builtin: {}, custom: {} });
      setRows(toRows(r?.custom));
      setRate(r?.inr_per_usd ? String(r.inr_per_usd) : "");
    });
  }, []);

  function setCell(i, key, value) {
    setRows((rs) => rs.map((r, j) => (j === i ? { ...r, [key]: value } : r)));
  }

  async function save() {
    setState("saving");
    const r = await savePricing(rowsToTable(rows), Number(rate || 0));
    if (r?.ok) {
      setRows(toRows(r.custom));
      setState("saved");
      setTimeout(() => setState(""), 1600);
    } else {
      setState(r?.detail || "Couldn't save.");
    }
  }

  if (data === null) return <p className="text-sm text-fg-muted">Loading…</p>;
  const builtin = Object.entries(data.builtin || {});
  const input = "h-8 w-20 rounded-md border border-border bg-surface px-2 text-sm text-fg";
  return (
    <div className="space-y-4">
      <table className="text-sm" aria-label="Your model prices">
        <thead>
          <tr className="text-left text-xs text-fg-subtle">
            <th className="pr-2 font-normal">Model (id or part of it)</th>
            {FIELDS.map(([k, label]) => <th key={k} className="pr-2 font-normal">{label}</th>)}
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <td className="pr-2 py-1">
                <input aria-label="Model" value={r.model} onChange={(e) => setCell(i, "model", e.target.value)}
                       placeholder="gpt-5-mini"
                       className="h-8 w-48 rounded-md border border-border bg-surface px-2 text-sm text-fg" />
              </td>
              {FIELDS.map(([k, label]) => (
                <td key={k} className="pr-2 py-1">
                  <input aria-label={`${label} price`} inputMode="decimal" value={r[k]}
                         onChange={(e) => setCell(i, k, e.target.value)} className={input} />
                </td>
              ))}
              <td className="py-1">
                <button type="button" onClick={() => setRows((rs) => rs.filter((_, j) => j !== i))}
                        aria-label={`Remove ${r.model || "row"}`} className="text-xs text-fg-subtle hover:text-danger">
                  Remove
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button type="button" onClick={() => setRows((rs) => [...rs, { model: "", input: "", output: "", cache_read: "" }])}
              className="text-xs text-accent hover:underline">
        + Add a model price
      </button>
      <label className="flex items-center gap-2 text-sm">
        <span>Also show rupees: ₹ per $1</span>
        <input aria-label="Rupees per US dollar" inputMode="decimal" value={rate}
               onChange={(e) => setRate(e.target.value)} placeholder="off" className={input} />
      </label>
      <div className="flex items-center gap-3">
        <button type="button" onClick={save} disabled={state === "saving"}
                className="h-8 rounded-md bg-accent px-3 text-sm text-accent-fg disabled:opacity-60">
          Save prices
        </button>
        <span role="status" className={`text-xs ${state && state !== "saving" && state !== "saved" ? "text-danger" : "text-fg-subtle"}`}>
          {state === "saving" ? "Saving…" : state === "saved" ? "Saved" : state}
        </span>
      </div>
      <details className="text-xs text-fg-subtle">
        <summary className="cursor-pointer">Built-in prices ({builtin.length})</summary>
        <ul className="mt-2 space-y-0.5">
          {builtin.map(([m, p]) => (
            <li key={m}>{m}: ${p.input} in · ${p.output} out{p.cache_read != null ? ` · $${p.cache_read} cache read` : ""}</li>
          ))}
        </ul>
      </details>
    </div>
  );
}
