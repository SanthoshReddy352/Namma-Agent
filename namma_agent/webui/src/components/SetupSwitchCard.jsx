import { useContext, useState } from "react";
import { IconSettings } from "@tabler/icons-react";
import { ChatModeContext, ChatSendContext } from "../chatContexts.js";

// Phase 15.1: "set up Telegram" asked in Agent mode. Setup mode has the live
// setup state, the setup tools and secure key fields, so one tap switches the
// composer to Setup and sends the same message there.
export default function SetupSwitchCard({ source }) {
  let card = null;
  try { card = JSON.parse(source); } catch { card = null; }
  const send = useContext(ChatSendContext);
  const setMode = useContext(ChatModeContext);
  const [done, setDone] = useState(false);
  if (!card || !card.text) return null;
  const canSwitch = !!send && !!setMode && !done;

  function go() {
    if (!canSwitch) return;
    setDone(true);
    setMode("setup");
    send(card.text, [], { mode: "setup" });
  }

  return (
    <div className="my-2 flex flex-wrap items-center gap-3 rounded-xl border border-border bg-surface px-3 py-2.5"
         data-testid="setup-switch-card">
      <IconSettings size={18} stroke={1.8} aria-hidden="true" className="shrink-0 text-accent" />
      <p className="min-w-0 flex-1 text-sm text-fg">
        {card.service ? <>Setting up <strong>{card.service}</strong>? </> : null}
        Setup mode shows what's connected, adds it for you, and asks for keys in a secure field.
      </p>
      <button type="button" onClick={go} disabled={!canSwitch}
              className="shrink-0 rounded-md bg-brand px-2.5 py-1 text-sm text-white disabled:opacity-50">
        {done ? "Switched to Setup mode" : "Switch to Setup mode"}
      </button>
    </div>
  );
}
