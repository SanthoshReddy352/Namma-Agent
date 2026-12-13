// Phase 16.7 — automation run history in the web/desktop UI: the status pill and
// "last run" line on routine/watcher rows, the per-automation History drawer, and
// the global Activity view. Live updates come from the "namma-automation-run"
// window event (api.js re-broadcasts the /ws "automation_run" event).

import { useCallback, useEffect, useState } from "react";
import { getAutomationRun, listAutomationRuns, markRunOpened, retryAutomationRun } from "../../api.js";
import Dialog from "../ui/Dialog.jsx";
import DecisionWhy, { decisionHeadline } from "../DecisionWhy.jsx";
import { Section } from "./shared.jsx";

export const STATUS_STYLE = {
  running: { label: "Running", cls: "border-brand/50 text-brand-deep dark:text-night-ink bg-accent-wash" },
  succeeded: { label: "Succeeded", cls: "border-emerald-500/40 text-emerald-700 dark:text-emerald-300 bg-emerald-500/10" },
  failed: { label: "Failed", cls: "border-danger/50 text-danger bg-danger/10" },
  no_output: { label: "No output", cls: "border-warning/50 text-warning bg-warning/10" },
  gated_out: { label: "Filtered out", cls: "border-border text-fg-muted" },
  skipped: { label: "Skipped", cls: "border-border text-fg-subtle" },
  missed: { label: "Missed", cls: "border-warning/50 text-warning" },
  cancelled: { label: "Cancelled", cls: "border-border text-fg-subtle" },
};

export const KIND_LABEL = { routine: "Routine", watcher: "Watcher", reminder: "Reminder", background: "Background task" };
const TRIGGER_LABEL = { schedule: "on schedule", event: "on a change", manual: "run by hand", catch_up: "catch-up after the app was off" };

export function StatusPill({ status, paused }) {
  if (paused) {
    return (
      <span className="text-xs rounded-full border px-2 py-0.5 shrink-0 border-danger/50 text-danger"
            title={paused}>Paused</span>
    );
  }
  if (!status) return <span className="text-xs rounded-full border border-border px-2 py-0.5 text-fg-subtle shrink-0">Never run</span>;
  const st = STATUS_STYLE[status] || { label: status, cls: "border-border text-fg-muted" };
  return <span className={`text-xs rounded-full border px-2 py-0.5 shrink-0 ${st.cls}`}>{st.label}</span>;
}

