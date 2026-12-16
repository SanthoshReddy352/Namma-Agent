// The agent's browser, live, with Take over / Hand back (Phase 24.4; not Lab-only since
// BUG-39 — the browser on this computer can be signed in to this way while hidden).
// Frames arrive as JPEG over the socket only while this panel is open. While you have
// control, your clicks, scrolls and keys go to the page; the agent waits.

import { useEffect, useRef, useState } from "react";
import { IconHandStop, IconPlayerPlay, IconX } from "@tabler/icons-react";

const KEYS = new Set(["Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft",
  "ArrowRight", "Home", "End", "PageUp", "PageDown"]);

export default function LiveBrowser({ open, onClose, sendSocket }) {
  const [frame, setFrame] = useState(null);
  const [control, setControl] = useState("agent");
  const [request, setRequest] = useState(null);
  const [note, setNote] = useState("");
  const [typed, setTyped] = useState("");
  const keyRef = useRef(null);

  useEffect(() => {
    const on = (e) => {
      const m = e.detail || {};
      if (m.type === "browser_frame") { setFrame(m); if (m.control) setControl(m.control); }
      else if (m.type === "browser_state") {
        setControl(m.control || "agent");
        if (m.request !== undefined) setRequest(m.request);
        setNote(m.note || m.error || (m.running ? "" : "The agent's browser isn't open yet."));
      } else if (m.type === "browser_control") { setControl(m.control); setRequest(m.request || null); }
      else if (m.type === "browser_handoff") setRequest({ reason: m.reason });
      else if (m.type === "browser_input_error") setNote(m.error || "");
    };
    window.addEventListener("namma-browser", on);
    return () => window.removeEventListener("namma-browser", on);
  }, []);

  useEffect(() => {
    if (!open) return undefined;
    sendSocket?.({ type: "browser_watch", on: true });
    return () => { sendSocket?.({ type: "browser_watch", on: false }); };
  }, [open, sendSocket]);

  useEffect(() => { if (control === "user") keyRef.current?.focus(); }, [control]);

  if (!open) return null;
  const mine = control === "user";
  const input = (event) => sendSocket?.({ type: "browser_input", event });
  const at = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    return { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height };
  };
  const takeover = (on) => { setNote(""); sendSocket?.({ type: "browser_takeover", on }); };

  return (
    <section role="dialog" aria-label="The agent's browser, live"
             className="fixed z-[45] bottom-4 right-4 w-[min(46rem,calc(100vw-2rem))] rounded-xl border border-border bg-surface-raised shadow-overlay">
      <header className="flex items-center gap-2 px-3 py-2 border-b border-border">
        <span className={`h-2 w-2 rounded-full ${mine ? "bg-warning" : "bg-success"}`} aria-hidden="true" />
        <span className="text-sm font-medium text-fg">{mine ? "You have control" : "The agent's browser"}</span>
        <span className="text-xs text-fg-subtle truncate flex-1">{request?.reason ? `The agent asks: ${request.reason}` : ""}</span>
        {mine ? (
          <button type="button" onClick={() => takeover(false)}
                  className="inline-flex items-center gap-1 rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-accent-fg">
            <IconPlayerPlay size={14} aria-hidden="true" /> Hand back
          </button>
        ) : (
          <button type="button" onClick={() => takeover(true)}
                  className="inline-flex items-center gap-1 rounded-md border border-border px-2.5 py-1 text-xs font-medium text-fg">
            <IconHandStop size={14} aria-hidden="true" /> Take over
          </button>
        )}
        <button type="button" onClick={onClose} aria-label="Close the live browser" className="p-1 text-fg-subtle hover:text-fg">
          <IconX size={16} aria-hidden="true" />
        </button>
      </header>
      <div className="relative bg-bg">
        {frame?.data ? (
          <img src={`data:image/jpeg;base64,${frame.data}`} alt="The agent's browser page" draggable={false}
               className={`block w-full h-auto select-none ${mine ? "cursor-pointer" : "cursor-default"}`}
               onClick={(e) => mine && input({ kind: "click", ...at(e) })}
               onWheel={(e) => mine && input({ kind: "wheel", ...at(e), dy: e.deltaY })} />
        ) : (
          <p className="px-4 py-10 text-center text-sm text-fg-subtle">{note || "Waiting for the page…"}</p>
        )}
      </div>
      {mine && (
        <form className="flex items-center gap-2 px-3 py-2 border-t border-border"
              onSubmit={(e) => { e.preventDefault(); if (typed) { input({ kind: "text", text: typed }); setTyped(""); } else input({ kind: "key", key: "Enter" }); }}>
          <input ref={keyRef} value={typed} onChange={(e) => setTyped(e.target.value)} aria-label="Type into the page"
                 placeholder="Click a field on the page, then type here (Enter sends)"
                 onKeyDown={(e) => { if (!typed && KEYS.has(e.key) && e.key !== "Enter") { e.preventDefault(); input({ kind: "key", key: e.key }); } }}
                 className="flex-1 rounded-md border border-border bg-bg px-2 py-1 text-sm outline-none focus:border-accent" />
          <button type="submit" className="rounded-md border border-border px-2.5 py-1 text-xs text-fg">Send</button>
        </form>
      )}
      {note && frame?.data && <p className="px-3 pb-2 text-xs text-danger" role="alert">{note}</p>}
    </section>
  );
}
