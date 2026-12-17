// Quick Ask (Phase 19.1/19.2): the desktop's always-on-top ask box, rendered at
// /quick inside its own frameless window (desktop/src/main.js). One question, the
// answer streams in place; "Open in full chat" continues the same chat in the main
// window. Context chips (active window, selected text, screenshot) are off until
// ticked: only ticked ones go with the ask.

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchConfig, uploadFile, wsURL } from "../api.js";
import { composeAsk, cropRect, initialAsk, reduceAsk } from "../quickAsk.js";
import Markdown from "./MarkdownRenderer.jsx";

function Chip({ label, detail, checked, disabled, onChange, title }) {
  return (
    <label title={title} className={`inline-flex max-w-full items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs ${
      checked ? "border-brand bg-brand/10 text-fg" : "border-border text-fg-soft"} ${disabled ? "opacity-50" : "cursor-pointer"}`}>
      <input type="checkbox" className="accent-brand" aria-label={label} checked={checked} disabled={disabled}
             onChange={(e) => onChange(e.target.checked)} />
      <span className="font-medium shrink-0">{label}</span>
      {detail && <span className="truncate text-fg-subtle">{detail}</span>}
    </label>
  );
}

function Screenshot({ src, onCrop }) {
  const img = useRef(null);
  const [drag, setDrag] = useState(null);
  // The drag lives in a ref so every move and the release see the latest point,
  // however fast the mouse goes (state only paints the box). Pointer capture keeps
  // the drag going when it leaves the picture.
  const live = useRef(null);
  const pos = (e) => {
    const r = img.current.getBoundingClientRect();
    return { x: Math.min(Math.max(e.clientX - r.left, 0), r.width), y: Math.min(Math.max(e.clientY - r.top, 0), r.height) };
  };
  const move = (e) => {
    if (!live.current) return;
    const p = pos(e);
    live.current = { ...live.current, x1: p.x, y1: p.y };
    setDrag(live.current);
  };
  const end = (e) => {
    if (!live.current) return;
    move(e);
    const d = live.current;
    live.current = null;
    const r = img.current;
    const rect = cropRect(d, { width: r.clientWidth, height: r.clientHeight },
                          { width: r.naturalWidth, height: r.naturalHeight });
    setDrag(rect ? d : null);
    onCrop(rect);
  };
  return (
    <div className="relative select-none" aria-label="Screenshot">
      <img ref={img} src={src} alt="Screenshot to attach" draggable={false}
           className="max-h-40 w-auto rounded-lg border border-border cursor-crosshair touch-none"
           onPointerDown={(e) => {
             const p = pos(e);
             live.current = { x0: p.x, y0: p.y, x1: p.x, y1: p.y };
             setDrag(live.current);
             e.currentTarget.setPointerCapture?.(e.pointerId);
           }}
           onPointerMove={move}
           onPointerUp={end}
           onPointerCancel={end} />
      {drag && (
        <div className="pointer-events-none absolute border-2 border-brand bg-brand/10"
             style={{ left: Math.min(drag.x0, drag.x1), top: Math.min(drag.y0, drag.y1),
                      width: Math.abs(drag.x1 - drag.x0), height: Math.abs(drag.y1 - drag.y0) }} />
      )}
      <p className="mt-1 text-2xs text-fg-subtle">Drag on it to send only a region.</p>
    </div>
  );
}

async function toBlob(dataUrl, rect) {
  const im = new Image();
  im.src = dataUrl;
  await im.decode();
  const c = document.createElement("canvas");
  const r = rect || { x: 0, y: 0, width: im.naturalWidth, height: im.naturalHeight };
  c.width = r.width; c.height = r.height;
  c.getContext("2d").drawImage(im, r.x, r.y, r.width, r.height, 0, 0, r.width, r.height);
  return new Promise((res) => c.toBlob(res, "image/png"));
}

