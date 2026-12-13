import { useEffect, useState } from "react";
import { IconCheck, IconCopy, IconChevronDown, IconCircleCheck, IconCircleX, IconLoader2, IconMessages, IconPlayerStop, IconSitemap } from "@tabler/icons-react";
import { cancelRun } from "../api.js";
import { LEGATUS } from "../roles.js";
import RoleEmblem from "./RoleEmblem.jsx";
import PersonaPortrait from "./PersonaPortrait.jsx";
import Markdown from "./Markdown.jsx";

// Sub-agent runs for the current chat (delegate_task children, nested
// orchestrator children, background tasks). Fed live by `subagent` events.
// Each run opens to show what it was asked and what it is doing (Phase 9):
//   - Persona: the persona the main agent gave it, if any (portrait + name);
//   - Brief: the exact message the sub-agent received (goal + context);
//   - System prompt: everything else it ran under (role, tools, persona
//     manner, skills), so nothing the main agent gave it is hidden;
//   - role, step budget, toolsets and skills;
//   - Steps: a live trail of its tool calls (argument preview + outcome);
//   - Result: its summary, or the error;
//   - Transcript: the sub-agent's own conversation, loaded on demand.
// Active runs can be cancelled (that cancels the whole subtree on the server).
const ACTIVE = new Set(["queued", "running"]);

// Why a run stopped, in words (Phase 15.2).
const EXIT_LABEL = {
  step_limit: "stopped: out of rounds",
  token_budget: "stopped: out of tokens",
  cancelled: "cancelled",
  error: "error",
};

const STATUS_TONE = {
  queued: "bg-border",
  running: "bg-accent animate-pulse",
  completed: "bg-success",
  partial: "bg-warning",
  failed: "bg-danger",
  cancelled: "bg-fg-subtle",
  interrupted: "bg-fg-subtle",
};

export function orderRuns(runs) {
  // Parents first, each followed by its children.
  const byParent = {};
  for (const r of runs) (byParent[r.parent_id || ""] ||= []).push(r);
  const out = [];
  const walk = (pid) => {
    for (const r of (byParent[pid] || []).sort((a, b) => (a.created_at || "").localeCompare(b.created_at || ""))) {
      out.push(r);
      walk(r.id);
    }
  };
  walk("");
  for (const r of runs) if (!out.includes(r)) out.push(r);   // orphans still show
  return out;
}

// The brief as sent; older runs (before the brief was stored) rebuild it.
export function runBrief(r) {
  const m = r.meta || {};
  if (m.prompt) return m.prompt;
  return `GOAL: ${r.goal || ""}${m.context ? `\n\nCONTEXT FROM THE MAIN AGENT:\n${m.context}` : ""}`;
}

export default function RunsPanel({ runs = [], docked = true, showHeader = true, onResume }) {
  const [showAll, setShowAll] = useState(false);
  const [openId, setOpenId] = useState(null);
  if (!runs.length) return null;
  const active = runs.filter((r) => ACTIVE.has(r.status));
  const done = runs.length - active.length;
  const listed = docked ? (showAll ? runs : active) : runs;
  const shown = orderRuns(listed);

  return (
    <div className={docked ? "mb-2 rounded-2xl border border-border bg-surface-raised/85 backdrop-blur-md shadow-soft overflow-hidden" : ""}>
      {(docked || showHeader) && <div className={`flex items-center justify-between gap-2 ${docked ? "px-3.5 py-2" : "pb-2"}`}>
        <span className="inline-flex items-center gap-1.5 text-sm font-medium text-fg-soft">
          <IconSitemap size={15} stroke={1.8} aria-hidden="true" />
          Sub-agents <span className="text-fg-subtle font-normal">· {active.length} active · {done} finished</span>
        </span>
        {docked && done > 0 && (
          <button type="button" onClick={() => setShowAll((o) => !o)} className="text-xs text-fg-subtle hover:text-fg">
            {showAll ? "Hide finished" : "Show all"}
          </button>
        )}
      </div>}
      {shown.length > 0 && (
        <ul className={`${docked ? "max-h-[46vh] px-2 pb-2" : ""} overflow-y-auto space-y-1.5`}>
          {shown.map((r) => (
            <RunCard key={r.id} run={r} open={openId === r.id} onResume={onResume} onToggle={() => setOpenId((id) => (id === r.id ? null : r.id))} />
          ))}
        </ul>
      )}
    </div>
  );
}

