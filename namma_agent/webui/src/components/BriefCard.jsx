// Phase 20.3: today's brief as a card on the empty chat screen. It shows the
// latest brief if it is under 14 hours old; expanding it counts as "opened"
// for the attention budget, and dismissing hides it until the next brief.
import { useEffect, useState } from "react";
import { IconChevronDown, IconChevronUp, IconX } from "@tabler/icons-react";
import { fetchLatestBrief, nudgeFeedback } from "../api.js";

const FRESH_S = 14 * 3600;
const DISMISSED_KEY = "namma.brief.dismissed";

export function briefIsFresh(brief, nowS = Date.now() / 1000) {
  return Boolean(brief && brief.created_at && nowS - brief.created_at < FRESH_S);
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
  const lines = String(brief.body || "").split("\n").filter((l) => l.trim());
  const shown = open ? lines : lines.slice(0, 4);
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
             className="mt-6 rounded-xl border border-border bg-surface-raised/90 px-4 py-3 text-left text-sm">
      <div className="flex items-center gap-2">
        <h2 className="font-medium text-fg">{brief.title}</h2>
        <button type="button" onClick={dismiss} aria-label="Dismiss the brief"
                className="ml-auto rounded p-1 text-fg-subtle hover:bg-surface-hover hover:text-fg">
          <IconX size={14} />
        </button>
      </div>
      <div className="mt-1.5 space-y-0.5 text-fg-muted">
        {shown.map((l, i) => (
          <p key={i} className={l.startsWith("- ") ? "pl-3" : "font-medium text-fg"}>{l}</p>
        ))}
      </div>
      {lines.length > 4 && (
        <button type="button" onClick={toggle} aria-expanded={open}
                className="mt-2 inline-flex items-center gap-1 text-xs text-fg-subtle hover:text-fg">
          {open ? <><IconChevronUp size={12} /> Show less</> : <><IconChevronDown size={12} /> Show all {lines.length} lines</>}
        </button>
      )}
    </section>
  );
}
