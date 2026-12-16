import { useEffect, useRef, useState } from "react";
import { copyText } from "../clipboard.js";
import DecisionWhy, { notableDecision } from "./DecisionWhy.jsx";
import { IconActivity, IconAlertTriangle, IconArrowBackUp, IconCheck, IconChevronDown, IconCircleCheck, IconCircleX, IconCreditCard, IconDeviceMobile, IconFingerprint, IconLoader2, IconLock, IconMessage, IconSparkles, IconX } from "@tabler/icons-react";
import { runUndo } from "../api.js";
import CodeBoxes from "./CodeBoxes.jsx";

// ── Friendly tool labels (Hermes-style: "Searched …", "Ran …", "Opened …") ──────
// Map a tool name + its args to a short human phrase. Unknown tools fall back to a
// humanized name. The detail (query / path / command) is pulled from common arg keys.
const VERBS = {
  web_search: "Searched the web", search_google: "Searched Google",
  web_extract: "Read a page", web_crawl: "Crawled the web", read_document: "Read a document",
  open_browser_url: "Opened a link", open_app: "Opened an app", list_open_apps: "Listed open apps",
  run_shell: "Ran a command",
  read_file: "Read a file", write_file: "Wrote a file", list_dir: "Listed a folder",
  move_path: "Moved a file", copy_path: "Copied a file", delete_path: "Deleted a file",
  make_dir: "Created a folder", find_files: "Searched files", organize_dir: "Organized a folder",
  take_screenshot: "Captured a screenshot", read_text_from_image: "Read text from an image",
  get_weather: "Checked the weather", get_news: "Fetched the news",
  send_notification: "Sent a message",
  gmail_list: "Checked Gmail", gmail_read: "Read an email", gmail_send: "Sent an email",
  calendar_agenda: "Checked the calendar", calendar_create_event: "Created an event",
  recall_facts: "Recalled memory", remember_fact: "Saved a memory", read_memory: "Read memory",
  recall_sessions: "Searched past chats",
  // Engram — the native memory engine.
  memory_search: "Searched memory", memory_save: "Saved to memory",
  memory_forget: "Forgot a memory", search_conversations: "Searched past chats",
  // Tool search (deferred tools).
  tool_search: "Searched tools", tool_describe: "Looked up tool", tool_call: "Ran tool",
  use_skill: "Used a skill", list_skills: "Listed skills",
  delegate_task: "Delegated to sub-agents", background_task: "Started a background task",
  check_background_task: "Checked a background task", cancel_background_task: "Cancelled a background task",
  add_task: "Added a task", list_tasks: "Listed tasks", complete_task: "Completed a task",
  add_reminder: "Set a reminder", list_reminders: "Listed reminders",
  render_diagram: "Drew a diagram", render_simulation: "Built a simulation",
  ping_host: "Pinged a host", public_ip: "Checked the public IP",
  update_todos: "Updated the todo plan",
};
const DETAIL_KEYS = ["query", "q", "url", "path", "file_path", "command", "cmd",
                     "pattern", "name", "place", "location", "topic", "to", "title"];

function humanize(name = "") {
  return name.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function toolLabel(tool, args = {}) {
  const verb = VERBS[tool] || humanize(tool);
  let detail = "";
  for (const k of DETAIL_KEYS) {
    const v = args && args[k];
    if (typeof v === "string" && v.trim()) { detail = v.trim(); break; }
  }
  if (detail.length > 60) detail = detail.slice(0, 59) + "…";
  return detail ? `${verb} — ${detail}` : verb;
}

// The same phrase as a request, for things that haven't happened yet: the approval
// card said "Needs your approval to run Deleted a file" (seen recording the 2.4 demo).
const BASE_VERBS = {
  Ran: "run", Deleted: "delete", Wrote: "write", Moved: "move", Copied: "copy",
  Created: "create", Sent: "send", Opened: "open", Organized: "organize", Saved: "save",
  Forgot: "forget", Started: "start", Cancelled: "cancel", Set: "set", Completed: "complete",
  Added: "add", Read: "read", Searched: "search", Listed: "list", Captured: "capture",
  Checked: "check", Fetched: "fetch", Recalled: "recall", Looked: "look", Used: "use",
  Delegated: "delegate", Drew: "draw", Built: "build", Pinged: "ping", Updated: "update",
  Crawled: "crawl",
};

export function toolAction(tool, args = {}) {
  const label = toolLabel(tool, args);
  const [first, ...rest] = label.split(" ");
  const base = BASE_VERBS[first];
  return base ? [base, ...rest].join(" ") : `run ${label}`;
}

// Status icon — the same visual language as the TodoPanel: spinning ring while a
// step runs, green check when it succeeded, red cross when it failed.
export function StatusIcon({ state, size = 14 }) {
  if (state === "running") {
    return (
      <IconLoader2 size={size} stroke={2.4} className="text-brand animate-spin" style={{ animationDuration: "1.2s" }} aria-hidden="true" />
    );
  }
  if (state === "ok") {
    return (
      <IconCircleCheck size={size} stroke={2.2} className="text-emerald-500" aria-hidden="true" />
    );
  }
  if (state === "fail") {
    return (
      <IconCircleX size={size} stroke={2.2} className="text-red-500" aria-hidden="true" />
    );
  }
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
         className="text-fg-subtle">
      <circle cx="12" cy="12" r="9" />
    </svg>
  );
}

