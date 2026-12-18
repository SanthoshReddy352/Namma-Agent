// Phase 20.3: today's brief as a card on the empty chat screen. It shows the
// latest brief if it is under 14 hours old; expanding it counts as "opened"
// for the attention budget, and dismissing hides it until the next brief.
//
// The brief's body is plain lines (it also goes out as a notification and on
// Telegram): a line like "📅 Today" opens a section, "- …" lines are its items,
// and a line with no items under it ("🌦 Sunny, 31°") is a note. parseBrief()
// turns that into sections so the card can lay them out; the Android app's
// BriefFormat.kt reads it the same way.
import { useEffect, useState } from "react";
import { IconChevronDown, IconChevronUp, IconX } from "@tabler/icons-react";
import { fetchLatestBrief, nudgeFeedback } from "../api.js";

const FRESH_S = 14 * 3600;
const DISMISSED_KEY = "namma.brief.dismissed";
const COLLAPSED_ROWS = 6;
const LEAD_ICON = /^(\p{Extended_Pictographic}(?:️|‍\p{Extended_Pictographic})*️?)\s*/u;
const TIME = /^(\d{1,2}:\d{2}(?:\s*[–-]\s*\d{1,2}:\d{2})?|all day)\s*(?:·\s*)?/;
const TASK_ID = /^#(\d+)\s+/;

export function briefIsFresh(brief, nowS = Date.now() / 1000) {
  return Boolean(brief && brief.created_at && nowS - brief.created_at < FRESH_S);
}