export default function QuickAsk() {
  const desk = typeof window !== "undefined" ? window.nammaDesktop : null;
  const quick = desk?.quick;
  const [name, setName] = useState("the assistant");
  const [question, setQuestion] = useState("");
  const [ctx, setCtx] = useState(null);            // {window, selection} from the shell
  const [ticked, setTicked] = useState({ window: false, selection: false, screenshot: false });
  const [shot, setShot] = useState(null);           // data URL
  const [crop, setCrop] = useState(null);
  const [shooting, setShooting] = useState(false);
  const [ask, setAsk] = useState(initialAsk);
  const [connected, setConnected] = useState(false);
  const ws = useRef(null);
  const root = useRef(null);
  const input = useRef(null);
  const askRef = useRef(ask);
  askRef.current = ask;

  useEffect(() => {
    document.documentElement.classList.add("quick-ask");
    fetchConfig().then((c) => c?.assistant_name && setName(c.assistant_name)).catch(() => {});
    let stop = false;
    const open = () => {
      const s = new WebSocket(wsURL());
      ws.current = s;
      s.onopen = () => setConnected(true);
      s.onclose = () => { setConnected(false); if (!stop) setTimeout(open, 1500); };
      s.onmessage = (e) => {
        let msg; try { msg = JSON.parse(e.data); } catch { return; }
        if (msg.type === "hello") { s.send(JSON.stringify({ type: "resume", from_seq: msg.seq, boot: msg.boot })); return; }
        setAsk((a) => reduceAsk(a, msg));
      };
    };
    open();
    return () => { stop = true; ws.current?.close(); };
  }, []);

  // A fresh opening: new context, chips off again; the last answer stays until dismissed.
  useEffect(() => {
    if (!desk?.onEvent) return undefined;
    return desk.onEvent((ev) => {
      if (ev?.type === "quick-open") {
        setCtx(null); setShot(null); setCrop(null);
        setTicked({ window: false, selection: false, screenshot: false });
        setTimeout(() => input.current?.focus(), 0);
      } else if (ev?.type === "quick-context") {
        setCtx({ window: ev.window || null, selection: ev.selection || "" });
      }
    });
  }, [desk]);

  // The window follows the card's height.
  useEffect(() => {
    if (!quick?.resize || !root.current || typeof ResizeObserver === "undefined") return undefined;
    const ro = new ResizeObserver(() => quick.resize(Math.ceil(root.current.getBoundingClientRect().height) + 16));
    ro.observe(root.current);
    return () => ro.disconnect();
  }, [quick]);

  const hide = useCallback(() => quick?.hide(), [quick]);
  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); hide(); } };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [hide]);

  async function toggleShot(on) {
    setTicked((t) => ({ ...t, screenshot: on }));
    if (!on) { setShot(null); setCrop(null); return; }
    setShooting(true);
    const url = await quick?.screenshot().finally(() => setShooting(false));
    if (url) setShot(url); else setTicked((t) => ({ ...t, screenshot: false }));
    input.current?.focus();
  }

  async function submit(e) {
    e?.preventDefault();
    const q = question.trim();
    if (!q || !ws.current || ws.current.readyState !== 1) return;
    const context = quick ? await quick.compose({ window: ticked.window, selection: ticked.selection }) : "";
    const attachments = [];
    if (ticked.screenshot && shot) {
      const blob = await toBlob(shot, crop);
      const up = await uploadFile(new File([blob], "screenshot.png", { type: "image/png" }));
      if (up?.path) attachments.push({ path: up.path, name: "screenshot.png" });
    }
    // A follow-up continues the same chat; a new ask after "Dismiss" starts one.
    const prev = askRef.current;
    const ref = prev.sessionId ? null : `q${Date.now().toString(36)}`;
    setAsk({ ...initialAsk, status: "thinking", ref: ref || prev.ref, sessionId: prev.sessionId });
    ws.current.send(JSON.stringify({ type: "user_input", text: composeAsk({ context, question: q, attachments }),
      session_id: prev.sessionId, client_ref: ref, mode: "agent" }));
    setQuestion("");
    setTicked({ window: false, selection: false, screenshot: false });
    setShot(null); setCrop(null);
  }

  const win = ctx?.window;
  const busy = ask.status === "thinking" || ask.status === "streaming";
  return (
    <div className="p-2">
      <div ref={root} role="dialog" aria-label="Quick Ask"
           className="rounded-2xl border border-border bg-surface text-fg shadow-2xl overflow-hidden focus-within:border-brand/60">
        {/* The window has no frame: this grip moves it (it stays where you leave it). */}
        {quick && <div className="app-drag flex justify-center pt-1.5 pb-0.5 cursor-move" title="Drag to move"
                       aria-label="Drag to move Quick Ask">
          <span className="h-1 w-10 rounded-full bg-border" />
        </div>}
        <form onSubmit={submit} className="flex items-center gap-2 px-4 pt-2 pb-2">
          <input ref={input} autoFocus value={question} onChange={(e) => setQuestion(e.target.value)}
                 aria-label="Ask" placeholder={`Ask ${name}…`}
                 className="flex-1 bg-transparent text-base outline-none focus-visible:outline-none placeholder:text-fg-subtle" />
          <button type="submit" disabled={!question.trim() || !connected}
                  className="rounded-lg bg-brand px-3 py-1.5 text-sm text-white disabled:opacity-40">Ask</button>
        </form>
        {quick && (
          <div className="flex flex-wrap gap-1.5 px-4 pb-2" aria-label="Context">
            <Chip label="Window" checked={ticked.window} disabled={!win || !!win.error}
                  detail={win ? (win.error || `${win.title || "(untitled)"}${win.app ? ` · ${win.app}` : ""}`) : "reading…"}
                  title={win?.error || "Send the active window's title and app"}
                  onChange={(v) => setTicked((t) => ({ ...t, window: v }))} />
            <Chip label="Selected text" checked={ticked.selection} disabled={!ctx?.selection}
                  detail={ctx ? (ctx.selection ? `${ctx.selection.length} chars: ${ctx.selection.slice(0, 60)}` : "none") : "reading…"}
                  title={ctx?.selection || ""}
                  onChange={(v) => setTicked((t) => ({ ...t, selection: v }))} />
            <Chip label="Screenshot" checked={ticked.screenshot} onChange={toggleShot}
                  detail={shooting ? "taking…" : ""} disabled={shooting}
                  title="Take a screenshot now (this box hides for a moment)" />
          </div>
        )}
        {shot && <div className="px-4 pb-2"><Screenshot src={shot} onCrop={setCrop} /></div>}
        {ask.status !== "idle" && (
          <div className="border-t border-border px-4 py-3 space-y-2">
            {busy && !ask.text && <p className="text-sm text-fg-subtle" role="status">
              {ask.tools.length ? `Working: ${ask.tools[ask.tools.length - 1]}…` : "Thinking…"}</p>}
            {ask.text && <div className="max-h-[45vh] overflow-y-auto text-sm prose-sm"><Markdown>{ask.text}</Markdown></div>}
            {ask.approval && <p role="alert" className="text-sm text-warning">This needs your approval. Open it in the full chat to answer.</p>}
            {ask.error && <p role="alert" className="text-sm text-danger">{ask.error}</p>}
            <div className="flex items-center gap-3 text-xs">
              {ask.sessionId && <button type="button" className="underline text-fg-soft hover:text-fg"
                                        onClick={() => quick?.openFull(ask.sessionId)}>Open in full chat</button>}
              {!busy && <button type="button" className="underline text-fg-subtle hover:text-fg"
                                onClick={() => setAsk(initialAsk)}>Dismiss</button>}
              <span className="ml-auto text-fg-subtle">Esc to hide</span>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
