import { createContext, memo, useContext, useState } from "react";
import Activity from "./Activity.jsx";
import Logo from "./Logo.jsx";
import Markdown from "./Markdown.jsx";
import ReadAloud from "./ReadAloud.jsx";
import { copyText } from "../clipboard.js";
import { ChatSendContext } from "../chatContexts.js";
import { IconCheck, IconCopy } from "@tabler/icons-react";

const fmtTime = (at) => {
  if (!at) return "";
  try { return new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }
  catch { return ""; }
};

// One-click copy of a message's text — theme-aware, and reliable even where the
// host webview hasn't wired Ctrl+C.
function CopyButton({ text, className = "" }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    if (await copyText(text)) { setCopied(true); setTimeout(() => setCopied(false), 1400); }
  }
  return (
    <button aria-label="Copy" onClick={copy} title="Copy"
            className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-fg-subtle hover:text-fg hover:bg-surface-hover transition ${className}`}>
      {copied ? (
        <><IconCheck size={13} stroke={2.4} className="text-success" aria-hidden="true" />Copied</>
      ) : (
        <><IconCopy size={13} stroke={2} aria-hidden="true" />Copy</>
      )}
    </button>
  );
}

// Message actions (Phase 4): regenerate, edit-and-resend, branch, delete.
// ChatView provides the handlers; a message without a database id (still
// streaming, or a local-only note) shows no actions.
export const MessageActionsContext = createContext(null);

function ActionButton({ label, onClick, children, danger }) {
  return (
    <button type="button" onClick={onClick} aria-label={label} title={label}
            className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-fg-subtle hover:bg-surface-hover transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand ${danger ? "hover:text-red-600" : "hover:text-fg"}`}>
      {children}
    </button>
  );
}

function Actions({ msg, isUser, onEdit }) {
  const actions = useContext(MessageActionsContext);
  if (!actions || !msg.dbId || actions.busy) return null;
  return (
    <span className="inline-flex items-center gap-0.5 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition">
      {!isUser && msg.isLastAssistant && <ActionButton label="Regenerate this reply" onClick={() => actions.regenerate(msg)}>↻ Regenerate</ActionButton>}
      {isUser && <ActionButton label="Edit and resend" onClick={onEdit}>✎ Edit</ActionButton>}
      <ActionButton label="Branch a new chat from here" onClick={() => actions.branch(msg)}>⑂ Branch</ActionButton>
      <ActionButton label="Delete this message" danger onClick={() => actions.remove(msg)}>Delete</ActionButton>
    </span>
  );
}

function EditBox({ initial, onCancel, onSave }) {
  const [text, setText] = useState(initial);
  return (
    <div className="w-full max-w-[80%] self-end">
      <textarea value={text} onChange={(e) => setText(e.target.value)} rows={Math.min(8, Math.max(2, text.split("\n").length))}
                aria-label="Edit your message" autoFocus
                onKeyDown={(e) => { if (e.key === "Escape") onCancel(); if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) onSave(text); }}
                className="w-full rounded-xl border border-border bg-surface-raised px-3 py-2 text-prose" />
      <div className="flex justify-end gap-2 mt-1 text-sm">
        <button type="button" onClick={onCancel} className="px-2.5 py-1 rounded-md text-fg-muted hover:bg-surface-hover">Cancel</button>
        <button type="button" onClick={() => onSave(text)} disabled={!text.trim()}
                className="px-2.5 py-1 rounded-md bg-brand text-white disabled:opacity-40">Send</button>
      </div>
    </div>
  );
}

// claude.ai-style: user messages in a soft bubble on the right; assistant
// messages as full-width rich text (no bubble), with an "F" avatar. Each shows time.
// "responded in 2.4s · 1,318 tokens" — per-turn stats shown under an assistant reply.
export function fmtCost(usd) {
  if (typeof usd !== "number") return "";
  if (usd === 0) return "$0";
  if (usd < 0.01) return `$${usd.toFixed(4)}`;
  return `$${usd.toFixed(usd < 1 ? 3 : 2)}`;
}

const KIND_LABEL = { turn: "this reply", delegate: "sub-agents", compaction: "context summary",
                     memory: "saving to memory", title: "chat title", summary: "chat summary",
                     skill_capture: "skill drafting" };

