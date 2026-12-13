import { useEffect, useState } from "react";
import { IconCheck, IconChecklist, IconPlus, IconSend, IconTrash, IconX } from "@tabler/icons-react";
import { addTask, approveTask, deleteTask, fetchTasks, updateTask } from "../api.js";
import PageShell from "../components/shell/PageShell.jsx";

// Tasks (Phase 20.4): the inbox the agent proposes into, drafts in and
// progresses — and only you close. Drafted actions (a reply, a follow-up) wait
// for one tap: Approve runs it through the action gate. Commitments found in
// mail wait for you to confirm (then they're remembered), edit or dismiss.

const KIND_LABEL = { task: "", follow_up: "Follow-up", commitment: "Commitment", draft: "Draft" };

export function dueText(ts, now = Date.now() / 1000) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const day = d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
  if (ts < now) return `overdue · ${day}`;
  return `due ${day}`;
}

// Which list a task belongs in.
export function groupTasks(tasks) {
  const g = { waiting: [], proposed: [], commitments: [], in_progress: [] };
  for (const t of tasks || []) {
    if (t.kind === "commitment") g.commitments.push(t);
    else if (t.status === "waiting" || (t.action && t.status !== "in_progress")) g.waiting.push(t);
    else if (t.status === "proposed") g.proposed.push(t);
    else g.in_progress.push(t);
  }
  return g;
}

function Btn({ onClick, children, tone = "ghost", label, disabled }) {
  const cls = tone === "primary"
    ? "bg-accent text-accent-fg hover:opacity-90"
    : "border border-border hover:bg-surface-hover text-fg-muted";
  return (
    <button type="button" onClick={onClick} aria-label={label} disabled={disabled}
            className={`inline-flex items-center gap-1 h-7 px-2.5 rounded-lg text-xs font-medium disabled:opacity-50 ${cls}`}>
      {children}
    </button>
  );
}

function TaskCard({ t, onChange }) {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(t.title);
  const run = async (fn) => {
    setBusy(true); setNote("");
    try {
      const out = await fn();
      if (out && out.ok === false) setNote(out.error || "That didn't work.");
      onChange?.();
    } finally { setBusy(false); }
  };
  const set = (body) => run(() => updateTask(t.id, body));
  const who = t.who ? (t.direction === "mine" ? `You → ${t.who}` : t.direction === "owed" ? `${t.who} → you` : t.who) : "";
  const meta = [KIND_LABEL[t.kind], who, dueText(t.due_at)].filter(Boolean).join(" · ");
  return (
    <li className="rounded-xl border border-border bg-surface-raised/70 p-3.5 space-y-2" data-task={t.id}>
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          {editing ? (
            <form onSubmit={(e) => { e.preventDefault(); setEditing(false); set({ title }); }}>
              <input autoFocus value={title} onChange={(e) => setTitle(e.target.value)} aria-label="Task title"
                     className="w-full rounded-lg border border-border bg-bg px-2 py-1 text-sm outline-none focus:border-accent" />
            </form>
          ) : (
            <button type="button" onClick={() => setEditing(true)} className="text-left text-sm font-medium text-fg hover:underline">
              {t.title}
            </button>
          )}
          {meta && <div className={`text-xs mt-0.5 ${t.due_at && t.due_at < Date.now() / 1000 ? "text-danger" : "text-fg-subtle"}`}>{meta}</div>}
          {t.detail && <div className="text-xs text-fg-muted mt-1 whitespace-pre-wrap">{t.detail}</div>}
        </div>
        <button type="button" aria-label="Delete task" onClick={() => run(() => deleteTask(t.id))}
                className="text-fg-subtle hover:text-danger p-1"><IconTrash size={14} stroke={1.7} /></button>
      </div>
      {t.draft && (
        <pre className="text-xs whitespace-pre-wrap rounded-lg bg-bg border border-border p-2.5 text-fg-muted font-sans">{t.draft}</pre>
      )}
      {t.result && <div className="text-xs text-fg-subtle">Result: {t.result.slice(0, 300)}</div>}
      <div className="flex flex-wrap gap-1.5">
        {t.action?.tool && t.status !== "done" && (
          <Btn tone="primary" disabled={busy} label={`Approve ${t.title}`} onClick={() => run(() => approveTask(t.id))}>
            <IconSend size={13} stroke={1.9} /> Approve
          </Btn>
        )}
        {t.status === "proposed" && (
          <Btn disabled={busy} label={`Accept ${t.title}`} onClick={() => set({ status: "in_progress" })}>
            <IconCheck size={13} stroke={1.9} /> {t.kind === "commitment" ? "Confirm" : "Accept"}
          </Btn>
        )}
        {t.status !== "proposed" && (
          <Btn disabled={busy} label={`Mark ${t.title} done`} onClick={() => set({ status: "done" })}>
            <IconCheck size={13} stroke={1.9} /> Done
          </Btn>
        )}
        <Btn disabled={busy} label={`Dismiss ${t.title}`} onClick={() => set({ status: "dismissed" })}>
          <IconX size={13} stroke={1.9} /> Dismiss
        </Btn>
      </div>
      {note && <p role="alert" className="text-xs text-danger">{note}</p>}
    </li>
  );
}

