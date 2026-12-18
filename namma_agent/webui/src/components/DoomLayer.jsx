// Phase 26.3: Doom's on-screen layer (/doom-layer). One of these fills each display, transparent
// and click-through; it draws the agent's own cursor gliding to each target, the target's outline,
// the "{name} is using your computer" border and Guide-mode ink. The window is content-protected,
// so none of this shows up in the screenshots the agent takes.
import { useEffect, useReducer, useRef, useState } from "react";
import { fetchConfig } from "../api.js";
import { CURSOR_IDLE_MS, arrowHead, initialLayer, landingEffect, reduceLayer } from "../doomlayer.js";

const BRAND = "rgb(var(--brand))";

function Pointer() {
  // A classic arrow pointer, in the brand colour with a white edge so it reads on any background.
  return (
    <svg width="22" height="26" viewBox="0 0 22 26" style={{ display: "block", filter: "drop-shadow(0 1px 2px rgba(0,0,0,.35))" }}>
      <path d="M2 2 L2 21 L7 16.5 L10.5 24 L14 22.5 L10.6 15 L17.5 15 Z" fill={BRAND} stroke="white" strokeWidth="1.6" strokeLinejoin="round" />
    </svg>
  );
}

function Landing({ effect, glide }) {
  if (!effect) return null;
  const delay = `${glide}ms`;
  if (effect.kind === "ripple") {
    return Array.from({ length: effect.count }, (_, i) => (
      <span key={i} data-testid="ripple" className="doom-ripple"
            style={{ animationDelay: `${glide + i * 160}ms`, borderColor: BRAND }} />
    ));
  }
  if (effect.kind === "caret") {
    return <span data-testid="caret" className="doom-caret" style={{ animationDelay: delay, background: BRAND }} />;
  }
  if (effect.kind === "scroll") {
    return (
      <span data-testid="scroll" className="doom-scroll" style={{ animationDelay: delay, color: BRAND }}>
        {effect.dir === "up" ? "▲" : "▼"}
      </span>
    );
  }
  return null;
}

function Cursor({ cursor, name }) {
  const [pos, setPos] = useState({ x: cursor.x, y: cursor.y, ms: 0 });
  const [faded, setFaded] = useState(false);
  useEffect(() => {
    setFaded(false);
    setPos({ x: cursor.x, y: cursor.y, ms: cursor.glide });
    const timers = [];
    if (cursor.action === "drag" && cursor.to) {
      // Land, then drag along to the drop point.
      timers.push(setTimeout(() => setPos({ x: cursor.to.x, y: cursor.to.y, ms: 400 }), cursor.glide + 120));
    }
    timers.push(setTimeout(() => setFaded(true), cursor.glide + CURSOR_IDLE_MS));
    return () => timers.forEach(clearTimeout);
  }, [cursor.seq]);   // eslint-disable-line react-hooks/exhaustive-deps
  const effect = landingEffect(cursor.action, cursor.amount);
  const shown = cursor.visible && !faded;
  return (
    <div data-testid="agent-cursor" aria-hidden="true"
         style={{ position: "absolute", left: 0, top: 0, transform: `translate(${pos.x}px, ${pos.y}px)`,
                  transition: `transform ${pos.ms}ms cubic-bezier(.25,.8,.25,1), opacity 300ms`,
                  opacity: shown ? 1 : 0, pointerEvents: "none", zIndex: 30 }}>
      <div key={cursor.seq} style={{ position: "absolute", left: 0, top: 0 }}>
        <Landing effect={effect} glide={pos.ms} />
      </div>
      <Pointer />
      <span className="doom-nametag" style={{ background: BRAND }}>
        {name}{cursor.label ? ` · ${cursor.label}` : ""}
      </span>
    </div>
  );
}

function Highlight({ h }) {
  const [on, setOn] = useState(true);
  useEffect(() => {
    setOn(true);
    const t = setTimeout(() => setOn(false), h.until);
    return () => clearTimeout(t);
  }, [h.seq]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!on) return null;
  return (
    <div data-testid="target-highlight" aria-hidden="true"
         style={{ position: "absolute", left: h.x - 3, top: h.y - 3, width: h.width + 6, height: h.height + 6,
                  border: `2px solid ${BRAND}`, borderRadius: 6, boxShadow: "0 0 0 4px rgb(var(--brand) / .18)",
                  pointerEvents: "none", zIndex: 20 }} />
  );
}