// The tooltip: what the numbers mean and where the tokens went (Phase 15.4).
export function turnStatsTip(meta) {
  const lines = ["Time to first token: from sending the prompt to the first word of the answer."];
  const t = meta.timing;
  if (t) {
    const parts = [];
    if (typeof meta.client_ttft === "number" && typeof meta.ttft === "number" && meta.client_ttft > meta.ttft) {
      parts.push(`network ${(meta.client_ttft - meta.ttft).toFixed(1)}s`);
    }
    if (t.queue >= 0.05) parts.push(`waited ${t.queue.toFixed(1)}s for the previous reply`);
    parts.push(`preparing ${t.prep.toFixed(1)}s`, `model ${t.model.toFixed(1)}s`);
    lines.push(`Where it went: ${parts.join(", ")}.`);
    // Owner decision D-8: approval waits are left out of the headline.
    if (t.approval >= 0.05) lines.push(`Not counted: ${t.approval.toFixed(1)}s waiting for your approval.`);
    if (typeof t.thinking_at === "number") lines.push(`The model started thinking at ${t.thinking_at.toFixed(1)}s.`);
  }
  lines.push(`Tokens: fresh input + output + cache writes for the whole turn${meta.by_kind?.delegate ? ", sub-agents included" : ""}.`);
  if (meta.background?.tokens) lines.push(`Includes ${meta.background.tokens.toLocaleString()} tokens of work done after the reply (memory, title, summary).`);
  if (meta.cached) lines.push(`${meta.cached.toLocaleString()} more were re-read from the prompt cache (billed at a fraction).`);
  for (const [kind, b] of Object.entries(meta.by_kind || {})) {
    lines.push(`· ${KIND_LABEL[kind] || kind}: ${(b.tokens || 0).toLocaleString()} tokens${typeof b.cost === "number" && b.cost ? `, ${fmtCost(b.cost)}` : ""}`);
  }
  if (meta.cost == null && meta.tokens) lines.push(`Cost unknown: no price for ${(meta.unpriced || []).join(", ") || "this model"} (add it under "pricing" in the config).`);
  else if (meta.cost_partial) lines.push(`Cost leaves out ${(meta.unpriced || []).join(", ")} (no price set).`);
  if (meta.estimated) lines.push("Some counts are estimates: the provider reported no usage.");
  return lines.join("\n");
}

function TurnStats({ meta }) {
  if (!meta) return null;
  const bits = [];
  // The browser's own measure is what the user felt; the server's is the fallback
  // (it's all a reloaded chat has).
  const ttft = typeof meta.client_ttft === "number" ? meta.client_ttft : meta.ttft;
  if (typeof ttft === "number") bits.push(`${ttft.toFixed(1)}s to first token`);
  if (meta.tokens) bits.push(`${meta.estimated ? "~" : ""}${meta.tokens.toLocaleString()} tokens`);
  if (typeof meta.cost === "number") {
    const inr = typeof meta.cost_inr === "number" ? ` (₹${meta.cost_inr.toFixed(meta.cost_inr < 1 ? 2 : 1)})` : "";
    bits.push(`${meta.cost_partial ? "≥" : ""}${fmtCost(meta.cost)}${inr}`);
  }
  const sub = meta.by_kind?.delegate?.tokens;
  if (sub) bits.push(`incl. sub-agents ${sub.toLocaleString()}`);
  if (!bits.length) return null;
  return <span title={turnStatsTip(meta)} data-testid="turn-stats">· {bits.join(" · ")}</span>;
}

// Memoised (Phase 6): while a reply streams, only the message whose props
// changed re-renders; earlier messages keep their parsed markdown. Message
// objects are immutable in the store, so a shallow prop compare is exact.
// Only a message that just arrived fades in. History and messages re-mounted
// by switching chats appear at once (the replayed animation was a flicker).
export const isFresh = (msg, now = Date.now()) => !msg.dbId && typeof msg.at === "number" && now - msg.at < 4000;

