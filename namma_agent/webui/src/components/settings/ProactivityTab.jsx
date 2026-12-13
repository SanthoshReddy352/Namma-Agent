// Settings → Proactivity (Phase 20.1): the attention budget. How many pushes a
// day, quiet hours, the morning/evening brief, what may run on its own, and the
// learned weight per kind of nudge. Below it, every nudge with its "why" and the
// feedback buttons that teach the weights.

import { useEffect, useState } from "react";
import { fetchProactivity, nudgeFeedback, resetAttentionWeights, saveProactivity, sendBriefNow, setFocus } from "../../api.js";
import { Section, ToggleCard, _btn, _btnGhost, _pinput, agoTs } from "./shared.jsx";

const DECISION = {
  now: ["Sent", "text-success"],
  explicit: ["Sent (you asked)", "text-success"],
  batch: ["Held for the brief", "text-fg-muted"],
  drop: ["Not sent", "text-fg-subtle"],
};
const FEEDBACK = [["acted", "Useful"], ["dismissed", "Dismiss"], ["not_useful", "Not useful"]];

export function NudgeRow({ n, onFeedback }) {
  const [open, setOpen] = useState(false);
  const [label, tone] = DECISION[n.decision] || [n.decision, "text-fg-muted"];
  const status = n.status === "failed" ? "— no channel reached" : n.status === "folded" ? "— in a brief" : "";
  return (
    <li className="py-2.5" data-nudge={n.id}>
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="text-sm text-fg truncate">{n.title || n.source}</div>
          <div className="text-xs">
            <span className={tone}>{label}</span> <span className="text-fg-subtle">{status} · {n.category} · {agoTs(n.created_at)}</span>
          </div>
        </div>
        <button type="button" onClick={() => setOpen(!open)} className="text-xs text-fg-subtle underline shrink-0" aria-expanded={open}>
          Why?
        </button>
      </div>
      {open && (
        <div className="mt-1.5 space-y-1.5">
          <p className="text-xs text-fg-muted">{n.why}</p>
          <div className="flex gap-1.5 flex-wrap">
            {FEEDBACK.map(([k, l]) => (
              <button key={k} type="button" onClick={() => onFeedback(n.id, k)}
                      className={`text-xs px-2 py-0.5 rounded-md border ${n.feedback === k ? "border-accent text-accent" : "border-border text-fg-muted"}`}>
                {l}
              </button>
            ))}
          </div>
        </div>
      )}
    </li>
  );
}