function Border({ label }) {
  return (
    <div data-testid="driving-border" aria-hidden="true" style={{ position: "absolute", inset: 0, pointerEvents: "none", zIndex: 10 }}>
      <div className="doom-border-frame" />
      {label && <div className="doom-border-label">{label}</div>}
    </div>
  );
}

function Remove({ onRemove, at }) {
  const bridge = window.nammaDesktop?.doomLayer;
  return (
    <button type="button" aria-label="Remove" className="doom-ink-x"
            style={{ position: "absolute", left: at.x, top: at.y, pointerEvents: "auto" }}
            onMouseEnter={() => bridge?.mouse(true)} onMouseLeave={() => bridge?.mouse(false)}
            onClick={() => { bridge?.mouse(false); onRemove(); }}>×</button>
  );
}

function Ink({ item, onRemove }) {
  const { kind, x, y, text } = item;
  if (kind === "arrow" && item.to) {
    const { x: x2, y: y2 } = item.to;
    return (
      <>
        <svg data-testid="ink-arrow" style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none", overflow: "visible" }}>
          <line x1={x} y1={y} x2={x2} y2={y2} stroke={BRAND} strokeWidth="4" strokeLinecap="round" />
          <polygon points={arrowHead(x, y, x2, y2, 18)} fill={BRAND} />
        </svg>
        {text && <span className="doom-ink-label" style={{ left: x, top: y + 8, background: BRAND }}>{text}</span>}
        <Remove onRemove={onRemove} at={{ x: x - 10, y: y - 26 }} />
      </>
    );
  }
  if (kind === "circle") {
    const r = item.r;
    return (
      <>
        <div data-testid="ink-circle" style={{ position: "absolute", left: x - r, top: y - r, width: 2 * r, height: 2 * r,
                                              border: `4px solid ${BRAND}`, borderRadius: "50%", pointerEvents: "none" }} />
        {text && <span className="doom-ink-label" style={{ left: x - r, top: y + r + 6, background: BRAND }}>{text}</span>}
        <Remove onRemove={onRemove} at={{ x: x + r * 0.7, y: y - r * 0.7 - 20 }} />
      </>
    );
  }
  if (kind === "note") {
    return (
      <div data-testid="ink-note" className="doom-ink-note" style={{ left: x, top: y }}>
        {text}
        <Remove onRemove={onRemove} at={{ x: -10, y: -10 }} />
      </div>
    );
  }
  if (kind === "text") {
    return (
      <div data-testid="ink-text" className="doom-ink-label" style={{ left: x, top: y, background: BRAND, fontSize: 15 }}>
        {text}
        <Remove onRemove={onRemove} at={{ x: -10, y: -14 }} />
      </div>
    );
  }
  // pointer: "here"
  return (
    <>
      <span data-testid="ink-pointer" className="doom-ink-pointer" style={{ left: x, top: y, background: BRAND }} />
      {text && <span className="doom-ink-label" style={{ left: x + 16, top: y + 10, background: BRAND }}>{text}</span>}
      <Remove onRemove={onRemove} at={{ x: x + 10, y: y - 30 }} />
    </>
  );
}

export default function DoomLayer() {
  const [state, dispatch] = useReducer(reduceLayer, initialLayer);
  const [name, setName] = useState("");
  const stateRef = useRef(state);
  stateRef.current = state;

  useEffect(() => {
    document.documentElement.classList.add("quick-ask", "doom-layer");
    fetchConfig().then((c) => c?.assistant_name && setName(c.assistant_name)).catch(() => {});
    const off = window.nammaDesktop?.onEvent?.((ev) => { if (ev?.type === "layer") dispatch(ev); });
    return () => { if (typeof off === "function") off(); };
  }, []);

  return (
    <div style={{ position: "fixed", inset: 0, overflow: "hidden", pointerEvents: "none" }}>
      {state.border.on && <Border label={state.border.label} />}
      {state.ink.map((item) => (
        <Ink key={item.id} item={item} onRemove={() => dispatch({ op: "remove-ink", id: item.id })} />
      ))}
      {state.highlight && <Highlight h={state.highlight} />}
      {state.cursor && <Cursor cursor={state.cursor} name={name} />}
    </div>
  );
}