const SparkIcon = ({ size = 12 }) => (
  <IconSparkles size={size} stroke={1.8} aria-hidden="true" />
);

// Streamed model reasoning — an inset "Thinking" panel, capped at a safety height
// (it can run long) with internal scroll, so it never swallows the screen.
function ThinkingBlock({ text }) {
  return (
    <li className="rounded-xl bg-surface-hover border-l-2 border-brand/50 px-3 py-2">
      <div className="flex items-center gap-1.5 text-2xs uppercase tracking-wider font-medium text-brand-deep dark:text-brand mb-1">
        <SparkIcon />
        Thinking
      </div>
      <div className="max-h-[160px] overflow-y-auto text-sm text-fg-muted whitespace-pre-wrap leading-relaxed">
        {text}
      </div>
    </li>
  );
}

// Mini terminal — a shell step rendered as a collapsible terminal panel: the command
// as the header line, merged stdout/stderr in a dark monospace body. Auto-opens and
// follows the tail while the command streams; the user can pin it open/closed.
function TerminalBlock({ item }) {
  const [userOpen, setUserOpen] = useState(null); // null = auto (open while running)
  const running = item.state === "running";
  const open = userOpen === null ? running : userOpen;
  const cmd = (item.args && (item.args.command || item.args.cmd)) || "";
  const out = item.output || "";
  const declined = item.state === "fail" && item.summary === "declined";
  const bodyRef = useRef(null);
  useEffect(() => {
    // Follow the live tail (like a real terminal) while output streams in.
    if (running && bodyRef.current) bodyRef.current.scrollTop = bodyRef.current.scrollHeight;
  }, [out, running]);
  return (
    <li className="rounded-xl overflow-hidden border border-border bg-zinc-900">
      <button type="button" onClick={() => setUserOpen(!open)}
              title={open ? "Collapse the terminal output" : "Show the terminal output"}
              className="w-full flex items-center gap-2 px-3 py-2 text-left hover:bg-zinc-800 transition">
        <span className="shrink-0"><StatusIcon state={item.state} /></span>
        <code className="min-w-0 flex-1 truncate font-mono text-sm text-zinc-100">
          <span className="text-emerald-400 select-none">$ </span>{cmd}
        </code>
        {declined && (
          <span className="shrink-0 text-2xs font-medium text-amber-400">declined</span>
        )}
        <Chevron open={open} />
      </button>
      {open && (out || running) && (
        <pre ref={bodyRef}
             className="max-h-[240px] overflow-y-auto px-3 pb-2.5 pt-1 border-t border-zinc-700/60 font-mono text-xs leading-relaxed text-zinc-300 whitespace-pre-wrap break-words">
          {out || (running ? "…" : "")}
        </pre>
      )}
    </li>
  );
}