function RunCard({ run: r, open, onToggle, onResume }) {
  const [busy, setBusy] = useState(false);
  const meta = r.meta || {};
  const trail = meta.trail || [];
  const live = ACTIVE.has(r.status);
  async function cancel(e) {
    e.stopPropagation();
    setBusy(true);
    await cancelRun(r.id);
    setBusy(false);
  }
  return (
    <li className={`rounded-xl border border-border bg-surface ${r.depth > 1 ? "ml-4" : ""}`} data-run={r.id}>
      <div className="flex items-start gap-2 px-3 py-2">
        <button type="button" onClick={onToggle} aria-expanded={open} aria-label={`${open ? "Hide" : "Show"} details for ${r.name || r.goal}`}
                className="min-w-0 flex-1 flex items-start gap-2 text-left">
          {meta.persona
            ? <span className="relative shrink-0 mt-0.5" data-run-persona={meta.persona.id}>
                <PersonaPortrait persona={meta.persona} size={22} title={`Persona: ${meta.persona.name}${meta.persona.title ? `, ${meta.persona.title}` : ""}`} />
                <span className={`absolute -right-0.5 -bottom-0.5 h-2 w-2 rounded-full ring-2 ring-surface ${STATUS_TONE[r.status] || "bg-border"}`} aria-hidden="true" />
              </span>
            : <span className={`mt-[7px] h-2 w-2 rounded-full shrink-0 ${STATUS_TONE[r.status] || "bg-border"}`} aria-hidden="true" />}
          <span className="min-w-0 flex-1">
            <span className="flex items-center gap-1.5 text-sm font-medium text-fg min-w-0" title={r.goal}>
              {r.kind !== "background" && (
                <span className="inline-flex items-center gap-1 shrink-0 text-2xs font-semibold uppercase tracking-wider text-accent"
                      title={LEGATUS.description} data-role="legatus">
                  <RoleEmblem role={LEGATUS.emblem} size={13} />{LEGATUS.role}
                </span>
              )}
              <span className="truncate">{r.kind === "background" ? "Background: " : ""}{r.name || r.goal}</span>
            </span>
            <span className="block text-xs text-fg-subtle truncate">
              {meta.persona ? `${meta.persona.name} · ` : ""}{r.status}
              {r.role === "orchestrator" ? " · orchestrator" : ""}
              {/* rounds = model calls, against the round limit; tool calls are counted apart */}
              {meta.stats?.rounds && meta.step_limit ? ` · ${meta.stats.rounds} / ${meta.step_limit} rounds`
                : meta.step_limit ? ` · up to ${meta.step_limit} rounds` : ""}
              {r.steps ? ` · ${r.steps} tool call${r.steps === 1 ? "" : "s"}` : ""}
              {meta.stats?.tokens ? ` · ${fmtTok(meta.stats.tokens)} tokens` : ""}
              {meta.stats?.seconds != null && !live ? ` · ${fmtSecs(meta.stats.seconds)}` : ""}
              {r.current_tool ? ` · running ${r.current_tool}` : ""}
              {r.exit_reason && r.exit_reason !== "completed" && !live ? ` · ${EXIT_LABEL[r.exit_reason] || r.exit_reason}` : ""}
              {meta.resumed_from ? " · resumed" : ""}
            </span>
          </span>
          <IconChevronDown size={15} stroke={1.8} aria-hidden="true" className={`mt-1 shrink-0 text-fg-subtle transition-transform ${open ? "rotate-180" : ""}`} />
        </button>
        {live && (
          <button type="button" onClick={cancel} disabled={busy} aria-label={`Cancel sub-agent ${r.name || r.goal}`} title="Cancel"
                  className="shrink-0 grid place-items-center h-6 w-6 rounded-md text-fg-muted hover:text-danger hover:bg-surface-hover disabled:opacity-50">
            <IconPlayerStop size={14} stroke={1.8} aria-hidden="true" />
          </button>
        )}
      </div>
      {open && (
        <div className="border-t border-border px-3 py-2.5 space-y-3 text-sm">
          {meta.persona && (
            <Section label="Persona">
              <p className="text-xs text-fg-soft">
                Imperator gave this sub-agent the persona <b>{meta.persona.name}</b>
                {meta.persona.title ? ` (${meta.persona.title})` : ""}: it worked and reported in that manner.
              </p>
            </Section>
          )}
          <Section label="Brief">
            <pre className="whitespace-pre-wrap break-words font-mono text-xs text-fg-soft bg-bg/60 rounded-md p-2 max-h-48 overflow-y-auto">{runBrief(r)}</pre>
          </Section>
          {meta.system_prompt && <SystemPrompt text={meta.system_prompt} />}
          {((meta.toolsets || []).length > 0 || (meta.skills || []).length > 0) && (
            <div className="flex flex-wrap gap-1">
              {(meta.toolsets || []).map((t) => <Chip key={`t-${t}`}>{t}</Chip>)}
              {(meta.skills || []).map((s) => <Chip key={`s-${s}`} tone="accent">skill: {s}</Chip>)}
            </div>
          )}
          <Section label={`Steps${trail.length ? ` (${trail.length})` : ""}`}>
            {trail.length ? (
              <ol className="space-y-1">
                {trail.map((s, i) => (
                  <li key={i} className="flex items-start gap-1.5 text-xs">
                    {s.status === "running" ? <IconLoader2 size={13} className="mt-0.5 shrink-0 text-accent animate-spin" aria-hidden="true" />
                      : s.status === "error" ? <IconCircleX size={13} className="mt-0.5 shrink-0 text-danger" aria-hidden="true" />
                      : <IconCircleCheck size={13} className="mt-0.5 shrink-0 text-success" aria-hidden="true" />}
                    <span className="min-w-0">
                      <span className="font-mono text-fg">{s.tool}</span>
                      {s.args && s.args !== "{}" && <span className="text-fg-subtle"> {s.args}</span>}
                      {s.result && <span className="block text-fg-muted truncate" title={s.result}>→ {s.result}</span>}
                    </span>
                  </li>
                ))}
              </ol>
            ) : (r.tools_used || []).length ? (
              <p className="text-xs text-fg-muted">Used: {(r.tools_used || []).join(", ")}</p>
            ) : <p className="text-xs text-fg-subtle">{live ? "Thinking…" : "No tool calls."}</p>}
          </Section>
          {r.error && (
            <Section label="Error">
              <p className="whitespace-pre-wrap break-words text-xs text-danger max-h-48 overflow-y-auto">{r.error}</p>
            </Section>
          )}
          {r.summary && !r.error && (
            <Section label="Result">
              {/* Rendered like a chat reply: headings, tables, links, code. */}
              <div className="run-result text-sm max-h-[60vh] overflow-y-auto rounded-md bg-bg/40 px-2.5 py-2" data-testid="run-result">
                <Markdown>{r.summary}</Markdown>
              </div>
              <RunFooter run={r} onResume={onResume} />
            </Section>
          )}
          {r.child_session_id && <Transcript sessionId={r.child_session_id} live={live} />}
        </div>
      )}
    </li>
  );
}

