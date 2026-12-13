import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import QuickAsk from "./components/QuickAsk.jsx";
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

createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    {quick ? <QuickAsk /> : <App />}
    {!quick && __NAMMA_AGENTATION__ && <Agentation />}
  </React.StrictMode>
);