// Inline tool-approval prompt (Hermes-style): shows what the assistant wants to run,
// right where it happens in the activity stream, with Approve / Deny actions. Used
// only in the LIVE timeline — persisted activity records the outcome as a tool step.
// Phase 23.6 dry run: the form a click is about to submit, or the checkout the
// card is about to pay (amount read from the page in code).
export function ApprovalPreview({ preview }) {
  if (!preview) return null;
  if (preview.kind === "checkout") {
    const cur = preview.page_currency || preview.currency;
    const amt = typeof preview.page_amount === "number" ? preview.page_amount : preview.amount;
    return (
      <div className="mt-1.5 rounded-lg border border-border bg-surface px-2.5 py-2 text-sm space-y-0.5" aria-label="What will be paid">
        <div className="font-medium text-fg">{cur} {Number(amt).toFixed(2)} <span className="text-fg-subtle font-normal">at {preview.page_site || preview.merchant}</span></div>
        {preview.card_label && <div className="text-xs text-fg-subtle">with {preview.card_label}</div>}
        {(preview.items || []).length > 0 && <div className="text-xs text-fg-muted">{preview.items.join(" · ")}</div>}
        {preview.recurring && <div className="text-xs text-warning">A recurring charge</div>}
        {preview.warning && <div className="text-xs text-danger font-medium">⚠ {preview.warning}</div>}
      </div>
    );
  }
  if (preview.kind === "form") {
    return (
      <div className="mt-1.5 rounded-lg border border-border bg-surface px-2.5 py-2 text-xs" aria-label="The form about to be submitted">
        <div className="text-fg-subtle mb-1">This is the form I'm about to submit{preview.button ? ` (“${preview.button}”)` : ""}:</div>
        <table className="w-full"><tbody>
          {(preview.fields || []).map((f, i) => (
            <tr key={i} className="align-top">
              <td className="pr-3 py-0.5 text-fg-subtle whitespace-nowrap">{f.label || "—"}</td>
              <td className="py-0.5 text-fg break-all">{f.value || <span className="text-fg-subtle">(empty)</span>}</td>
            </tr>
          ))}
        </tbody></table>
        {preview.action && <div className="mt-1 text-fg-subtle break-all">{preview.method} → {preview.action}</div>}
      </div>
    );
  }
  if (preview.kind === "target") {
    // The element a click by ref lands on, with the item it belongs to.
    return (
      <div className="mt-1.5 rounded-lg border border-border bg-surface px-2.5 py-2 text-xs" aria-label="What I'm about to click">
        <div className="text-fg break-all">{preview.text}</div>
      </div>
    );
  }
  if (preview.kind === "desktop") {
    // Phase 24.6: one click or keystroke in another app's window.
    return (
      <div className="mt-1.5 rounded-lg border border-border bg-surface px-2.5 py-2 text-xs" aria-label="What I'm about to do on this computer">
        <div className="text-fg-subtle mb-0.5">On this computer{preview.window ? `, in “${preview.window}”` : ""}:</div>
        <div className="text-fg break-all">{preview.text}</div>
      </div>
    );
  }
  if (preview.kind === "order") {
    // Phase 24.7: an open-network order: what, from whom, how much, where, how it's paid.
    return (
      <div className="mt-1.5 rounded-lg border border-border bg-surface px-2.5 py-2 text-xs" aria-label="The order I'm about to place">
        <div className="text-fg-subtle mb-0.5">Order on the open network:</div>
        <div className="text-fg">{preview.text}</div>
      </div>
    );
  }
  return null;
}