export function ProactivityTab() {
  const [data, setData] = useState(null);
  const [errors, setErrors] = useState([]);
  const [msg, setMsg] = useState("");
  const load = () => fetchProactivity().then((d) => d && setData(d));
  useEffect(() => {
    load();
    const on = () => load();
    window.addEventListener("namma-nudge", on);
    return () => window.removeEventListener("namma-nudge", on);
  }, []);
  if (!data) return <p className="text-sm text-fg-subtle">Loading…</p>;
  const st = data.settings || {};
  const save = async (patch) => {
    const out = await saveProactivity(patch);
    if (out?.ok === false) { setErrors(out.errors || []); return; }
    setErrors([]);
    if (out) setData(out);
  };
  const brief = st.brief || {};
  const quiet = st.quiet_hours || {};
  const time = (value, onChange, label) => (
    <input type="time" aria-label={label} value={value || ""} onChange={(e) => onChange(e.target.value)} className={`${_pinput} max-w-[8rem]`} />
  );
  return (
    <div className="space-y-7">
      <Section title="Attention budget"
               hint="Everything the assistant wants to tell you unprompted is scored first. Only the important ones interrupt you; the rest wait for your next brief. Reminders you set always go out.">
        <ToggleCard rows={[{ id: "on", label: "Score and budget proactive messages", checked: st.enabled !== false, onChange: (v) => save({ enabled: v }) }]} />
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <label className="flex items-center gap-2">
            <span className="text-fg-muted">Pushes a day</span>
            <input type="number" min="0" max="50" aria-label="Daily push budget" defaultValue={st.daily_budget}
                   onBlur={(e) => save({ daily_budget: e.target.value })} className={`${_pinput} max-w-[5rem]`} />
          </label>
          <span className="text-xs text-fg-subtle">{data.pushes_today} sent today · {data.held} held for the brief</span>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-fg-muted">Quiet hours</span>
          {time(quiet.start, (v) => save({ quiet_hours: { ...quiet, start: v } }), "Quiet hours start")}
          <span className="text-fg-subtle">to</span>
          {time(quiet.end, (v) => save({ quiet_hours: { ...quiet, end: v } }), "Quiet hours end")}
          {data.quiet_now && <span className="text-xs text-fg-subtle">(quiet now)</span>}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-fg-muted">Focus</span>
          {data.focus && data.focus_source === "phone"
            ? <span className="text-xs text-fg-muted">Your phone is on Do Not Disturb.</span>
            : data.focus
            ? <button type="button" className={_btnGhost} onClick={() => setFocus(false).then(load)}>End focus</button>
            : [30, 60, 120].map((m) => (
                <button key={m} type="button" className={_btnGhost} onClick={() => setFocus(true, m).then(load)}>{m < 60 ? `${m} min` : `${m / 60} h`}</button>
              ))}
          <span className="text-xs text-fg-subtle">Nothing but urgent nudges while focusing.</span>
        </div>
      </Section>

      <Section title="Morning and evening brief"
               hint="Your calendar, unread mail, open tasks and commitments, and everything held back since the last one — in one message.">
        <ToggleCard rows={[{ id: "brief", label: "Send the brief", checked: brief.enabled !== false, onChange: (v) => save({ brief: { enabled: v } }) }]} />
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-fg-muted">Morning</span>{time(brief.morning, (v) => save({ brief: { morning: v } }), "Morning brief time")}
          <span className="text-fg-muted ml-2">Evening</span>{time(brief.evening, (v) => save({ brief: { evening: v } }), "Evening brief time")}
        </div>
        <label className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-fg-muted">Weather for</span>
          <input aria-label="Weather location" defaultValue={brief.location || ""} placeholder="City (empty = no weather)"
                 onBlur={(e) => save({ brief: { location: e.target.value } })} className={`${_pinput} max-w-[14rem]`} />
        </label>
        <label className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-fg-muted">Leave-by time from</span>
          <input aria-label="Home address" defaultValue={brief.home || ""} placeholder="Home address (empty = off)"
                 onBlur={(e) => save({ brief: { home: e.target.value } })} className={`${_pinput} max-w-[18rem]`} />
        </label>
        <p className="text-xs text-fg-subtle">
          With a home address, the morning brief says when to leave for your first in-person meeting. Your
          home and the meeting place are looked up with OpenStreetMap (Nominatim and the OSRM router).
        </p>
        <div className="flex gap-2">
          <button type="button" className={_btn} onClick={async () => { const o = await sendBriefNow("morning"); setMsg(o?.ok ? "Brief sent." : (o?.error || "Couldn't send it.")); load(); }}>
            Send a brief now
          </button>
          {msg && <span className="text-xs text-fg-subtle self-center">{msg}</span>}
        </div>
      </Section>

      <Section title="Mail follow-ups, commitments and bills"
               hint="Needs the Google connector. Threads you started with no reply become a follow-up with a draft; promises in your mail, chats and notes become commitments you confirm; bills in your mail show in the brief and nudge you two days before they're due.">
        <ToggleCard rows={[
          { id: "fu", label: `Suggest follow-ups after ${st.follow_up_days || 3} days without a reply`, checked: st.follow_ups !== false, onChange: (v) => save({ follow_ups: v }) },
          { id: "cm", label: "Track commitments found in mail, chats and notes", checked: st.commitments !== false, onChange: (v) => save({ commitments: v }) },
          { id: "bl", label: "Watch for bills coming due", checked: st.bills !== false, onChange: (v) => save({ bills: v }) },
        ]} />
      </Section>

      <Section title="Run on its own"
               hint="Drafted actions always wait for your Approve in Tasks — except categories listed here, which still pass your Rules and the hard blocks.">
        <input aria-label="Categories that run on their own" defaultValue={(st.auto_categories || []).join(", ")} placeholder="e.g. receipts"
               onBlur={(e) => save({ auto_categories: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })}
               className={`${_pinput} max-w-md`} />
      </Section>

      <Section title="What it has learned"
               hint="Each kind of nudge has a weight learned from your feedback (Useful raises it, Dismiss and Not useful lower it).">
        {data.weights?.length ? (
          <ul className="rounded-xl border border-border divide-y divide-border text-sm">
            {data.weights.map((w) => (
              <li key={w.category} className="px-3 py-2 flex items-center gap-3">
                <span className="flex-1">{w.category}</span>
                <span className="text-xs text-fg-subtle">{w.acted || 0} useful · {w.dismissed || 0} dismissed · {w.not_useful || 0} not useful</span>
                <span className="tabular-nums w-10 text-right">{Number(w.weight).toFixed(2)}</span>
              </li>
            ))}
          </ul>
        ) : <p className="text-xs text-fg-subtle">No feedback yet.</p>}
        <button type="button" className={_btnGhost} onClick={() => resetAttentionWeights().then(load)}>Reset what it learned</button>
      </Section>

      <Section title="Recent nudges" hint="Every proactive message, sent or not, and why.">
        {data.nudges?.length ? (
          <ul className="divide-y divide-border">
            {data.nudges.map((n) => (
              <NudgeRow key={n.id} n={n} onFeedback={(id, k) => nudgeFeedback(id, k).then(load)} />
            ))}
          </ul>
        ) : <p className="text-xs text-fg-subtle">Nothing yet.</p>}
      </Section>

      {errors.length > 0 && <ul role="alert" className="text-sm text-danger">{errors.map((e) => <li key={e}>{e}</li>)}</ul>}
    </div>
  );
}