// The complete system prompt the sub-agent ran under, folded by default.
function SystemPrompt({ text }) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
              className="text-2xs font-semibold uppercase tracking-wider text-fg-subtle hover:text-fg inline-flex items-center gap-1">
        <IconChevronDown size={12} className={`transition-transform ${open ? "rotate-180" : ""}`} aria-hidden="true" />
        System prompt
      </button>
      {open && (
        <pre data-testid="run-system-prompt"
             className="mt-1 whitespace-pre-wrap break-words font-mono text-xs text-fg-soft bg-bg/60 rounded-md p-2 max-h-64 overflow-y-auto">{text}</pre>
      )}
    </div>
  );
}

function Transcript({ sessionId, live }) {
  const [open, setOpen] = useState(false);
  const [turns, setTurns] = useState(null);
  useEffect(() => {
    if (!open) return;
    let alive = true;
    const load = () => fetch(`/api/sessions/${encodeURIComponent(sessionId)}`)
      .then((r) => (r.ok ? r.json() : null)).then((d) => alive && setTurns(d?.turns || [])).catch(() => alive && setTurns([]));
    load();
    const t = live ? setInterval(load, 3000) : null;
    return () => { alive = false; if (t) clearInterval(t); };
  }, [open, sessionId, live]);
  return (
    <div>
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
              className="inline-flex items-center gap-1.5 text-xs text-accent hover:underline">
        <IconMessages size={13} stroke={1.8} aria-hidden="true" />{open ? "Hide transcript" : "Show the sub-agent's transcript"}
      </button>
      {open && (
        <div className="mt-2 space-y-1.5 max-h-72 overflow-y-auto rounded-md bg-bg/60 p-2">
          {turns === null ? <p className="text-xs text-fg-subtle">Loading…</p>
            : turns.length === 0 ? <p className="text-xs text-fg-subtle">Nothing yet.</p>
            : turns.map((t, i) => (
              <div key={i} className="text-xs">
                <span className="font-semibold text-fg-muted uppercase tracking-wide text-2xs">{t.role}</span>
                {t.role === "assistant"
                  ? <div className="text-sm"><Markdown>{String(t.content || "")}</Markdown></div>
                  : <p className="whitespace-pre-wrap break-words text-fg-soft">{String(t.content || "").slice(0, 4000)}</p>}
              </div>
            ))}
        </div>
      )}
    </div>
  );
}