// Phase 23.4, Nod-style: one card for a card checkout — what is paid, where, with which
// card, and the card's security code — then the fingerprint on the phone. The code goes
// to the agent only while this card waits, and reaches the page only after the fingerprint.
function CheckoutApproval({ item, onApprove }) {
  const p = item.preview || {};
  const [len, setLen] = useState(3);
  const [cvc, setCvc] = useState("");
  const [sent, setSent] = useState(false);
  const cur = p.page_currency || p.currency || "INR";
  const amt = typeof p.page_amount === "number" ? p.page_amount : p.amount;
  const money = cur === "INR" ? `₹${Number(amt || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : `${cur} ${Number(amt || 0).toFixed(2)}`;
  const change = (v) => {
    setCvc(v);
    if (v.length === len) { onApprove?.(item.id, null, "secret", v); setSent(true); }
    else if (sent) { onApprove?.(item.id, null, "secret", ""); setSent(false); }
  };
  return (
    <li className="rounded-2xl border border-border bg-surface overflow-hidden max-w-md" aria-label="Approve this card payment">
      <div className="bg-gradient-to-br from-brand to-brand-deep text-white px-4 py-3.5">
        <div className="text-xs opacity-80">You pay</div>
        <div className="text-2xl font-semibold tracking-tight">{money}</div>
        <div className="text-sm">at {p.page_site || p.merchant}</div>
        {(p.items || []).length > 0 && <div className="text-xs opacity-85 mt-0.5 truncate">{p.items.join(" · ")}</div>}
        <div className="mt-2 flex items-center gap-1.5 text-sm font-mono"><IconCreditCard size={15} aria-hidden="true" /> {p.card_label ? p.card_label.replace("card ", "•••• ") : "card"}</div>
      </div>
      <div className="px-4 py-3 space-y-2.5">
        {p.warning && <div className="text-sm text-danger font-medium">⚠ {p.warning}</div>}
        {p.recurring && <div className="text-xs text-warning">A recurring charge</div>}
        {!p.warning && (
          <>
            <div className="flex items-center justify-between">
              <div className="text-sm font-medium text-fg">Security code</div>
              <button type="button" className="text-xs text-brand hover:underline"
                      onClick={() => { setLen(len === 3 ? 4 : 3); change(""); }}>
                {len === 3 ? "My card has 4 digits" : "My card has 3 digits"}
              </button>
            </div>
            <CodeBoxes value={cvc} onChange={change} length={len} label="Card security code" secret />
            <div className="text-xs text-fg-subtle flex items-center gap-1"><IconLock size={12} aria-hidden="true" /> Used once for this payment, never saved.</div>
          </>
        )}
        <div className={`rounded-xl px-3 py-2 text-sm flex items-start gap-2 ${cvc.length === len ? "bg-accent-wash text-fg" : "bg-surface-sunken text-fg-muted"}`} aria-live="polite">
          <IconFingerprint size={18} className="mt-0.5 shrink-0 text-brand" aria-hidden="true" />
          <span>{cvc.length === len || p.warning
            ? <>Now approve with your fingerprint on your phone. <IconDeviceMobile size={13} className="inline" aria-hidden="true" /></>
            : "Type the code, then approve with your fingerprint on your phone."}</span>
        </div>
        <button onClick={() => onApprove?.(item.id, false, "once")}
                className="px-3 py-1 rounded-md text-fg-soft border border-border hover:bg-surface-hover text-sm">
          Deny
        </button>
      </div>
    </li>
  );
}

const CHECKOUT_STEPS = [
  ["approve", "Approved with your fingerprint"], ["fill", "Card details filled in"], ["cvc", "Security code entered"],
  ["pay", "Payment sent"], ["bank", "Bank's one-time code"], ["confirm", "Order confirmed"],
];

// Phase 23.4: where a card checkout is, step by step (the same list the phone shows).
function CheckoutSteps({ item }) {
  const stoppedAt = item.step === "stopped" || item.step === "unconfirmed";
  const at = item.step === "done" ? CHECKOUT_STEPS.length
    : Math.max(1, CHECKOUT_STEPS.findIndex(([k]) => k === (item.reached || item.step)));
  return (
    <li className="rounded-2xl border border-border bg-surface px-4 py-3 max-w-md" aria-label="Card checkout progress">
      <div className="text-sm font-medium text-fg mb-2">Card checkout at {item.merchant}</div>
      <ol className="space-y-1.5">
        {CHECKOUT_STEPS.map(([k, label], i) => {
          const done = i < at;
          const now = i === at && !stoppedAt;
          const failed = i === at && stoppedAt;
          return (
            <li key={k} className="flex items-center gap-2.5 text-sm">
              <span className={`w-6 h-6 rounded-full flex items-center justify-center shrink-0 ${done ? "bg-success/15 text-success" : failed ? "bg-danger/15 text-danger" : now ? "bg-accent-wash text-brand" : "bg-surface-sunken text-fg-subtle"}`}>
                {done ? <IconCheck size={14} aria-hidden="true" /> : failed ? <IconX size={14} aria-hidden="true" /> : now ? <IconLoader2 size={14} className="animate-spin" aria-hidden="true" /> : <span className="text-2xs">{i + 1}</span>}
              </span>
              <span className={done || now || failed ? "text-fg" : "text-fg-subtle"}>{label}</span>
            </li>
          );
        })}
      </ol>
      {item.text && (
        <div className={`mt-2.5 text-sm rounded-xl px-3 py-2 ${item.step === "bank" ? "bg-warning/10 text-fg" : item.step === "done" ? "text-success font-medium" : stoppedAt ? "text-danger" : "text-fg-muted"}`}>
          {item.step === "stopped" && <IconX size={14} className="inline mr-1" aria-hidden="true" />}
          {item.text}
        </div>
      )}
    </li>
  );
}

function ApprovalCard({ item, onApprove }) {
  const [open, setOpen] = useState(false);
  const hasArgs = item.args && Object.keys(item.args).length > 0;
  if (item.signed && item.needsCvc) return <CheckoutApproval item={item} onApprove={onApprove} />;
  if (item.signed) {
    // Phase 23.1: sends and payments are approved with a fingerprint on the paired
    // phone — a click here can't do it. Deny still works from anywhere.
    return (
      <li className="rounded-xl border border-brand/40 bg-accent-wash px-3 py-2.5" aria-live="polite">
        <div className="flex items-start gap-2">
          <IconFingerprint size={16} stroke={1.8} className="mt-0.5 shrink-0 text-brand" aria-hidden="true" />
          <div className="min-w-0 flex-1">
            <div className="text-sm text-fg">
              Approve on your phone to <span className="font-medium">{toolAction(item.tool, item.args)}</span>.
            </div>
            <div className="mt-0.5 text-xs text-fg-subtle flex items-center gap-1">
              <IconDeviceMobile size={13} aria-hidden="true" /> Open the app on your phone and confirm with your fingerprint.
            </div>
            {item.reason && <div className="mt-0.5 text-xs text-fg-subtle">{item.reason}</div>}
            <ApprovalPreview preview={item.preview} />
            <div className="flex flex-wrap gap-2 mt-2">
              <button onClick={() => onApprove?.(item.id, false, "once")}
                      className="px-3 py-1 rounded-md text-fg-soft border border-border hover:bg-surface-hover text-sm">
                Deny
              </button>
            </div>
          </div>
        </div>
      </li>
    );
  }
  return (
    <li className="rounded-xl border border-amber-300/70 dark:border-amber-500/40 bg-amber-50/80 dark:bg-amber-500/10 px-3 py-2.5">
      <div className="flex items-start gap-2">
        <IconAlertTriangle size={15} stroke={2} className="mt-0.5 shrink-0 text-warning" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <div className="text-sm text-fg">
            Needs your approval to <span className="font-medium">{toolAction(item.tool, item.args)}</span>.
          </div>
          {item.reason && (
            <div className={`mt-0.5 text-xs ${item.warning ? "text-danger font-medium" : "text-fg-subtle"}`}>
              {item.warning ? "⚠ " : ""}{item.reason}
            </div>
          )}
          {hasArgs && (
            <button type="button" onClick={() => setOpen((o) => !o)}
                    className="mt-0.5 text-xs text-fg-subtle hover:text-fg">
              {open ? "Hide details" : "Show details"}
            </button>
          )}
          <ApprovalPreview preview={item.preview} />
          {open && hasArgs && (
            <pre className="mt-1.5 text-xs bg-surface-sunken rounded-md p-2.5 overflow-auto max-h-40 text-fg-muted">
              {JSON.stringify(item.args, null, 2)}
            </pre>
          )}
          <div className="flex flex-wrap gap-2 mt-2">
            <button onClick={() => onApprove?.(item.id, true, "once")}
                    className="px-3 py-1 rounded-md bg-brand text-white hover:bg-brand-deep text-sm font-medium">
              Allow once
            </button>
            {!item.warning && <button onClick={() => onApprove?.(item.id, true, "session")}
                    title={item.session_label ? "Don't ask again for this app for the rest of this chat (sends, deletes and payments still ask)"
                                              : "Don't ask again for this tool for the rest of this chat"}
                    className="px-3 py-1 rounded-md border border-brand/60 text-brand-deep dark:text-brand hover:bg-accent-wash text-sm font-medium">
              {item.session_label || "Allow for session"}
            </button>}
            <button onClick={() => onApprove?.(item.id, false, "once")}
                    className="px-3 py-1 rounded-md text-fg-soft border border-border hover:bg-surface-hover text-sm">
              Deny
            </button>
          </div>
        </div>
      </div>
    </li>
  );
}

// Step inspector (Phase 4): click a tool step to see its full input and output,
// how long it took, and copy either.
function Inspector({ item }) {
  const args = JSON.stringify(item.args || {}, null, 2);
  const out = item.output || item.summary || "";
  return (
    <div className="mt-1.5 ml-5 space-y-1.5 text-xs">
      <div className="flex items-center gap-3 text-fg-subtle">
        <span className="font-mono">{item.tool}</span>
        {typeof item.ms === "number" && <span>{item.ms < 1000 ? `${item.ms} ms` : `${(item.ms / 1000).toFixed(1)} s`}</span>}
        <span>{item.state}</span>
      </div>
      {item.decision && <DecisionWhy decision={item.decision} />}
      <InspectorPane label="Input" text={args} />
      {out && <InspectorPane label="Output" text={out} />}
    </div>
  );
}

function InspectorPane({ label, text }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="rounded-lg border border-border overflow-hidden">
      <div className="flex items-center justify-between px-2 py-1 bg-surface-hover text-2xs text-fg-subtle">
        <span>{label}</span>
        <button type="button" aria-label={`Copy ${label.toLowerCase()}`}
                onClick={async () => { if (await copyText(text)) { setCopied(true); setTimeout(() => setCopied(false), 1200); } }}
                className="hover:text-fg">{copied ? "Copied" : "Copy"}</button>
      </div>
      <pre className="max-h-48 overflow-auto px-2 py-1.5 text-xs whitespace-pre-wrap break-words">{text}</pre>
    </div>
  );
}

function PlanCard({ plan }) {
  const done = plan.filter((t) => t.status === "done").length;
  return (
    <li className="rounded-lg border border-border px-2.5 py-1.5 text-sm">
      <div className="text-fg-subtle mb-0.5">Plan · {done}/{plan.length} done</div>
      <ul className="space-y-0.5">
        {plan.map((t, i) => (
          <li key={i} className={t.status === "done" ? "line-through text-fg-subtle" : "text-fg"}>
            {t.status === "done" ? "✓" : t.status === "in_progress" ? "▸" : "○"} {t.text}
          </li>
        ))}
      </ul>
    </li>
  );
}

function ToolRow({ it }) {
  const [open, setOpen] = useState(false);
  const [why, setWhy] = useState(false);
  const declined = it.state === "fail" && it.summary === "declined";
  const blocked = it.state === "fail" && it.summary === "blocked";
  // Phase 17: a decline nobody was asked about (Auto mode without the user's
  // words, an unattended run) isn't "you declined this".
  const unasked = declined && it.decision && !it.decision.asked;
  return (
    <li className="text-base">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
              title={open ? "Hide details" : "Show input, output and timing"}
              className="flex items-start gap-2 text-left w-full rounded hover:bg-surface-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand">
        <span className="mt-[2.5px] shrink-0"><StatusIcon state={it.state} /></span>
        <span className={it.state === "running"
          ? "text-fg font-medium"
          : "text-fg-soft"}>
          {toolLabel(it.tool, it.args)}
          {declined && !unasked && (
            <span className="ml-1.5 text-xs font-medium text-warning">— you declined this</span>
          )}
          {unasked && (
            <span className="ml-1.5 text-xs font-medium text-warning">— not run: needed your OK</span>
          )}
          {blocked && (
            <span className="ml-1.5 text-xs font-medium text-danger">— blocked by the safety gate</span>
          )}
          {it.summary && it.state === "fail" && !declined && !blocked && (
            <span className="ml-1.5 text-red-500">— {String(it.summary).slice(0, 80)}</span>
          )}
          {typeof it.ms === "number" && it.ms >= 1000 && (
            <span className="ml-1.5 text-xs text-fg-subtle">{(it.ms / 1000).toFixed(1)} s</span>
          )}
        </span>
      </button>
      {notableDecision(it.decision) && !open && (
        <button type="button" onClick={() => setWhy((w) => !w)} aria-expanded={why}
                className="ml-5 text-xs text-fg-subtle hover:text-fg underline">
          {why ? "Hide why" : it.decision.outcome === "allow" ? "Why was this allowed?" : "Why?"}
        </button>
      )}
      {why && !open && <div className="mt-1 ml-5"><DecisionWhy decision={it.decision} /></div>}
      {it.undo && <UndoButton undo={it.undo} />}
      {open && <Inspector item={it} />}
    </li>
  );
}

// Phase 23.6: take a step back while its window is open (delete the event, keep the
// mail unsent, remove the reminder…).
export function UndoButton({ undo }) {
  const [state, setState] = useState(undo.done || "");
  const [msg, setMsg] = useState("");
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (state) return undefined;
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, [state]);
  const left = Math.max(0, Math.round(undo.expires - now));
  if (!state && left <= 0) return null;
  if (state === "undone") return <div className="ml-5 text-xs text-fg-subtle">Undone{msg ? ` — ${msg}` : "."}</div>;
  if (state === "failed") return <div className="ml-5 text-xs text-danger">Couldn't undo{msg ? `: ${msg}` : "."}</div>;
  return (
    <button type="button" disabled={state === "busy"}
            onClick={async () => {
              setState("busy");
              const r = await runUndo(undo.id).catch(() => null);
              setMsg(r?.message || r?.error || "");
              setState(r?.ok ? "undone" : "failed");
            }}
            title={undo.label}
            className="ml-5 mt-0.5 inline-flex items-center gap-1 rounded-md border border-border px-2 py-0.5 text-xs text-fg-soft hover:bg-surface-hover disabled:opacity-50">
      <IconArrowBackUp size={13} aria-hidden="true" />
      {state === "busy" ? "Undoing…" : `Undo${left < 120 ? ` (${left} s)` : ""}`}
    </button>
  );
}

// One row per activity item: a streamed Thinking block, a spoken preamble, a tool
// step (status icon + friendly label + result summary), or an inline approval prompt.
export function StepList({ items, onApprove }) {
  return (
    <ul className="space-y-1.5">
      {items.map((it, i) => {
        if (it.kind === "approval") {
          return <ApprovalCard key={it.id ?? i} item={it} onApprove={onApprove} />;
        }
        if (it.kind === "checkout") {
          return <CheckoutSteps key={i} item={it} />;
        }
        if (it.kind === "thinking") {
          return <ThinkingBlock key={i} text={it.text} />;
        }
        if (it.kind === "preamble") {
          return (
            <li key={i} className="flex items-start gap-2 text-sm italic text-fg-muted">
              <IconMessage size={13} stroke={1.8} className="mt-[3px] shrink-0" aria-hidden="true" />
              <span>“{it.text}”</span>
            </li>
          );
        }
        if (it.kind === "notice") {
          return (
            <li key={i} role="note" className="flex items-start gap-2 text-sm text-warning">
              <span aria-hidden="true">ⓘ</span><span>{it.text}</span>
            </li>
          );
        }
        if (it.kind === "plan") {
          return <PlanCard key={i} plan={it.plan || []} />;
        }
        if (it.tool === "run_shell") {
          return <TerminalBlock key={i} item={it} />;
        }
        return <ToolRow key={i} it={it} />;
      })}
    </ul>
  );
}

// One-line summary of a finished activity timeline, e.g. "Thought it through · 3 steps".
function summarize(items) {
  const tools = items.filter((it) => it.kind === "tool");
  const thought = items.some((it) => it.kind === "thinking");
  const bits = [];
  if (thought) bits.push("Thought it through");
  if (tools.length) bits.push(`${tools.length} ${tools.length === 1 ? "step" : "steps"}`);
  return bits.join(" · ") || "Activity";
}

const ActivityIcon = () => (
  <IconActivity size={14} stroke={2} className="text-brand-deep" aria-hidden="true" />
);

const Chevron = ({ open }) => (
  <IconChevronDown size={16} stroke={2} className={`text-ink-faint dark:text-night-faint transition-transform ${open ? "rotate-180" : ""}`} aria-hidden="true" />
);

// Persisted activity shown UNDER an assistant reply: the same premium card as the
// TodoPanel — a header bar (icon + summary + chevron) that expands into the
// thinking + tool steps that produced the answer, scrolling inside a safety height.
export default function Activity({ items }) {
  const [open, setOpen] = useState(false);
  if (!items || items.length === 0) return null;
  return (
    <div className="mb-2 rounded-2xl border border-border bg-surface-raised shadow-soft overflow-hidden">
      <button type="button" onClick={() => setOpen((o) => !o)}
              title={open ? "Collapse the activity" : "Show the thinking and tool steps behind this reply"}
              className="w-full flex items-center justify-between px-3.5 py-2 text-left hover:bg-surface-hover transition">
        <span className="flex items-center gap-2 text-sm font-medium text-fg-soft">
          <ActivityIcon />
          {summarize(items)}
        </span>
        <Chevron open={open} />
      </button>
      {open && (
        <div className="max-h-[260px] overflow-y-auto px-3.5 pb-2.5 pt-0.5 border-t border-border/70">
          <StepList items={items} />
        </div>
      )}
    </div>
  );
}
