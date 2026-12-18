// The only bridge between the page and the shell: `window.nammaDesktop`.
// contextIsolation is on, the renderer has no Node, and every call is a narrow
// IPC message the main process validates. The web UI feature-detects this object
// (webui/src/desktop.js), so the same build runs in a browser tab unchanged.
"use strict";

const { contextBridge, ipcRenderer } = require("electron");

// Shell → page events (deep links, tray "New chat", notification clicks). They
// can arrive before the app has mounted and subscribed, so buffer until then.
const listeners = new Set();
const pending = [];
ipcRenderer.on("desktop:event", (_e, ev) => {
  if (listeners.size === 0) { pending.push(ev); return; }
  for (const cb of listeners) { try { cb(ev); } catch { /* one bad listener can't block others */ } }
});

contextBridge.exposeInMainWorld("nammaDesktop", {
  platform: process.platform,
  // Window chrome: native min/max/close are drawn over the page's 34px band; the
  // page tells us its colours so they blend in (and the window background
  // matches the theme on the next launch, with no light flash).
  setTitleBarOverlay: (opts) => ipcRenderer.send("titlebar:set", opts),
  notify: (opts) => ipcRenderer.invoke("notify", opts),
  openExternal: (url) => ipcRenderer.invoke("open-external", url),
  getAutostart: () => ipcRenderer.invoke("autostart:get"),
  setAutostart: (on) => ipcRenderer.invoke("autostart:set", !!on),
  checkForUpdates: () => ipcRenderer.invoke("update:check"),
  installUpdate: () => ipcRenderer.invoke("update:install"),
  appInfo: () => ipcRenderer.invoke("app:info"),
  revealLogs: () => ipcRenderer.invoke("logs:reveal"),
  // Where the agent runs (this computer / a hosted agent) and phones through the desktop.
  host: {
    info: () => ipcRenderer.invoke("host:info"),
    // "local" | "hosted" (the saved hosted agent, or set one up) | "configure" (set up / change) | "forget"
    change: (mode) => ipcRenderer.invoke("host:change", ["local", "hosted", "configure", "forget"].includes(mode) ? mode : "configure"),
  },
  phones: {
    set: (on, port) => ipcRenderer.invoke("relay:set", !!on, Number(port) || 0),
    pairing: () => ipcRenderer.invoke("relay:pairing"),
  },
  // Quick Ask overlay (Phase 19): only its own window may use these; the shell checks.
  quick: {
    hide: () => ipcRenderer.invoke("quick:hide"),
    resize: (h) => ipcRenderer.invoke("quick:resize", Number(h) || 0),
    compose: (ticked) => ipcRenderer.invoke("quick:compose", { window: !!ticked?.window, selection: !!ticked?.selection }),
    screenshot: () => ipcRenderer.invoke("quick:screenshot"),
    openFull: (sessionId) => ipcRenderer.invoke("quick:open-full", String(sessionId || "")),
    settings: () => ipcRenderer.invoke("quick:settings"),
    set: (opts) => ipcRenderer.invoke("quick:set", {
      ...(typeof opts?.shortcut === "string" ? { shortcut: opts.shortcut } : {}),
      ...(typeof opts?.selection === "boolean" ? { selection: opts.selection } : {}) }),
  },
  // Doom's shortcut (Phase 26.1): Settings → Behavior. The shell checks the sender.
  doom: {
    settings: () => ipcRenderer.invoke("doom:settings"),
    // 26.12: "Check my setup"'s PC parts, run on this PC (the local engine, or the hands).
    check: (parts) => ipcRenderer.invoke("doom:check", Array.isArray(parts) ? parts.map(String) : null),
    set: (opts) => ipcRenderer.invoke("doom:set", {
      ...(typeof opts?.enabled === "boolean" ? { enabled: opts.enabled } : {}),
      ...(typeof opts?.shortcut === "string" ? { shortcut: opts.shortcut } : {}),
      ...(["toggle", "hold"].includes(opts?.trigger) ? { trigger: opts.trigger } : {}) }),
  },
  // Doom's panel (Phase 26.2): only its own window may use these; the shell checks.
  doomPanel: {
    hide: () => ipcRenderer.invoke("doom:hide"),
    typing: (on) => ipcRenderer.invoke("doom:typing", !!on),
    state: (phase) => ipcRenderer.invoke("doom:state", String(phase || "")),
    resize: (h) => ipcRenderer.invoke("doom:resize", Number(h) || 0),
    openFull: (sessionId) => ipcRenderer.invoke("doom:open-full", String(sessionId || "")),
  },
  // Doom's on-screen layer (Phase 26.3): clicks only while the pointer is over an ink ×.
  doomLayer: {
    mouse: (on) => ipcRenderer.invoke("layer:mouse", !!on),
  },
  // The voice orb (Phase 22.3): only its own window may use these; the shell checks.
  orb: {
    hide: () => ipcRenderer.invoke("orb:hide"),
    openFull: (sessionId) => ipcRenderer.invoke("orb:open-full", String(sessionId || "")),
    // 26.8: a task on the screen goes to Doom's panel; false when Doom is off.
    toDoom: (text) => ipcRenderer.invoke("orb:to-doom", String(text || "").slice(0, 2000)),
  },
  // The wake word's on/off (Settings → Voice); the tray has the same switch.
  wake: {
    status: () => ipcRenderer.invoke("wake:status"),
    set: (on) => ipcRenderer.invoke("wake:set", !!on),
  },
  // The nudge card (Phase 20.7): only its own window may use these; the shell checks.
  nudge: {
    current: () => ipcRenderer.invoke("nudge:current"),
    close: () => ipcRenderer.invoke("nudge:close"),
    hold: () => ipcRenderer.invoke("nudge:hold"),
    resize: (h) => ipcRenderer.invoke("nudge:resize", Number(h) || 0),
    open: (route) => ipcRenderer.invoke("nudge:open", String(route || "/")),
  },
  onEvent: (cb) => {
    if (typeof cb !== "function") return () => {};
    listeners.add(cb);
    while (pending.length) { const ev = pending.shift(); try { cb(ev); } catch { /* ignore */ } }
    return () => listeners.delete(cb);
  },
  // Boot pages (splash / error) only; the main process ignores these from the app.
  boot: {
    info: () => ipcRenderer.invoke("boot:info"),
    retry: () => ipcRenderer.invoke("boot:retry"),
    quit: () => ipcRenderer.invoke("boot:quit"),
    connect: (opts) => ipcRenderer.invoke("boot:connect", opts),
    sshDefaults: () => ipcRenderer.invoke("boot:ssh-defaults"),
    back: () => ipcRenderer.invoke("boot:back"),
    canGoBack: () => ipcRenderer.invoke("boot:can-go-back"),
    pickKey: () => ipcRenderer.invoke("boot:pick-key"),
    useLocal: () => ipcRenderer.invoke("boot:use-local"),
    useHosted: () => ipcRenderer.invoke("boot:use-hosted"),
    forgetHosted: () => ipcRenderer.invoke("boot:forget-hosted"),
    change: () => ipcRenderer.invoke("boot:change"),
  },
});