function Message(msg) {
  const { role, content, attachments, at, meta, steps } = msg;
  const rise = isFresh(msg) ? "animate-rise" : "";
  const isUser = role === "user";
  const isError = role === "error";
  const time = fmtTime(at);
  const actions = useContext(MessageActionsContext);
  const [editing, setEditing] = useState(false);

  if (isUser && typeof content === "string" && content.startsWith("[answer q=")) {
    return <AnswerBubble id={msg.id} content={content} time={time} rise={rise} />;
  }
  if (isUser) {
    if (editing) {
      return (
        <div className="flex flex-col items-end">
          <EditBox initial={content} onCancel={() => setEditing(false)}
                   onSave={(text) => { setEditing(false); actions?.editResend(msg, text); }} />
        </div>
      );
    }
    return (
      <div id={`msg-${msg.id}`} data-msg-role="user" className={`group flex flex-col items-end ${rise} scroll-mt-16`}>
        <div className="max-w-[80%] rounded-2xl rounded-br-md bg-accent-wash/85 backdrop-blur-sm border border-border/80 px-4 py-2.5 text-prose leading-relaxed whitespace-pre-wrap">
          {content}
          {attachments?.length > 0 && (
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {attachments.map((a, i) => (
                <span key={i} className="text-xs bg-bg px-2 py-0.5 rounded-md border border-border text-fg-muted">
                  📎 {a.name}
                </span>
              ))}
            </div>
          )}
        </div>
        <div className="flex items-center gap-1 mt-1 mr-1 text-2xs text-fg-subtle">
          <Actions msg={msg} isUser onEdit={() => setEditing(true)} />
          {content && <CopyButton text={content} className="opacity-0 group-hover:opacity-100 focus:opacity-100" />}
          {time && <span>{time}</span>}
        </div>
      </div>
    );
  }

  return (
    <div id={`msg-${msg.id}`} className={`group flex gap-3 ${rise} scroll-mt-16`}>
      <div className="mt-0.5 h-7 w-7 shrink-0 grid place-items-center"><Logo size={26} /></div>
      <div className="flex-1 min-w-0">
        {!isError && steps?.length > 0 && <Activity items={steps} />}
        {isError ? (
          <div className="text-prose text-brand-deep bg-brand-wash border border-brand-soft/50 rounded-xl px-3 py-2">
            {content}
          </div>
        ) : content ? (
          <>
            <Markdown>{content}</Markdown>
            {msg.isLastAssistant && <QuickReplies content={content} />}
          </>
        ) : (
          <span className="inline-block h-4 w-2 bg-ink-faint animate-blink rounded-sm" />
        )}
        <div className="mt-2 flex items-center gap-2 text-2xs text-fg-subtle">
          {content && !isError && <ReadAloud text={content} />}
          {content && !isError && <CopyButton text={content} />}
          {time && <span>{time}</span>}
          <TurnStats meta={meta} />
          {!isError && <Actions msg={msg} />}
        </div>
      </div>
    </div>
  );
}

// Phase 12: quick-reply buttons under the latest reply — from a ```replies fence
// (["I'm ready", …]), or, for module intros saved before the fence existed, the
// "say “I'm ready”" invitation. Hidden while a turn runs.
export function extractReplies(content) {
  const m = /```replies\s*\n([\s\S]*?)```/.exec(content || "");
  if (m) {
    try {
      const list = JSON.parse(m[1]);
      if (Array.isArray(list)) return list.map(String).filter(Boolean).slice(0, 4);
    } catch { /* fall through */ }
  }
  if (/say \*\*“I'm ready”\*\*/.test(content || "")) return ["I'm ready"];
  return [];
}

function QuickReplies({ content }) {
  const send = useContext(ChatSendContext);
  const actions = useContext(MessageActionsContext);
  const replies = extractReplies(content);
  if (!send || !replies.length || actions?.busy) return null;
  return (
    <div className="mt-3 flex flex-wrap gap-2" data-testid="quick-replies">
      {replies.map((r, i) => (
        <button key={r} type="button" onClick={() => send(r)}
                className={i === 0
                  ? "px-4 py-1.5 rounded-full bg-brand text-white text-sm font-medium hover:bg-brand-deep"
                  : "px-4 py-1.5 rounded-full border border-border text-sm text-fg-soft hover:border-brand hover:text-fg"}>
          {r}
        </button>
      ))}
    </div>
  );
}

// Phase 12: an answer sent from a question card ("[answer q=ID] {json}") shows
// as a compact answer chip — the card itself shows the full question.
const CONF_LABEL = { low: "guessing", medium: "fairly sure", high: "certain" };
export function parseAnswer(content) {
  const m = /^\[answer q=(q[\w-]+)\]\s*([\s\S]*)$/i.exec(content || "");
  if (!m) return null;
  let body = {};
  try { body = JSON.parse(m[2]); } catch { body = { response: m[2] }; }
  const r = body.response;
  const text = Array.isArray(r)
    ? r.map((x) => (typeof x === "number" ? String.fromCharCode(65 + x) : String(x))).join(", ")
    // A choice arrives as its option index (numbers typed into a numeric
    // field arrive as strings), so an integer here is option A, B, C…
    : typeof r === "number" && Number.isInteger(r) && r >= 0 && r < 26
      ? String.fromCharCode(65 + r) : String(r ?? "");
  return { qid: m[1], text, confidence: body.confidence || "" };
}

function AnswerBubble({ id, content, time, rise }) {
  const a = parseAnswer(content);
  return (
    <div id={`msg-${id}`} data-msg-role="user" className={`flex flex-col items-end ${rise} scroll-mt-16`}>
      <div className="max-w-[80%] rounded-2xl rounded-br-md bg-accent-wash/85 border border-border/80 px-4 py-2 text-sm">
        <span className="text-2xs uppercase tracking-wider text-fg-subtle mr-2">Answer</span>
        <span className="text-prose whitespace-pre-wrap">{a?.text || "(sent)"}</span>
        {a?.confidence && <span className="ml-2 text-xs text-fg-subtle">· {CONF_LABEL[a.confidence] || a.confidence}</span>}
      </div>
      {time && <div className="mt-1 mr-1 text-2xs text-fg-subtle">{time}</div>}
    </div>
  );
}

export default memo(Message);