export const fmtTok = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}K` : String(n || 0));
export const fmtSecs = (s) => (s >= 60 ? `${Math.floor(s / 60)}m ${Math.round(s % 60)}s` : `${Number(s).toFixed(s < 10 ? 1 : 0)}s`);

// The run's footer, like a chat reply's: copy the report, time to first
// token, tokens (with cache reads), wall time, and the budget it ran under.
export function RunFooter({ run: r, onResume }) {
  const [copied, setCopied] = useState(false);
  const st = (r.meta || {}).stats || {};
  const limit = (r.meta || {}).step_limit;
  async function copy() {
    try { await navigator.clipboard.writeText(r.summary || ""); setCopied(true); setTimeout(() => setCopied(false), 1500); }
    catch { /* clipboard blocked */ }
  }
  const bits = [];
  if (st.ttft != null) bits.push(`${Number(st.ttft).toFixed(1)}s to first token`);
  if (st.tokens) bits.push(`${fmtTok(st.tokens)} tokens${st.cached ? ` (${fmtTok(st.cached)} cached)` : ""}`);
  if (typeof st.cost === "number") bits.push(st.cost < 0.01 ? `$${st.cost.toFixed(4)}` : `$${st.cost.toFixed(3)}`);
  if (st.seconds != null) bits.push(fmtSecs(st.seconds));
  const budget = [st.max_tokens ? `${fmtTok(st.max_tokens)} tokens` : "", limit ? `${limit} rounds` : ""].filter(Boolean).join(" · ");
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-2xs text-fg-subtle" data-testid="run-footer">
      <button type="button" onClick={copy} aria-label="Copy the sub-agent's report"
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 hover:text-fg hover:bg-surface-hover">
        {copied ? <IconCheck size={12} aria-hidden="true" /> : <IconCopy size={12} aria-hidden="true" />}{copied ? "Copied" : "Copy"}
      </button>
      {bits.length > 0 && <span>{bits.join(" · ")}</span>}
      {budget && <span>· budget {budget}</span>}
      {r.status === "partial" && onResume && (
        <button type="button" onClick={() => onResume(r)} data-testid="run-resume"
                aria-label={`Resume sub-agent ${r.name || r.goal}`}
                className="ml-auto rounded-md border border-border px-2 py-0.5 text-2xs text-fg hover:bg-surface-hover">
          Resume
        </button>
      )}
    </div>
  );
}

const Section = ({ label, children }) => (
  <div>
    <div className="text-2xs font-semibold uppercase tracking-wider text-fg-subtle mb-1">{label}</div>
    {children}
  </div>
);
const Chip = ({ children, tone }) => (
  <span className={`text-2xs px-1.5 py-0.5 rounded-md border ${tone === "accent" ? "border-accent/40 text-accent" : "border-border text-fg-muted"}`}>{children}</span>
);
