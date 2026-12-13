// Phase 17.7 — "Why was this allowed?": the action gate's record for one tool call
// (outcome, level, matched rule, the user's authorizing quote, taint hits), shown
// on chat tool steps, in Activity's run drawer and in the Security audit trail.

const OUTCOME = {
  allow: { label: "Allowed", tone: "text-success" },
  ask: { label: "Asked you", tone: "text-warning" },
  block: { label: "Blocked", tone: "text-danger" },
};

const LEVEL = {
  auto: "runs without asking",
  only_when_asked: "only when you asked",
  ask: "asks first",
  never: "never — hand to you",
};

/** True when a decision is worth a visible "Why?" link (not a plain default run). */
export function notableDecision(d) {
  if (!d) return false;
  if (d.outcome !== "allow") return true;
  return Boolean(d.quote || (d.taint && d.taint.length) || (d.rule && !d.rule.builtin));
}

export function decisionHeadline(d) {
  if (!d) return "";
  if (d.canary) return "Blocked: security marker in the call";
  if (d.hard_block) return "Blocked: always handed to you";
  if (d.outcome === "ask") {
    if (d.asked && d.approved === true) return "You approved it";
    if (d.asked && d.approved === false) return "You declined it";
    return "Not run: needed your OK";
  }
  return OUTCOME[d.outcome]?.label || d.outcome;
}

export default function DecisionWhy({ decision: d }) {
  if (!d) return null;
  const out = OUTCOME[d.outcome] || { label: d.outcome, tone: "text-fg" };
  const rule = d.rule || null;
  return (
    <div className="rounded-lg border border-border bg-surface-sunken/60 px-2.5 py-2 text-xs space-y-1"
         role="note" aria-label="Why this decision">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
        <span className={`font-medium ${out.tone}`}>{decisionHeadline(d)}</span>
        {d.level && <span className="text-fg-subtle">· level: {LEVEL[d.level] || d.level}</span>}
      </div>
      {d.reason && <div className="text-fg-soft">{d.reason}</div>}
      {d.quote && (
        <div className="text-fg-soft">
          Your words: <q className="italic">{d.quote}</q>
        </div>
      )}
      {(d.taint || []).length > 0 && (
        <div className="text-fg-soft">
          From untrusted content:{" "}
          {d.taint.map((t, i) => (
            <span key={i} className="mr-2">
              <code className="font-mono">{String(t.value)}</code>
              <span className="text-fg-subtle"> ({t.kind}, from {t.source})</span>
            </span>
          ))}
        </div>
      )}
      {rule && (
        <div className="text-fg-subtle">
          Rule: <span className="font-mono">{rule.id}</span>
          {rule.builtin ? " (built-in)" : ""}
          {rule.note && !d.reason?.includes(rule.note) ? ` — ${rule.note}` : ""}
        </div>
      )}
    </div>
  );
}
