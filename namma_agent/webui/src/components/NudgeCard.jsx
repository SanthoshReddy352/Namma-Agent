// Phase 20.7: the desktop nudge card. The shell's always-on-top corner window
// loads /nudge and gets the nudge it should show from window.nammaDesktop.nudge.
// "Open", "Useful" and "Not useful" go to the attention budget as feedback.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { IconThumbDown, IconThumbUp, IconX } from "@tabler/icons-react";
import { nudgeFeedback } from "../api.js";

export function routeFor(n) {
  if (!n) return "/";
  if (n.task_id || ["follow_up", "commitment", "draft", "task", "bill"].includes(n.category)) return "/tasks";
  if (n.source === "brief") return "/";
  return "/settings/proactivity";
}

export default function NudgeCard() {
  const shell = window.nammaDesktop?.nudge;
  const [nudge, setNudge] = useState(null);
  const [why, setWhy] = useState(false);
  const [done, setDone] = useState("");
  const ref = useRef(null);

  useEffect(() => {
    document.documentElement.style.background = "transparent";
    document.body.style.background = "transparent";
    shell?.current().then((n) => n && setNudge(n)).catch(() => null);
    const off = window.nammaDesktop?.onEvent?.((ev) => {
      if (ev?.type === "nudge" && ev.nudge) { setNudge(ev.nudge); setWhy(false); setDone(""); }
    });
    return () => off && off();
  }, []);

  // The window fits the card.
  useLayoutEffect(() => {
    if (ref.current) shell?.resize(Math.ceil(ref.current.getBoundingClientRect().height) + 4);
  });

  if (!nudge) return null;
  const send = (outcome) => nudge.nudge_id && nudgeFeedback(nudge.nudge_id, outcome).catch(() => null);
  const rate = (outcome) => {
    send(outcome);
    setDone(outcome === "acted" ? "Thanks — noted." : "Noted — fewer like that.");
    setTimeout(() => shell?.close(), 1200);
  };
  const open = () => { send("opened"); shell?.open(routeFor(nudge)); };

  return (
    <div ref={ref} role="alertdialog" aria-label={nudge.title} onMouseEnter={() => shell?.hold()}
         className="m-0.5 rounded-xl border border-border bg-surface-raised p-3 text-sm shadow-lg">
      <div className="flex items-start gap-2">
        <p className="font-medium text-fg leading-snug flex-1">{nudge.title}</p>
        <button type="button" aria-label="Close" onClick={() => shell?.close()}
                className="rounded p-0.5 text-fg-subtle hover:bg-surface-hover hover:text-fg">
          <IconX size={14} />
        </button>
      </div>
      {nudge.body && <p className="mt-1 text-fg-muted line-clamp-4 whitespace-pre-line">{nudge.body}</p>}
      {why && nudge.why && <p className="mt-1.5 text-xs text-fg-subtle">{nudge.why}</p>}
      {done ? <p className="mt-2 text-xs text-fg-subtle">{done}</p> : (
        <div className="mt-2 flex items-center gap-1.5">
          <button type="button" onClick={open}
                  className="rounded-md bg-brand px-2.5 py-1 text-xs font-medium text-white hover:bg-brand-deep">Open</button>
          {nudge.why && (
            <button type="button" onClick={() => setWhy(!why)} aria-expanded={why}
                    className="rounded-md px-2 py-1 text-xs text-fg-muted hover:bg-surface-hover">Why?</button>
          )}
          <button type="button" aria-label="Useful" onClick={() => rate("acted")}
                  className="ml-auto rounded-md p-1 text-fg-subtle hover:bg-surface-hover hover:text-fg"><IconThumbUp size={15} /></button>
          <button type="button" aria-label="Not useful" onClick={() => rate("not_useful")}
                  className="rounded-md p-1 text-fg-subtle hover:bg-surface-hover hover:text-fg"><IconThumbDown size={15} /></button>
        </div>
      )}
    </div>
  );
}