export function fmtDuration(ms) {
  if (ms == null) return "";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s < 10 ? s.toFixed(1) : Math.round(s)} s`;
  const m = Math.floor(s / 60), r = Math.round(s % 60);
  return r ? `${m} min ${r} s` : `${m} min`;
}

// "08:00" today, "Tue 08:00" this week, "12 Dec 08:00" older/later.
export function fmtWhen(ts, now = Date.now()) {
  if (!ts) return "";
  const d = new Date(ts * 1000), n = new Date(now);
  const hm = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === n.toDateString()) return hm;
  if (Math.abs(now - d.getTime()) < 6 * 86400e3) return `${d.toLocaleDateString([], { weekday: "short" })} ${hm}`;
  return `${d.toLocaleDateString([], { day: "numeric", month: "short" })} ${hm}`;
}

// The run line under a routine/watcher name: "last run 08:00 · 12 s · next Tue 08:00 · 92% ok".
export function runLine(it, now = Date.now()) {
  const parts = [];
  parts.push(it.last_run_at ? `last run ${fmtWhen(it.last_run_at, now)}` : "not run yet");
  if (it.last_run_at && it.last_duration_ms != null) parts.push(fmtDuration(it.last_duration_ms));
  if (it.enabled && it.next_run_at) parts.push(`next ${fmtWhen(it.next_run_at, now)}`);
  if (it.success_rate != null && (it.runs || 0) > 1) parts.push(`${Math.round(it.success_rate * 100)}% ok`);
  return parts.join(" · ");
}

// Re-run `onRun(detail)` on every live run event; returns nothing.
export function useAutomationRunEvents(onRun) {
  useEffect(() => {
    const on = (e) => onRun?.(e.detail || {});
    window.addEventListener("namma-automation-run", on);
    return () => window.removeEventListener("namma-automation-run", on);
  }, [onRun]);
}

// Merge a live event's run into a newest-first list (keeps filters in mind).
export function upsertRun(runs, run, { kind = "", status = "", id = "" } = {}) {
  if (!run?.id) return runs;
  const i = runs.findIndex((r) => r.id === run.id);
  if (i >= 0) {
    const next = [...runs];
    next[i] = { ...next[i], ...run };
    return next;
  }
  if (kind && run.kind !== kind) return runs;
  if (status && run.status !== status) return runs;
  if (id !== "" && id != null && String(run.automation_id) !== String(id)) return runs;
  return [run, ...runs];
}

export function openTranscript(sessionId) {
  if (!sessionId) return;
  window.dispatchEvent(new CustomEvent("namma-open-session", { detail: { sessionId } }));
}

function DeliveryList({ delivery }) {
  if (!Array.isArray(delivery) || !delivery.length) return null;
  return (
    <ul className="flex flex-wrap gap-1.5" aria-label="Delivery">
      {delivery.map((d, i) => (
        <li key={`${d.channel}-${i}`}
            className={`text-xs rounded-md border px-1.5 py-0.5 ${d.ok ? "border-emerald-500/40 text-emerald-700 dark:text-emerald-300" : "border-danger/50 text-danger"}`}
            title={d.error || (d.ok ? "delivered" : "failed")}>
          {d.ok ? "✓" : "✗"} {d.channel}{!d.ok && d.error ? ` — ${d.error}` : ""}
        </li>
      ))}
    </ul>
  );
}

// One run, expandable to its details (reply, tool steps, delivery, gate reason).
export function RunItem({ run, showName = false, onRetried }) {
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const canRetry = run.kind === "routine" || run.kind === "watcher";

  const toggle = async () => {
    const next = !open;
    setOpen(next);
    if (next && !detail) {
      setDetail(await getAutomationRun(run.id));
      markRunOpened(run.id);         // looking at what it found teaches the attention budget
    }
  };
  const retry = async () => {
    setBusy(true); setMsg("");
    const r = await retryAutomationRun(run.id);
    setBusy(false);
    setMsg(r?.ok ? "Ran again — see the newest run." : (r?.detail || "Couldn't run it again."));
    if (r?.ok) onRetried?.(r.run);
  };
  const d = detail || run;
  const tools = (detail?.steps || []).filter((s) => s.kind === "tool");

  return (
    <li className="rounded-xl border border-border">
      <button type="button" onClick={toggle} aria-expanded={open}
              className="w-full text-left px-3.5 py-2.5 flex items-center gap-3 hover:bg-surface-hover rounded-xl">
        <StatusPill status={run.status} />
        <span className="min-w-0 flex-1">
          <span className="block text-sm text-fg truncate">
            {showName && <span className="font-medium">{run.name || `${KIND_LABEL[run.kind] || run.kind} ${run.automation_id}`} · </span>}
            {fmtWhen(run.started_at)}{run.duration_ms != null && run.status !== "missed" ? ` · ${fmtDuration(run.duration_ms)}` : ""}
            {run.trigger && run.trigger !== "schedule" ? ` · ${TRIGGER_LABEL[run.trigger] || run.trigger}` : ""}
          </span>
          <span className="block text-xs text-fg-subtle truncate">
            {run.error || (run.status === "gated_out" && run.gate_reason ? `Gate: ${run.gate_reason}` : "")
              || run.summary || (showName ? KIND_LABEL[run.kind] : "")}
          </span>
        </span>
      </button>
      {open && (
        <div className="px-3.5 pb-3 space-y-2 text-sm" data-testid="run-detail">
          {d.gate_decision && (
            <div className="text-fg-muted">
              Gate: <span className="font-medium">{d.gate_decision}</span>{d.gate_reason ? ` — ${d.gate_reason}` : ""}
            </div>
          )}
          {d.error && <div className="text-danger whitespace-pre-wrap">{d.error}</div>}
          {(detail?.reply || d.summary) && (
            <div className="text-fg whitespace-pre-wrap max-h-48 overflow-y-auto rounded-lg bg-surface-sunken px-2.5 py-2">
              {detail?.reply || d.summary}
            </div>
          )}
          {(detail?.gated || []).length > 0 ? (
            <GatedCalls calls={detail.gated} />
          ) : tools.length > 0 && (
            <div className="text-xs text-fg-muted">Tools: {tools.map((s) => s.name || s.tool).filter(Boolean).join(", ")}</div>
          )}
          <DeliveryList delivery={d.delivery} />
          {(d.tokens_in || d.tokens_out) ? (
            <div className="text-xs text-fg-subtle">
              {(d.tokens_in || 0) + (d.tokens_out || 0)} tokens{d.cost != null ? ` · $${Number(d.cost).toFixed(4)}` : ""}
              {d.tool_steps ? ` · ${d.tool_steps} tool step${d.tool_steps === 1 ? "" : "s"}` : ""}
            </div>
          ) : null}
          <div className="flex gap-2">
            {d.session_id && (
              <button type="button" onClick={() => openTranscript(d.session_id)}
                      className="px-2.5 py-1 rounded-lg border border-border text-sm hover:border-brand/60">
                Open transcript
              </button>
            )}
            {canRetry && (
              <button type="button" onClick={retry} disabled={busy}
                      className="px-2.5 py-1 rounded-lg border border-border text-sm hover:border-brand/60 disabled:opacity-50">
                {busy ? "Running…" : "Retry"}
              </button>
            )}
          </div>
          {msg && <div className="text-xs text-fg-muted">{msg}</div>}
        </div>
      )}
    </li>
  );
}

// Phase 17.7: the run's tool calls with the action gate's decision for each.
function GatedCalls({ calls }) {
  const [open, setOpen] = useState(null);
  return (
    <ul className="text-xs space-y-1" aria-label="Tool calls">
      {calls.map((c) => (
        <li key={c.id}>
          <div className="flex items-center gap-2">
            <span className={`h-1.5 w-1.5 rounded-full ${c.ok ? "bg-emerald-500" : "bg-red-400"}`} />
            <span className="font-mono text-fg-soft">{c.tool}</span>
            {c.decision && <span className="text-fg-subtle">{decisionHeadline(c.decision)}</span>}
            {c.decision && (
              <button type="button" onClick={() => setOpen(open === c.id ? null : c.id)}
                      aria-expanded={open === c.id} className="ml-auto underline text-fg-subtle hover:text-fg">
                {open === c.id ? "Hide" : "Why?"}
              </button>
            )}
          </div>
          {open === c.id && <div className="mt-1"><DecisionWhy decision={c.decision} /></div>}
        </li>
      ))}
    </ul>
  );
}

const PAGE = 25;

// A newest-first, live-updating run list (used by the drawer and Activity).
export function RunList({ kind = "", id = "", status = "", showName = false, emptyText }) {
  const [runs, setRuns] = useState(null);
  const [more, setMore] = useState(false);

  useEffect(() => {
    let live = true;
    setRuns(null);
    listAutomationRuns({ kind, id, status, limit: PAGE }).then((r) => {
      if (!live) return;
      const rows = r?.runs || [];
      setRuns(rows); setMore(rows.length === PAGE);
    });
    return () => { live = false; };
  }, [kind, id, status]);

  const onEvent = useCallback((msg) => {
    setRuns((cur) => (cur ? upsertRun(cur, msg.run, { kind, status, id }) : cur));
  }, [kind, status, id]);
  useAutomationRunEvents(onEvent);

  const loadMore = async () => {
    const r = await listAutomationRuns({ kind, id, status, limit: PAGE, offset: runs.length });
    const rows = r?.runs || [];
    setRuns((cur) => [...cur, ...rows.filter((x) => !cur.some((c) => c.id === x.id))]);
    setMore(rows.length === PAGE);
  };
  const onRetried = (run) => run && setRuns((cur) => upsertRun(cur || [], run));

  if (runs === null) return <div className="text-sm text-fg-subtle">Loading…</div>;
  if (!runs.length) return <div className="text-sm text-fg-muted">{emptyText || "No runs yet."}</div>;
  return (
    <>
      <ul className="space-y-2">
        {runs.map((r) => <RunItem key={r.id} run={r} showName={showName} onRetried={onRetried} />)}
      </ul>
      {more && (
        <button type="button" onClick={loadMore}
                className="mt-2 px-2.5 py-1 rounded-lg border border-border text-sm hover:border-brand/60">
          Show older runs
        </button>
      )}
    </>
  );
}

export function HistoryDrawer({ kind, item, onClose }) {
  return (
    <Dialog open onClose={onClose} size="lg" className="flex flex-col max-h-[85vh]"
            title={`${item.name} — history`}
            description="Every run, newest first. Open one to see what it did, where the result went, and why.">
      <div className="min-h-0 overflow-y-auto px-5 pt-3 pb-5" data-testid="history-body">
        {item.paused_reason && (
          <div className="mb-3 text-sm text-danger">{item.paused_reason}. Turn it back on with its switch when the problem is fixed.</div>
        )}
        <RunList kind={kind} id={item.id}
                 emptyText={kind === "watcher"
                   ? "No alerts yet. Checks where nothing changed aren't listed."
                   : "This routine hasn't run yet."} />
      </div>
      <div className="flex justify-end px-5 pb-4 pt-2 border-t border-border">
        <button type="button" onClick={onClose}
                className="px-3 py-1.5 rounded-lg border border-border text-sm hover:border-brand/60">Close</button>
      </div>
    </Dialog>
  );
}

const KIND_FILTERS = [["", "All"], ["routine", "Routines"], ["watcher", "Watchers"], ["reminder", "Reminders"], ["background", "Background tasks"]];
const STATUS_FILTERS = [["", "Any status"], ["failed", "Failed"], ["succeeded", "Succeeded"], ["no_output", "No output"], ["gated_out", "Filtered out"], ["missed", "Missed"], ["running", "Running"]];

export function ActivityTab() {
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState("");
  const chip = (active) => `px-2.5 py-1 rounded-full border text-sm ${active ? "border-brand/60 bg-accent-wash text-brand-deep dark:text-night-ink" : "border-border text-fg-muted hover:border-brand/40"}`;
  return (
    <Section title="Activity"
             hint="Every automation run — routines, watcher alerts, reminders and background tasks — with whether it worked, how long it took and where the result went. Updates live.">
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Kind">
        {KIND_FILTERS.map(([v, l]) => (
          <button key={v || "all"} type="button" aria-pressed={kind === v} className={chip(kind === v)} onClick={() => setKind(v)}>{l}</button>
        ))}
      </div>
      <label className="flex items-center gap-2 text-sm text-fg-muted">
        Status
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status"
                className="rounded-lg border border-border bg-surface px-2 py-1 text-sm text-fg">
          {STATUS_FILTERS.map(([v, l]) => <option key={v || "any"} value={v}>{l}</option>)}
        </select>
      </label>
      <RunList kind={kind} status={status} showName
               emptyText={kind || status ? "No runs match these filters." : "Nothing has run yet. Routines, watcher alerts, reminders and background tasks show up here."} />
    </Section>
  );
}