/** The brief's body as [{icon, heading, items: [text]}]; a section with no items is a note. */
export function parseBrief(body) {
  const sections = [];
  for (const raw of String(body || "").split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const item = line.match(/^[-*•]\s+(.*)$/);
    if (item) {
      if (!sections.length) sections.push({ icon: "", heading: "", items: [] });
      sections[sections.length - 1].items.push(item[1].trim());
      continue;
    }
    let text = line.replace(/^#{1,6}\s+/, "").replace(/^\*\*(.+)\*\*$/, "$1");
    const lead = text.match(LEAD_ICON);
    const icon = lead ? lead[1] : "";
    if (lead) text = text.slice(lead[0].length);
    sections.push({ icon, heading: text.trim(), items: [] });
  }
  return sections;
}

/** One item split into a time (events), a task number, the text and its "·" details. */
export function splitItem(text) {
  let rest = String(text || "");
  const t = rest.match(TIME);
  const time = t ? t[1].replace(/\s*[–-]\s*/, "–") : "";
  if (t) rest = rest.slice(t[0].length);
  const n = rest.match(TASK_ID);
  const id = n ? n[1] : "";
  if (n) rest = rest.slice(n[0].length);
  const [main, ...meta] = rest.split(" · ");
  return { time, id, main: main.trim(), meta: meta.map((m) => m.trim()).filter(Boolean) };
}

/** "Today 2 · Tasks 1 · Held for you 1": a short line for the toast. */
export function briefSummary(body) {
  const parts = parseBrief(body)
    .filter((s) => s.items.length)
    .map((s) => `${s.heading.split(/\s+[—(]/)[0].replace(/[:\s]+$/, "")} ${s.items.length}`);
  if (parts.length) return parts.join(" · ");
  const first = parseBrief(body)[0];
  return first ? `${first.icon} ${first.heading}`.trim() : "";
}

function Meta({ text }) {
  const late = /^overdue/i.test(text);
  const soon = /^due today/i.test(text);
  return (
    <span className={`whitespace-nowrap rounded px-1.5 py-px text-2xs ${
      late ? "bg-danger/10 text-danger" : soon ? "bg-warning/10 text-warning" : "bg-surface-hover text-fg-subtle"}`}>
      {text}
    </span>
  );
}

function Item({ text, timed }) {
  const { time, id, main, meta } = splitItem(text);
  return (
    <li className="flex gap-3 py-1">
      {timed ? (
        <span className="w-[5.5rem] shrink-0 font-mono text-xs leading-5 tabular-nums text-fg-subtle">{time || " "}</span>
      ) : (
        <span aria-hidden className="mt-2 h-1 w-1 shrink-0 rounded-full bg-fg-subtle" />
      )}
      <span className="min-w-0 flex-1 leading-5 text-fg">
        {id && <span className="mr-1 text-xs tabular-nums text-fg-subtle">#{id}</span>}
        <span className="break-words">{main}</span>
        {meta.length > 0 && (
          <span className="ml-1.5 inline-flex flex-wrap gap-1 align-middle">
            {meta.map((m, i) => <Meta key={i} text={m} />)}
          </span>
        )}
      </span>
    </li>
  );
}

function Section({ s, items }) {
  const timed = s.items.some((i) => TIME.test(i));
  if (!s.items.length) {
    // A note: "🌦 Sunny, 31°", "🚗 Leave by 08:40 …", "📅 Today: nothing on your calendar."
    return (
      <div className="flex gap-2.5 py-1 text-fg-muted">
        <span aria-hidden className="w-5 shrink-0 text-center">{s.icon || "•"}</span>
        <p className="min-w-0 flex-1 leading-5">{s.heading}</p>
      </div>
    );
  }
  return (
    <section>
      {s.heading && (
        <h3 className="flex items-center gap-2.5 text-sm font-semibold text-fg">
          <span aria-hidden className="w-5 shrink-0 text-center font-normal">{s.icon}</span>
          <span>{s.heading}</span>
          {/* "Held for you (3)" and "Mail — 4 unread" carry their own count. */}
          {!/\d/.test(s.heading) && <span className="text-xs font-normal text-fg-subtle">{s.items.length}</span>}
        </h3>
      )}
      <ul className="ml-[1.875rem] mt-0.5">
        {items.map((t, i) => <Item key={i} text={t} timed={timed} />)}
      </ul>
    </section>
  );
}

export default function BriefCard() {
  const [brief, setBrief] = useState(null);
  const [open, setOpen] = useState(false);
  const [hidden, setHidden] = useState(false);

  useEffect(() => {
    let live = true;
    fetchLatestBrief()
      .then((r) => {
        const b = r?.brief;
        if (!live || !briefIsFresh(b)) return;
        if (localStorage.getItem(DISMISSED_KEY) === b.id) return;
        setBrief(b);
      })
      .catch(() => null);
    return () => { live = false; };
  }, []);

  if (!brief || hidden) return null;
  const sections = parseBrief(brief.body);
  const rows = sections.reduce((n, s) => n + 1 + s.items.length, 0);
  // Collapsed: whole sections from the top until about six rows are shown.
  let budget = COLLAPSED_ROWS;
  const shown = open ? sections.map((s) => ({ s, items: s.items })) : [];
  if (!open) {
    for (const s of sections) {
      if (budget <= 0) break;
      const take = s.items.length ? Math.max(1, Math.min(s.items.length, budget - 1)) : 0;
      shown.push({ s, items: s.items.slice(0, take) });
      budget -= 1 + take;
    }
  }
  const more = rows - shown.reduce((n, x) => n + 1 + x.items.length, 0);
  const [heading, date] = String(brief.title || "Brief").split(/\s+—\s+/);
  const toggle = () => {
    if (!open && !brief.feedback) nudgeFeedback(brief.id, "opened").catch(() => null);
    setOpen(!open);
  };
  const dismiss = () => {
    localStorage.setItem(DISMISSED_KEY, brief.id);
    setHidden(true);
  };

  return (
    <section aria-label="Today's brief" data-testid="brief-card"
             className="mx-auto mt-6 w-full max-w-xl rounded-xl border border-border bg-surface-raised/90 text-left text-sm shadow-sm">
      <header className="flex items-baseline gap-2 border-b border-border px-4 pb-2.5 pt-3">
        <h2 className="font-serif text-base font-semibold text-fg">{heading}</h2>
        {date && <span className="text-xs text-fg-subtle">{date}</span>}
        <button type="button" onClick={dismiss} aria-label="Dismiss the brief"
                className="ml-auto self-center rounded p-1 text-fg-subtle hover:bg-surface-hover hover:text-fg">
          <IconX size={14} />
        </button>
      </header>
      <div className="space-y-3 px-4 py-3">
        {shown.map(({ s, items }, i) => <Section key={i} s={s} items={items} />)}
      </div>
      {(more > 0 || open) && (
        <button type="button" onClick={toggle} aria-expanded={open}
                className="flex w-full items-center justify-center gap-1 border-t border-border py-2 text-xs text-fg-subtle hover:bg-surface-hover hover:text-fg">
          {open ? <><IconChevronUp size={12} /> Show less</> : <><IconChevronDown size={12} /> Show the full brief ({more} more)</>}
        </button>
      )}
    </section>
  );
}
