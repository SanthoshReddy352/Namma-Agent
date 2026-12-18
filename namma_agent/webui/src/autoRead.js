// "Read replies aloud" — the phone's switch (Chat menu / Settings → Voice) on
// the desktop composer. While it is on, each new reply is read as it is being
// written, starting with the first finished sentence; the bar above the
// composer pauses or stops it (Stop ends it for that reply only, as on the
// phone). Talking (the mic) or opening another chat stops the reading.
import { useCallback, useEffect, useRef, useState } from "react";
import { readReplyAloud } from "./voice.js";

export const READ_REPLIES_KEY = "namma-read-replies";

export function loadReadReplies() {
  try { return localStorage.getItem(READ_REPLIES_KEY) === "1"; } catch { return false; }
}

export function saveReadReplies(on) {
  try { localStorage.setItem(READ_REPLIES_KEY, on ? "1" : "0"); } catch { /* private mode */ }
}

const IDLE = { speaking: false, paused: false, index: 0, total: 0 };

/**
 * @param {boolean} enabled    the switch (off while hands-free mode reads replies itself)
 * @param {Array}   messages   the open chat's messages
 * @param {boolean} streaming  a turn is running in this chat
 * @param {string}  chatKey    the open chat (switching stops the reading)
 */
export function useAutoRead({ enabled, messages, streaming, chatKey }) {
  const [state, setState] = useState(IDLE);
  const readerRef = useRef(null);
  const forRef = useRef(null);      // the reply being (or last) auto-read
  const armedRef = useRef(false);   // a turn started while the switch was on
  const last = messages && messages.length ? messages[messages.length - 1] : null;
  const live = last && last.role === "assistant" ? last : null;
  const text = live && typeof live.content === "string" ? live.content : "";

  const stop = useCallback(() => {
    const r = readerRef.current;
    readerRef.current = null;
    r?.stop();
    setState(IDLE);
  }, []);

  useEffect(() => { if (streaming && enabled) armedRef.current = true; }, [streaming, enabled]);

  // Start on a reply that is being written while the switch is on (or that
  // arrived whole for a turn that started while it was on).
  useEffect(() => {
    if (!enabled || !live || forRef.current === live.id) return;
    if (!streaming && !armedRef.current) return;
    armedRef.current = false;
    forRef.current = live.id;
    const r = readReplyAloud({ onChange: (s) => { if (readerRef.current === r) setState(s); } });
    readerRef.current = r;
  }, [enabled, live?.id, streaming]);

  // Feed it the reply as it grows; the turn ending finishes it.
  useEffect(() => {
    const r = readerRef.current;
    if (r && live && forRef.current === live.id) r.feed(text, !streaming);
  }, [text, streaming, live?.id]);

  // Another chat, the switch turned off, or leaving the chat: stop reading.
  // (A new chat getting its id mid-reply is the same chat: keep reading.)
  const liveIdRef = useRef(null);
  liveIdRef.current = live?.id ?? null;
  const keyRef = useRef(chatKey);
  useEffect(() => {
    if (keyRef.current === chatKey) return;
    keyRef.current = chatKey;
    if (forRef.current && forRef.current === liveIdRef.current) return;
    armedRef.current = false;
    forRef.current = null;
    stop();
  }, [chatKey, stop]);
  useEffect(() => stop, [stop]);
  useEffect(() => { if (!enabled) { armedRef.current = false; stop(); } }, [enabled, stop]);

  return {
    ...state,
    pause: () => readerRef.current?.pause(),
    resume: () => readerRef.current?.resume(),
    stop,
  };
}
