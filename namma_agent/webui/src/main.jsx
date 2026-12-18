import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import QuickAsk from "./components/QuickAsk.jsx";
import NudgeCard from "./components/NudgeCard.jsx";
import VoiceOrb from "./components/VoiceOrb.jsx";
import DoomPanel from "./components/DoomPanel.jsx";
import DoomLayer from "./components/DoomLayer.jsx";
import { Agentation } from "agentation";
import { installClickSounds } from "./sounds.js";
import "highlight.js/styles/github.css";
// Imperium's display face (OFL-1.1). Only the Latin 600 weight; the browser
// fetches it only when an Imperium heading actually uses it.
import "@fontsource/cinzel/latin-600.css";
// JetBrains Mono (OFL-1.1) — the mono stack's first choice, bundled so code
// blocks and inline code render identically on machines without it installed.
// Only Latin 400 + 600; the browser fetches the file for the weights in use.
import "@fontsource/jetbrains-mono/latin-400.css";
import "@fontsource/jetbrains-mono/latin-600.css";
import "./index.css";

// Hermes-style: a soft tick on every button press (Settings → Notifications).
installClickSounds();

// Phase 19.1: the desktop's Quick Ask overlay window loads /quick — just the ask
// box, no app shell.
const quick = window.location.pathname === "/quick";
// Phase 20.7: the desktop's nudge card window loads /nudge — just the card.
const nudge = window.location.pathname === "/nudge";
// Phase 22.3: the desktop's voice orb window ("Hey <name>") loads /orb.
const orb = window.location.pathname === "/orb";
// Phase 26.2: Doom's panel window loads /doom.
const doom = window.location.pathname === "/doom";
// Phase 26.3: Doom's on-screen layer (one window per display) loads /doom-layer.
const layer = window.location.pathname === "/doom-layer";

createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    {quick ? <QuickAsk /> : nudge ? <NudgeCard /> : orb ? <VoiceOrb /> : doom ? <DoomPanel />
      : layer ? <DoomLayer /> : <App />}
    {!quick && !nudge && !orb && !doom && !layer && __NAMMA_AGENTATION__ && <Agentation />}
  </React.StrictMode>
);