function Group({ title, hint, items, onChange }) {
  if (!items.length) return null;
  return (
    <section className="space-y-2.5">
      <div>
        <h2 className="text-base font-semibold text-fg">{title} <span className="text-fg-subtle font-normal">{items.length}</span></h2>
        {hint && <p className="text-xs text-fg-subtle">{hint}</p>}
      </div>
      <ul className="grid grid-cols-1 md:grid-cols-2 gap-3">
        {items.map((t) => <TaskCard key={t.id} t={t} onChange={onChange} />)}
      </ul>
    </section>
  );
}

export default function TasksView() {
  const [data, setData] = useState(null);
  const [title, setTitle] = useState("");
  const [due, setDue] = useState("");
  const load = () => fetchTasks().then((d) => d && setData(d));
  useEffect(() => {
    load();
    const on = () => load();
    window.addEventListener("namma-nudge", on);
    return () => window.removeEventListener("namma-nudge", on);
  }, []);
  const g = groupTasks(data?.tasks);
  const open = data?.tasks?.length || 0;
  const add = async (e) => {
    e.preventDefault();
    if (!title.trim()) return;
    await addTask({ title: title.trim(), due: due || undefined });
    setTitle(""); setDue(""); load();
  };
  return (
    <PageShell icon={IconChecklist} title="Tasks"
               description="What the assistant has drafted, proposed or is tracking for you. It can propose and progress tasks — only you mark one done."
               stats={open ? [{ label: "open", value: open }] : []}>
      <form onSubmit={add} className="flex flex-wrap gap-2 mb-7 max-w-2xl">
        <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Add a task" aria-label="New task"
               className="flex-1 min-w-[12rem] h-9 rounded-lg border border-border bg-surface-raised/80 px-3 text-sm outline-none focus:border-accent" />
        <input type="date" value={due} onChange={(e) => setDue(e.target.value)} aria-label="Due date"
               className="h-9 rounded-lg border border-border bg-surface-raised/80 px-2 text-sm outline-none focus:border-accent" />
        <button type="submit" className="inline-flex items-center gap-1.5 h-9 px-3 rounded-lg bg-accent text-accent-fg text-sm font-medium">
          <IconPlus size={15} stroke={1.9} /> Add
        </button>
      </form>
      {data === null ? <p className="text-sm text-fg-subtle">Loading…</p> : open === 0 ? (
        <p className="text-sm text-fg-muted">Nothing open. Drafts, follow-ups and commitments the assistant notices will show up here.</p>
      ) : (
        <div className="space-y-8">
          <Group title="Waiting on you" hint="Drafted and ready — Approve sends it through your action rules." items={g.waiting} onChange={load} />
          <Group title="Proposed" hint="Suggested by the assistant. Accept to track it, or dismiss." items={g.proposed} onChange={load} />
          <Group title="Commitments" hint="Promises found in your mail — yours and owed to you. Confirming one remembers it." items={g.commitments} onChange={load} />
          <Group title="In progress" items={g.in_progress} onChange={load} />
        </div>
      )}
      {data?.recently_done?.length > 0 && (
        <section className="mt-10">
          <h2 className="text-sm font-semibold text-fg-muted mb-2">Recently done</h2>
          <ul className="text-sm text-fg-subtle space-y-1">
            {data.recently_done.slice(0, 10).map((t) => <li key={t.id} className="line-through">{t.title}</li>)}
          </ul>
        </section>
      )}
    </PageShell>
  );
}
