// Namma Agent desktop — the Electron main process (Phase 9 W3).
//
// Lifecycle: single instance → splash → start the Python backend on a free
// localhost port (NAMMA_DESKTOP=1, per-launch token) → wait for /api/health →
// load the web UI → stop the backend cleanly on quit.
//
// The window has no native title bar: the page draws a 34px band and Windows'
// own min/max/close are overlaid on it (titleBarOverlay), coloured to match the
// theme via window.nammaDesktop.setTitleBarOverlay (webui/src/desktop.js).
"use strict";

const { app, BrowserWindow, Menu, Notification, Tray, clipboard, desktopCapturer, dialog, globalShortcut, ipcMain,
  nativeImage, nativeTheme, powerMonitor, protocol, safeStorage, screen, session, shell } = require("electron");
const fs = require("fs");
const path = require("path");
const http = require("http");
const pages = require("./pages");

// Boot pages are served on namma-page:// (see pages.js); the scheme has to be
// registered before the app is ready.
pages.registerPageScheme(protocol);

const { Backend, locate, pickPort, request: backendRequest } = require("./backend");
const { RemoteBackend, pairRemote, call: callUrl } = require("./remote");
const { SshTunnel, parseTarget, targetString, defaultKeys, findSsh } = require("./ssh");
const { PhoneRelay, DEFAULT_PORT: RELAY_PORT } = require("./relay");
const { classifyFailure, altUrlsFrom, routeOrder, routeKey, bootMode, retryDelay } = require("./hosted");
const handsLogic = require("./hands");
const { Bus } = require("./bus");
const { PROTOCOL, findDeepLink, parseDeepLink, safeRoute } = require("./deeplink");
const { Store } = require("./store");
const { createUpdater } = require("./updater");
const { LEGACY_DEV_SHORTCUTS, STRAY_SHORTCUTS, toastIdentity } = require("./toast");
const { attachContextMenu } = require("./contextMenu");
const { shellKeyAction } = require("./keys");
const windowState = require("./windowState");
const quickAsk = require("./quickask");
const doom = require("./doom");
const doomLayer = require("./doomlayer");
const nudgeCard = require("./nudgecard");
const voiceOrb = require("./voiceorb");
const capture = require("./capture");

// Wayland: global shortcuts go through the desktop's GlobalShortcuts portal (19.3).
for (const [k, v] of quickAsk.linuxShortcutPlan().switches) app.commandLine.appendSwitch(k, v);

const TITLEBAR_HEIGHT = 34;
const LOGIN_ITEM_NAME = "NammaAgent";   // same value name the backend's autostart writes
const RESOURCES = path.join(__dirname, "..", "resources");
const REPO_ROOT = path.resolve(__dirname, "..", "..");

// Scratch/dev isolation: a different userData keeps test runs away from the
// real profile (window state, Chromium storage, backend data).
if (process.env.NAMMA_DESKTOP_USER_DATA) app.setPath("userData", process.env.NAMMA_DESKTOP_USER_DATA);
// Toast identity (src/toast.js): a fixed AUMID + toast-activator CLSID per
// build. Development runs use their own pair, so Windows never mixes a dev
// run's name into the installed app's toasts and Start entry, and a fixed CLSID
// stops Electron from writing its own "Electron.lnk" for our AUMID.
const TOAST = toastIdentity(app.isPackaged);
if (process.platform === "win32") {
  app.setAppUserModelId(TOAST.aumid);
  try { if (typeof app.setToastActivatorCLSID === "function") app.setToastActivatorCLSID(TOAST.clsid); }
  catch (e) { /* logged once the log dir is known */ process.nextTick(() => log(`toast clsid: ${e.message}`)); }
}

const startMenuDir = () => path.join(app.getPath("appData"), "Microsoft", "Windows", "Start Menu", "Programs");

// Remove shortcuts Electron wrote on its own for OUR AUMID ("Electron.lnk" in
// a dev run). Two shortcuts for one AUMID make Windows pick either name.
function removeStrayShortcuts() {
  if (process.platform !== "win32") return;
  for (const name of STRAY_SHORTCUTS) {
    const p = path.join(startMenuDir(), name);
    try {
      if (fs.existsSync(p) && shell.readShortcutLink(p).appUserModelId === TOAST.aumid) {
        fs.unlinkSync(p);
        log(`removed stray ${name}`);
      }
    } catch (e) { log(`stray shortcut ${name}: ${e.message}`); }
  }
}

// Windows names and badges a toast from the Start-menu shortcut carrying the
// app's AUMID, and Electron also wants the toast-activator CLSID on it.
//  - Release: the installer made "Namma Agent.lnk"; add the CLSID to it (or
//    create it for a copy that wasn't installed).
//  - Dev: our own "Namma Agent (Dev).lnk" with the brand icon.
function ensureToastShortcut() {
  if (process.platform !== "win32") return;
  const dir = startMenuDir();
  const target = path.join(dir, TOAST.shortcut);
  try {
    if (!app.isPackaged) {
      // "(dev)" → "(Dev)": NTFS keeps a file's old casing on overwrite, so
      // delete the legacy name first.
      for (const old of LEGACY_DEV_SHORTCUTS) {
        const p = path.join(dir, old);
        if (fs.existsSync(p)) fs.unlinkSync(p);
      }
    }
    const props = {
      target: process.execPath,
      args: app.isPackaged ? "" : `"${app.getAppPath()}"`,
      appUserModelId: TOAST.aumid,
      toastActivatorClsid: TOAST.clsid,
      icon: app.isPackaged ? process.execPath : path.join(RESOURCES, "icon.ico"),
      iconIndex: 0,
      description: app.isPackaged ? "Namma Agent" : "Namma Agent (development run)",
    };
    let ok;
    if (app.isPackaged && fs.existsSync(target)) {
      // Keep the installer's shortcut; only add the identity it lacks.
      ok = shell.writeShortcutLink(target, "update", { appUserModelId: TOAST.aumid, toastActivatorClsid: TOAST.clsid });
    } else {
      ok = shell.writeShortcutLink(target, "create", props);
    }
    if (!ok) log(`toast shortcut: writeShortcutLink failed for ${TOAST.shortcut}`);
  } catch (e) { log(`toast shortcut: ${e.message}`); }
  removeStrayShortcuts();
}

// ── single instance ─────────────────────────────────────────────────────────
if (!app.requestSingleInstanceLock()) {
  app.quit();
  process.exit(0);
}

// A bug in a handler should be logged, not crash the shell or pop a dialog.
process.on("uncaughtException", (err) => { try { log(`uncaught: ${err && err.stack || err}`); } catch { /* ignore */ } });
process.on("unhandledRejection", (err) => { try { log(`unhandled rejection: ${err && err.stack || err}`); } catch { /* ignore */ } });

const userData = app.getPath("userData");
const logDir = path.join(userData, "logs");
const store = new Store(path.join(userData, "desktop-settings.json"), {
  closeToTray: true,
  port: null,
  theme: { bg: "#f6f8fc", fg: "#10131a", band: "#f6f8fc" },
  assistantName: "Namma Agent",
  trayHintShown: false,
  quickAsk: { shortcut: quickAsk.DEFAULT_SHORTCUT, selection: true },
  doom: { ...doom.DEFAULTS },
});

let win = null;
let tray = null;
let backend = null;
let bus = null;
// 26.11: Doom's local hands while a hosted agent is the brain (a hands-only backend + its bus).
let hands = null;
let handsBus = null;
let tunnel = null;      // SshTunnel in hosted mode over SSH
let relay = null;       // PhoneRelay: phones on the LAN → the hosted agent
let quitting = false;
let bootError = null;
let bootFailure = null;   // "auth" (reconfigure) | "unreachable" (keep retrying) after a hosted boot fails
// Automatic reconnect to a saved hosted agent that can't be reached right now.
const reconnect = { attempt: 0, timer: null, nextAt: 0 };
let watchdog = null;      // runtime health check + route failover in hosted mode
let pendingLink = findDeepLink(process.argv);
const startHidden = process.argv.includes("--hidden");

function log(msg) {
  try {
    fs.mkdirSync(logDir, { recursive: true });
    fs.appendFileSync(path.join(logDir, "desktop.log"), `${new Date().toISOString()} ${msg}\n`);
  } catch { /* best-effort */ }
}

const appName = () => store.get("assistantName") || "Namma Agent";
const getWindow = () => (win && !win.isDestroyed() ? win : null);
const pagesUrl = (file, extra = {}) => {
  const t = store.get("theme") || {};
  const q = new URLSearchParams({ bg: t.bg || "", fg: t.fg || "", name: appName(), ...extra });
  return pages.pageUrl(file, q.toString());
};
const isBootPage = (wc) => pages.isPageUrl(wc.getURL() || "");
const isAppUrl = (url) => {
  if (!backend || !backend.port || typeof url !== "string") return false;
  return url === backend.url || url.startsWith(`${backend.url}/`);
};

// ── hosted agent (Phase 8) ──────────────────────────────────────────────────
// Two modes. "This computer" (default): the local engine does the work here.
// "Hosted agent": the desktop is only an interface to an agent running
// elsewhere (an Oracle Cloud / VPS box); nothing runs on this machine.
// `remote` = {via: "ssh"|"direct", url, ssh: {target, keyFile, remotePort},
//             token (sealed with the OS keychain via safeStorage), deviceId, name}.

function sealToken(token) {
  try {
    if (safeStorage.isEncryptionAvailable()) return { sealed: safeStorage.encryptString(token).toString("base64") };
  } catch (e) { log(`safeStorage: ${e.message}`); }
  return { plain: token };
}

function openToken(t) {
  if (!t) return "";
  if (t.plain) return t.plain;
  try { return safeStorage.decryptString(Buffer.from(t.sealed, "base64")); } catch { return ""; }
}

function remoteConfig() {
  const r = store.get("remote");
  if (!r || !(r.url || (r.ssh && r.ssh.target))) return null;
  const token = openToken(r.token);
  return token ? { ...r, token } : null;
}

const isRemote = () => !!(backend && backend.remote);
// The saved hosted profile is kept while you use "This computer"; hostMode says which one boots.
const hostedMode = () => bootMode({ hostMode: store.get("hostMode"), remote: store.get("remote") });
const savedTarget = (r = store.get("remote")) => (r ? (r.via === "ssh" && r.ssh ? r.ssh.target : r.url) : "");

function showConnect(extra = {}) {
  const w = getWindow();
  if (w) w.loadURL(pagesUrl("connect.html", extra));
  showWindow();
}

// ── window ──────────────────────────────────────────────────────────────────

function createWindow() {
  const displays = screen.getAllDisplays().map((d) => d.workArea);
  const bounds = windowState.restoreBounds(store.get("window"), displays, screen.getPrimaryDisplay().workArea);
  const theme = store.get("theme") || {};
  win = new BrowserWindow({
    x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height,
    minWidth: windowState.MIN.width, minHeight: windowState.MIN.height,
    show: false,
    title: appName(),
    icon: path.join(RESOURCES, process.platform === "win32" ? "icon.ico" : "icon.png"),
    backgroundColor: theme.bg || "#f6f8fc",
    titleBarStyle: "hidden",
    titleBarOverlay: { color: theme.band || theme.bg || "#f6f8fc", symbolColor: theme.fg || "#10131a", height: TITLEBAR_HEIGHT },
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: true,
    },
  });
  windowState.track(win, store);
  // Right-click: spelling suggestions, Add to dictionary, edit actions, links.
  attachContextMenu(win, { Menu, shell, clipboard });
  if (bounds.maximized) win.maximize();

  win.once("ready-to-show", () => { if (!startHidden) win.show(); });
  win.on("close", (e) => {
    if (quitting || !store.get("closeToTray") || !tray) return;
    e.preventDefault();
    win.hide();
    if (!store.get("trayHintShown") && Notification.isSupported()) {
      store.set("trayHintShown", true);
      new Notification({ title: appName(), body: "Still running in the tray. Right-click the tray icon to quit.",
        icon: path.join(RESOURCES, "icon.png") }).show();
    }
  });

  const wc = win.webContents;
  // Links: our own pages stay in-app; everything else opens in the browser.
  wc.setWindowOpenHandler(({ url }) => {
    if (isAppUrl(url)) {
      return { action: "allow", overrideBrowserWindowOptions: { autoHideMenuBar: true, icon: path.join(RESOURCES, "icon.png") } };
    }
    if (/^https?:\/\//i.test(url) || /^mailto:/i.test(url)) shell.openExternal(url);
    return { action: "deny" };
  });
  wc.on("will-navigate", (e, url) => {
    if (isAppUrl(url) || pages.isPageUrl(url)) return;
    e.preventDefault();
    if (/^https?:\/\//i.test(url)) shell.openExternal(url);
  });
  // DevTools and reload only; editing keys (paste included) are left to the page.
  wc.on("before-input-event", (e, input) => {
    const action = shellKeyAction(input, { packaged: app.isPackaged, devtoolsEnv: !!process.env.NAMMA_DESKTOP_DEVTOOLS,
      bootPage: isBootPage(wc) });
    if (action === "devtools") { wc.toggleDevTools(); e.preventDefault(); }
    else if (action === "reload") { wc.reload(); e.preventDefault(); }
  });
  wc.on("render-process-gone", (_e, d) => {
    log(`renderer gone: ${d.reason}`);
    if (!quitting && d.reason !== "clean-exit" && backend && backend.alive()) wc.loadURL(`${backend.url}/`);
  });
  wc.on("page-title-updated", (_e, title) => {
    // The web UI sets document.title from the configured assistant name.
    if (tray && title) tray.setToolTip(title);
  });
  return win;
}

function showWindow() {
  const w = getWindow();
  if (!w) return;
  if (w.isMinimized()) w.restore();
  w.show();
  w.focus();
}

function toggleWindow() {
  const w = getWindow();
  if (!w) return;
  if (w.isVisible() && w.isFocused()) w.hide(); else showWindow();
}

// ── Quick Ask overlay (Phase 19.1/19.2) ──────────────────────────────────────
// A second window: frameless, transparent, always on top, in the top third of the
// display the cursor is on. It loads the web UI's /quick page. The context (active
// window, selected text) is read when it opens, before it takes focus, and stays
// here until the page asks to compose a ticked chip into the question.
let quickWin = null;
let quickCtx = null;
let quickHeight = quickAsk.MIN_HEIGHT;
let quickShortcut = { ok: false, accelerator: "", error: "not registered yet" };

const getQuick = () => (quickWin && !quickWin.isDestroyed() ? quickWin : null);
const isQuickSender = (e) => { const q = getQuick(); return !!q && e.sender === q.webContents; };
const quickSettings = () => ({ shortcut: quickAsk.DEFAULT_SHORTCUT, selection: true, ...(store.get("quickAsk") || {}) });

function cursorWorkArea() {
  return screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea;
}

/** Where Quick Ask opens: where the user last left it (still on a screen), else centred. */
function quickBounds() {
  return quickAsk.placeOverlay(cursorWorkArea(), quickHeight, store.get("quickAskPosition"),
    screen.getAllDisplays().map((d) => d.workArea));
}

function createQuickWindow() {
  if (getQuick() || !backend || !backend.url) return getQuick();
  const b = quickBounds();
  quickWin = new BrowserWindow({
    ...b, show: false, frame: false, transparent: true, resizable: false, movable: true,
    alwaysOnTop: true, skipTaskbar: true, fullscreenable: false, minimizable: false, maximizable: false,
    hasShadow: false, backgroundColor: "#00000000", title: `${appName()} — Quick Ask`,
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  quickWin.setAlwaysOnTop(true, "floating");
  // Dragged by its grip: remember the spot for next time.
  quickWin.on("moved", () => {
    const q = getQuick();
    if (q) { const { x, y } = q.getBounds(); store.set("quickAskPosition", { x, y }); }
  });
  quickWin.on("blur", () => { if (!quickWin.__capturing) hideQuick(); });   // a click outside hides it
  quickWin.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url) && !isAppUrl(url)) shell.openExternal(url);
    return { action: "deny" };
  });
  quickWin.webContents.on("will-navigate", (e) => e.preventDefault());
  quickWin.loadURL(`${backend.url}/quick`);
  quickWin.on("closed", () => { quickWin = null; quickCtx = null; });
  return quickWin;
}

function hideQuick() {
  const q = getQuick();
  quickCtx = null;                       // what was read is dropped with the overlay
  if (q && q.isVisible()) q.hide();
}

async function openQuick() {
  const q = getQuick() || createQuickWindow();
  if (!q) { showWindow(); return; }      // still booting: the full window says why
  if (q.isVisible()) { hideQuick(); return; }
  q.setBounds(quickBounds());
  quickCtx = null;
  q.webContents.send("desktop:event", { type: "quick-open" });
  q.showInactive();                      // shown, but the user's app keeps focus while we read it
  const settings = quickSettings();
  try {
    quickCtx = await capture.captureContext({ clipboard, ClipboardItem: require("electron").ClipboardItem,
      selection: settings.selection !== false });
  } catch (e) {
    log(`quick ask context: ${e.message}`);
    quickCtx = { window: { error: "couldn't read it" }, selection: "" };
  }
  const live = getQuick();
  if (!live || !live.isVisible()) return;
  live.webContents.send("desktop:event", { type: "quick-context", window: quickCtx.window, selection: quickCtx.selection });
  live.show();
  live.focus();
}

function applyQuickShortcut(wanted, { ignoreDoom = false } = {}) {
  const prev = quickShortcut.ok ? quickShortcut.accelerator : null;
  const held = !ignoreDoom && doomShortcut.ok ? [{ accelerator: doomShortcut.accelerator, error: "used-by-doom" }] : [];
  const res = quickAsk.registerShortcut(globalShortcut, wanted, () => {
    // Holding Doom's chord can fire a nested one (26.1): never open Quick Ask then.
    if (doomState.chordHeld || doomState.holdDownAt != null || Date.now() - doomState.lastPressAt < doom.REPEAT_MS) {
      log("quick ask: ignored while Doom's shortcut is held");
      return;
    }
    openQuick();
  }, prev, held);
  if (res.ok) {
    quickShortcut = res;
    store.set("quickAsk", { ...quickSettings(), shortcut: res.accelerator });
  } else if (!quickShortcut.ok) {
    quickShortcut = res;
  }
  log(`quick ask shortcut ${res.accelerator}: ${res.ok ? "registered" : res.error}`);
  return res;
}

// ── Doom (Phase 26): the shortcut and the other ways in (26.1) ──────────────
// One press (toggle) opens the panel and listens, the next sends, a press while a run is
// going stops it. Hold to talk (D-26): the press opens and listens; the backend watches the
// chord and reports the release as desktop_doom {event: "key_up"}. The panel (26.2) and the
// run (26.7) aren't built yet, so what a press would do is shown as a notification; Doom is
// off by default until they are.
let doomShortcut = { ok: false, accelerator: "", error: "off" };
let doomMoved = null;                    // {from, reason} when migration put Doom elsewhere
let doomLayout = null;                   // /api/doom/keyboard: which keys AltGr types here
// chordHeld: true from a press until the backend reports the chord released (null: no watcher).
const doomState = { phase: "closed", lastPressAt: -Infinity, holdDownAt: null, holdTimer: null, chordHeld: null };
const doomSettings = () => doom.settingsFrom(store.get("doom"));
const quickAccel = () => (quickShortcut.ok ? quickShortcut.accelerator : quickSettings().shortcut);
const doomHoldAvailable = () => process.platform === "win32" && !isRemote() && !!(backend && backend.url);
/** Where Doom's local pieces go (frames, the layer): the local engine, or with a hosted brain
 *  the hands-only backend on this PC (26.11). null when there's none. */
const doomHost = () => (isRemote() ? (hands && hands.alive() && hands.port ? hands : null)
  : (backend && backend.url ? backend : null));

let doomTipTimer = null;
/** The tray tooltip says what Doom is doing for a few seconds. */
function doomTip(body) {
  log(`doom: ${body}`);
  if (tray) tray.setToolTip(`Doom — ${body}`.slice(0, 120));
  clearTimeout(doomTipTimer);
  doomTipTimer = setTimeout(refreshTray, 4000);
}

// ── the on-screen layer (26.3): /doom-layer, one click-through window per display ──
// The agent's cursor, the target it's about to act on, the "using your computer" border and
// Guide-mode ink. Made on the first layer event, closed after a minute with nothing on screen,
// rebuilt when displays come, go or change scale. Content-protected: never in the agent's frames.
const layerWins = new Map();             // display id → {win, key}
const layerRoute = { cursorOn: null };
let layerBorderOn = false;
let layerIdleTimer = null;
const liveLayer = (id) => { const l = layerWins.get(String(id)); return l && !l.win.isDestroyed() ? l.win : null; };
const isLayerSender = (e) => [...layerWins.values()].some((l) => !l.win.isDestroyed() && e.sender === l.win.webContents);
const layerCtx = () => ({
  displays: screen.getAllDisplays(),
  // Windows: physical → DIP per monitor. Elsewhere the backend's points are already DIPs.
  toDip: process.platform === "win32" ? (p) => screen.screenToDipPoint(p) : (p) => p,
});

function createLayer(display) {
  const win = new BrowserWindow(doomLayer.layerWindowOptions({ preload: path.join(__dirname, "preload.js"),
    bounds: display.bounds, title: `${appName()} — on-screen layer` }));
  win.setIgnoreMouseEvents(true, { forward: true });   // clicks pass through; the × on ink asks for them
  win.setAlwaysOnTop(true, "screen-saver");
  win.setContentProtection(true);
  win.on("page-title-updated", (e) => e.preventDefault());
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", (e) => e.preventDefault());
  win.loadURL(`${(doomHost() || backend).url}/doom-layer`);
  win.once("ready-to-show", () => { if (!win.isDestroyed()) { win.setBounds(display.bounds); win.showInactive(); } });
  layerWins.set(String(display.id), { win, key: doomLayer.displayKey(display) });
  win.on("closed", () => {
    const l = layerWins.get(String(display.id));
    if (l && l.win === win) layerWins.delete(String(display.id));
  });
  return win;
}

/** Make sure each display has an up-to-date layer window (and none for displays that are gone). */
function syncLayers() {
  if (!backend || !backend.url) return;
  const existing = new Map([...layerWins].filter(([, l]) => !l.win.isDestroyed()).map(([id, l]) => [id, l.key]));
  const { create, close } = doomLayer.planLayers(existing, screen.getAllDisplays());
  for (const id of close) { const w = liveLayer(id); layerWins.delete(id); if (w) w.destroy(); }
  for (const d of create) createLayer(d);
  if (close.length || create.length) {
    layerRoute.cursorOn = null;
    if (layerBorderOn) routeLayer({ op: "border", on: true, label: layerBorderLabel });
  }
}
let layerBorderLabel = "";

function closeLayers() {
  for (const [id, l] of layerWins) { layerWins.delete(id); if (!l.win.isDestroyed()) l.win.destroy(); }
  layerRoute.cursorOn = null;
}

function toLayer(id, payload) {
  const w = liveLayer(id);
  if (!w) return;
  const send = () => { if (!w.isDestroyed()) w.webContents.send("desktop:event", { type: "layer", ...payload }); };
  if (w.webContents.isLoading()) w.webContents.once("did-finish-load", send); else send();
}

function routeLayer(msg) {
  for (const [id, payload] of doomLayer.routeLayerEvent(msg, layerCtx(), layerRoute)) toLayer(id, payload);
}

/** A desktop_layer event from the backend (or the shell itself). */
function onLayerEvent(msg) {
  if (!msg || !backend || !backend.url) return;
  if (msg.op === "border") { layerBorderOn = !!msg.on; layerBorderLabel = String(msg.label || ""); }
  if (msg.op === "clear" && !layerWins.size) return;                  // nothing to clear
  if (msg.op === "border" && !msg.on && !layerWins.size) return;
  syncLayers();
  routeLayer(msg);
  clearTimeout(layerIdleTimer);
  layerIdleTimer = setTimeout(() => { if (!layerBorderOn) closeLayers(); }, doomLayer.IDLE_CLOSE_MS);
}

// ── screen frames (26.4): what Doom sees ─────────────────────────────────────
// A hidden, content-protected page (pages/frames.html) captures each display with
// desktopCapturer (26.0's fastest, D-28) in its own in-memory session, and the change gate
// (framegate.js) lets a frame through only when it changed, an action ran, the backend asked, or
// as a 3 s heartbeat, once it has settled. Each frame is POSTed to the local backend, which keeps
// it in RAM only (screen_feed.py). On while a Doom run is going, or for FRAMES_IDLE_MS after the
// backend last asked (desktop_capture); off otherwise, and the backend's frames are dropped then.
// Local backend on Windows only: a hosted brain gets frames through 26.11's hands bridge.
const FRAMES_IDLE_MS = 20000;
const FRAMES_MAX_POSTING = 3;          // a slow backend: drop frames rather than queue them
let framesWin = null;
let framesWantUntil = 0;
let framesIdleTimer = null;
let frameSeq = 0;
const framesPick = [];
const framesStats = { sent: 0, bytes: 0, dropped: 0, failed: 0, posting: 0, hops: [], encodes: [], reasons: {} };
const framesAgent = new http.Agent({ keepAlive: true, maxSockets: 2 });
const getFramesWin = () => (framesWin && !framesWin.isDestroyed() ? framesWin : null);
const isFramesSender = (e) => { const w = getFramesWin(); return !!w && e.sender === w.webContents; };

function framesWanted() {
  if (process.platform !== "win32" || !doomHost()) return false;
  return doomState.phase === "running" || Date.now() < framesWantUntil;
}

/** Each display, with its top-left in physical virtual-desktop pixels (what the backend maps to). */
function framesDisplays() {
  return screen.getAllDisplays().map((d) => ({ id: String(d.id),
    origin: screen.dipToScreenPoint({ x: d.bounds.x, y: d.bounds.y }) }));
}

function startFrames() {
  if (getFramesWin()) return;
  const ses = session.fromPartition("doom-frames");          // in memory: nothing kept on disk
  ses.setDisplayMediaRequestHandler(async (_req, cb) => {
    const want = framesPick.shift();
    try {
      const sources = await desktopCapturer.getSources({ types: ["screen"], thumbnailSize: { width: 0, height: 0 } });
      const src = sources.find((x) => String(x.display_id) === String(want));
      if (src) cb({ video: src }); else cb({});
    } catch (e) { log(`frames: ${e.message}`); cb({}); }
  });
  ses.setPermissionRequestHandler((_wc, perm, cb) => cb(perm === "media" || perm === "display-capture"));
  if (!ses.__nammaPages) {           // the page is served like the boot pages (namma-page://, never file://)
    pages.servePages(ses.protocol, path.join(__dirname, "pages"));
    ses.__nammaPages = true;
  }
  framesWin = new BrowserWindow({ show: false, width: 64, height: 64, skipTaskbar: true, focusable: false,
    title: `${appName()} — screen frames`,
    webPreferences: { session: ses, preload: path.join(__dirname, "frames-preload.js"), sandbox: true,
      contextIsolation: true, nodeIntegration: false, backgroundThrottling: false } });
  framesWin.setContentProtection(true);
  framesWin.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  framesWin.webContents.on("will-navigate", (e) => e.preventDefault());
  const w = framesWin;
  w.webContents.once("did-finish-load", () => {
    if (!w.isDestroyed()) w.webContents.send("frames:start", framesDisplays(), { hideOnCapture: doom.hideOnCapture(process.platform, require("os").release()) });
  });
  w.loadURL(pages.pageUrl("frames.html"));
  w.on("closed", () => { if (framesWin === w) framesWin = null; });
  log("frames: capture on");
}

function stopFrames() {
  const w = getFramesWin();
  if (!w) return;
  framesWin = null;
  try { w.webContents.send("frames:stop"); } catch { /* closing anyway */ }
  setTimeout(() => { if (!w.isDestroyed()) w.destroy(); }, 150);
  framesPick.length = 0;
  log("frames: capture off");
  const host = doomHost();
  if (host) backendRequest(`${host.url}/api/desktop/frames`, { method: "DELETE", token: host.token }).catch(() => {});
}

function syncFrames() {
  if (framesWanted()) startFrames(); else stopFrames();
  clearTimeout(framesIdleTimer);
  if (getFramesWin() && framesWantUntil > Date.now()) {
    framesIdleTimer = setTimeout(syncFrames, framesWantUntil - Date.now() + 50);
  }
}

function nudgeFrames(reason) {
  const w = getFramesWin();
  if (!w) return;
  const send = () => { if (!w.isDestroyed()) w.webContents.send("frames:nudge", reason); };
  if (w.webContents.isLoading()) w.webContents.once("did-finish-load", send); else send();
}

/** desktop_capture {op: want | action | stop, ts} from the backend. */
function onCaptureEvent(msg) {
  if (!msg || (typeof msg.ts === "number" && Date.now() / 1000 - msg.ts > doomLayer.STALE_MS / 1000)) return;
  if (msg.op === "stop") { framesWantUntil = 0; syncFrames(); return; }
  if (msg.op !== "want" && msg.op !== "action") return;
  framesWantUntil = Date.now() + FRAMES_IDLE_MS;
  syncFrames();
  nudgeFrames(msg.op);
}

function postFrame(meta, bytes) {
  const host = doomHost();
  if (!host) return;
  if (framesStats.posting >= FRAMES_MAX_POSTING) { framesStats.dropped++; return; }
  const body = Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const head = JSON.stringify({ ...meta, seq: ++frameSeq });
  const t0 = process.hrtime.bigint();
  framesStats.posting++;
  const done = (ok) => {
    framesStats.posting--;
    const ms = Number(process.hrtime.bigint() - t0) / 1e6;
    if (ok) {
      framesStats.sent++; framesStats.bytes += body.length;
      framesStats.hops.push(+ms.toFixed(2)); framesStats.hops.splice(0, Math.max(0, framesStats.hops.length - 200));
      if (typeof meta.encode_ms === "number") {
        framesStats.encodes.push(meta.encode_ms); framesStats.encodes.splice(0, Math.max(0, framesStats.encodes.length - 200));
      }
      framesStats.reasons[meta.reason] = (framesStats.reasons[meta.reason] || 0) + 1;
    } else framesStats.failed++;
  };
  const req = http.request(`${host.url}/api/desktop/frame`, { method: "POST", agent: framesAgent, timeout: 3000,
    headers: { "X-Namma-Token": host.token, "Content-Type": "image/jpeg", "Content-Length": body.length,
      "X-Frame-Meta": head } }, (res) => {
    res.resume();
    res.on("end", () => done(res.statusCode === 200));
  });
  req.on("timeout", () => req.destroy(new Error("timeout")));
  req.on("error", () => done(false));
  req.end(body);
}

// ── the panel (26.2): /doom in a window that can't take focus and never shows in captures ──
let doomWin = null;
let doomHeight = doom.PANEL_MIN_HEIGHT;
const getDoomWin = () => (doomWin && !doomWin.isDestroyed() ? doomWin : null);
const isDoomSender = (e) => { const w = getDoomWin(); return !!w && e.sender === w.webContents; };
const doomPanelBounds = () => doom.placePanel(cursorWorkArea(), doomHeight, store.get("doomPosition"),
  screen.getAllDisplays().map((d) => d.workArea));

function createDoomWindow() {
  if (getDoomWin() || !backend || !backend.url) return getDoomWin();
  doomWin = new BrowserWindow(doom.panelWindowOptions({ preload: path.join(__dirname, "preload.js"),
    title: `${appName()} — Doom`, bounds: doomPanelBounds() }));
  doomWin.setAlwaysOnTop(true, "screen-saver", 1);  // over full-screen apps, and over the layer (26.3)
  doomWin.setContentProtection(true);               // never in the agent's frames (26.0: works)
  doomWin.on("page-title-updated", (e) => e.preventDefault());   // stays "… — Doom" in Alt+Tab and for screen readers
  doomWin.on("moved", () => {
    const w = getDoomWin();
    if (w) { const { x, y } = w.getBounds(); store.set("doomPosition", { x, y }); }
  });
  doomWin.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url) && !isAppUrl(url)) shell.openExternal(url);
    return { action: "deny" };
  });
  doomWin.webContents.on("will-navigate", (e) => e.preventDefault());
  doomWin.loadURL(`${backend.url}/doom`);
  doomWin.on("closed", () => { doomWin = null; doomState.phase = "closed"; });
  return doomWin;
}

/** Send the panel an event once its page is loaded (events before that would be lost). */
function toDoomPanel(ev) {
  const w = getDoomWin();
  if (!w) return;
  const send = () => { const live = getDoomWin(); if (live) live.webContents.send("desktop:event", ev); };
  if (w.webContents.isLoading()) w.webContents.once("did-finish-load", send); else send();
}

/** Show the panel without taking focus from the app underneath. */
function showDoomPanel() {
  const w = getDoomWin() || createDoomWindow();
  if (!w) { showWindow(); return null; }         // no backend yet: the main window says why
  if (!w.isVisible()) { w.setBounds(doomPanelBounds()); w.showInactive(); }
  return w;
}

function hideDoomPanel() {
  const w = getDoomWin();
  if (!w) return;
  if (w.isFocused()) w.blur();
  w.setFocusable(false);
  w.hide();
}

/** The panel's text box: focusable only while the user types; then focus goes back. */
function doomTyping(on) {
  const w = getDoomWin();
  if (!w) return;
  if (on) { w.setFocusable(true); w.focus(); return; }
  if (w.isFocused()) w.blur();                      // Windows activates the window that was under it
  w.setFocusable(false);
}

/** What a press (or the tray, a link) does. 26.8: a shortcut press opens the mic (the panel
 * types instead when muted or when there's no microphone). */
function doomAct(action, source) {
  log(`doom ${action} (${source})`);
  switch (action) {
    case "open-listen":
      if (showDoomPanel()) toDoomPanel({ type: "doom-listen", source });
      return;
    case "open-type":
    case "focus":
      if (showDoomPanel()) toDoomPanel({ type: "doom-open", source });
      return;
    case "send":
      if (showDoomPanel()) toDoomPanel({ type: "doom-send" });
      return;
    case "stop":
      if (showDoomPanel()) toDoomPanel({ type: "doom-stop" });
      doomTip("Stopping");
      return;
    default:
  }
}

// 26.13: Doom can't work over an exclusive full-screen game (and opening the panel would minimise
// it): ask this PC's engine (or hands) first. A slow answer doesn't hold the shortcut up.
let fullscreenSeen = { at: 0, blocked: false };
async function blockedByFullscreen() {
  if (process.platform !== "win32") return false;
  if (Date.now() - fullscreenSeen.at < 1000) return fullscreenSeen.blocked;     // a held chord's repeats
  const host = doomHost();
  let blocked = false;
  if (host) {
    try {
      const r = await backendRequest(`${host.url}/api/doom/front`, { token: host.token, timeout: 400 });
      blocked = !!(r.json && r.json.exclusive_fullscreen);
    } catch { /* no answer: let Doom open */ }
  }
  fullscreenSeen = { at: Date.now(), blocked };
  if (blocked) {
    log("doom: refused over an exclusive full-screen app");
    showNotification({ title: appName(), body: doom.FULLSCREEN_NOTICE, action: null });
  }
  return blocked;
}

async function onDoomShortcut() {
  const now = Date.now();
  const s = doomSettings();
  if (doomState.phase === "closed" && await blockedByFullscreen()) return;
  if (s.trigger === "hold" && doomHoldAvailable()) { onDoomHoldDown(now); return; }
  const act = doom.pressAction(doomState.phase, { now, lastPressAt: doomState.lastPressAt, chordHeld: doomState.chordHeld,
    voice: true });                      // 26.8: the panel listens (or types when muted)
  doomState.lastPressAt = now;           // every fire, so a held chord's repeats stay ignored
  if (act === "ignore") return;
  doomAct(act, "shortcut");
  watchDoomChord();                      // repeats until the release are ignored
}

/** Toggle mode: ask the backend to report when the chord is let go, so repeats (and a
 * second chord Windows fires mid-hold) aren't read as presses. No watcher → time filter. */
async function watchDoomChord() {
  if (!doomHoldAvailable()) { doomState.chordHeld = null; return; }
  doomState.chordHeld = true;
  let r = null;
  try {
    r = await backendRequest(`${backend.url}/api/doom/hold`, { method: "POST", token: backend.token,
      body: { vks: doom.chordVirtualKeys(doomShortcut.accelerator) } });
  } catch (e) { log(`doom watch: ${e.message}`); }
  if (!r || !r.json || !r.json.ok) doomState.chordHeld = null;
}

async function onDoomHoldDown(now) {
  if (doomState.holdDownAt != null) return;              // globalShortcut repeats while held
  if (doomState.phase === "running") doomAct("stop", "hold");
  doomState.holdDownAt = now;
  doomAct("open-listen", "hold");        // 26.8: the mic is open while the chord is held
  doomTip("Listening — release to send");
  const vks = doom.chordVirtualKeys(doomShortcut.accelerator);
  let r = null;
  try {
    r = await backendRequest(`${backend.url}/api/doom/hold`, { method: "POST", token: backend.token, body: { vks } });
  } catch (e) { log(`doom hold: ${e.message}`); }
  if (!r || !r.json || !r.json.ok) {
    // No watcher: behave as a toggle press so the user isn't left holding a dead key.
    log(`doom hold unavailable: ${(r && r.json && r.json.error) || "no answer"}`);
    doomState.holdDownAt = null;
    doomState.lastPressAt = now;
    return;
  }
  clearTimeout(doomState.holdTimer);     // belt and braces: never stuck "held" if key_up is lost
  doomState.holdTimer = setTimeout(() => {
    if (doomState.holdDownAt != null) onDoomKeyUp({ reason: "watch-stop", held_ms: Date.now() - doomState.holdDownAt });
  }, doom.WATCH_STOP_MS + 2000);
}

function onDoomKeyUp(msg) {
  if (doomState.chordHeld) { doomState.chordHeld = false; if (doomState.holdDownAt == null) return; }
  if (doomState.holdDownAt == null) return;
  clearTimeout(doomState.holdTimer);
  doomState.holdDownAt = null;
  const heldMs = Number(msg.held_ms);
  // 26.8: the panel heard (or didn't hear) the words; it sends them, or says it didn't catch that.
  const outcome = doom.holdOutcome({ heldMs, reason: msg.reason, heard: true });
  log(`doom release ${msg.reason} after ${heldMs} ms -> ${outcome}`);
  refreshTray();
  if (msg.reason === "cap") doomTip("Sent — the shortcut was held for a minute");
  if (outcome === "tap") { toDoomPanel({ type: "doom-release", tap: true }); return; }   // a tap: type instead
  setTimeout(() => toDoomPanel({ type: "doom-release", tap: false }), doom.TRAIL_MS);   // the last words land
}

/** `persist: false` at start-up: a fallback taken for now isn't saved, so the wanted chord
 * is tried again next start. */
function applyDoomShortcut(wanted, { persist = true } = {}) {
  const s = doomSettings();
  const prev = doomShortcut.ok ? doomShortcut.accelerator : null;
  if (!s.enabled) {
    if (prev) { try { globalShortcut.unregister(prev); } catch { /* not ours */ } }
    const w = getDoomWin();
    if (w) w.destroy();
    doomShortcut = { ok: false, accelerator: s.shortcut, error: "off" };
    applyDoomJumpList();
    return doomShortcut;
  }
  const res = doom.registerDoomShortcut(globalShortcut, wanted, onDoomShortcut, prev, quickAccel());
  if (res.ok) {
    doomShortcut = res;
    if (persist) store.set("doom", { ...s, shortcut: res.accelerator });
  } else if (!doomShortcut.ok) {
    doomShortcut = res;
  }
  log(`doom shortcut ${res.accelerator}: ${res.ok ? "registered" : res.error}`);
  applyDoomJumpList();
  return res;
}

/** Start-up: Quick Ask is already registered; a Quick Ask on Ctrl+Alt+Space keeps it. */
function startDoom() {
  const s = doomSettings();
  if (!s.enabled) { applyDoomShortcut(s.shortcut); return; }
  const tries = doom.startCandidates(s, quickAccel());
  const quickHad = doom.startShortcut(s, quickAccel()).moved;
  let first = null;
  for (const chord of tries) {
    const res = applyDoomShortcut(chord, { persist: false });
    if (!first) first = res;
    if (res.ok) {
      doomMoved = (quickAsk.sameChord(chord, s.shortcut) ? null
        : { from: s.shortcut, reason: quickHad ? "quick-ask-had-it" : "taken" });
      return;
    }
  }
  doomShortcut = first || doomShortcut;     // none free: Settings shows the first refusal
}

function applyDoomJumpList() {
  if (process.platform !== "win32") return;
  try {
    app.setUserTasks(doomSettings().enabled ? doom.jumpListTasks({ execPath: process.execPath,
      appPath: app.getAppPath(), packaged: app.isPackaged,
      iconPath: app.isPackaged ? process.execPath : path.join(RESOURCES, "icon.ico") }) : []);
  } catch (e) { log(`jump list: ${e.message}`); }
}

async function doomKeyboard() {
  if (process.platform !== "win32" || isRemote() || !backend || !backend.url) return null;
  try {
    const r = await backendRequest(`${backend.url}/api/doom/keyboard`, { token: backend.token });
    doomLayout = r && r.json && r.json.ok ? r.json : null;
  } catch (e) { log(`doom keyboard: ${e.message}`); }
  return doomLayout;
}

async function doomSettingsView(res) {
  const s = doomSettings();
  const layout = await doomKeyboard();
  const current = doomShortcut;
  return {
    ...s, registered: res || current, current, defaultShortcut: doom.DEFAULT_SHORTCUT,
    suggestions: doom.layoutSafeSuggestions(layout, quickAccel())
      .filter((f) => !(current.ok && quickAsk.sameChord(f, current.accelerator))),
    moved: doomMoved, quickShortcut: quickAccel(),
    altgr: current.ok && doom.altgrClash(current.accelerator, layout) ? { layout: layout.layout } : null,
    hold: { available: doomHoldAvailable(),
      why: process.platform !== "win32" ? "Hold to talk needs Windows."
        : isRemote() ? "Hold to talk needs the agent on this computer (a hosted agent can't see your keys yet)." : "" },
  };
}

function openDoomFrom(source) {
  if (!doomSettings().enabled) {
    showWindow();
    sendToPage({ type: "navigate", route: "/settings/behavior" });
    return;
  }
  doomAct("open-type", source);   // a link or the tray only shows the panel: never starts or stops a run
}

async function quickScreenshot() {
  const q = getQuick();
  const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
  if (q) { q.__capturing = true; q.setOpacity(0); }
  try {
    await new Promise((r) => setTimeout(r, 160));
    const size = { width: Math.round(display.size.width * display.scaleFactor),
                   height: Math.round(display.size.height * display.scaleFactor) };
    const sources = await desktopCapturer.getSources({ types: ["screen"], thumbnailSize: size });
    const src = sources.find((s) => String(s.display_id) === String(display.id)) || sources[0];
    return src && !src.thumbnail.isEmpty() ? src.thumbnail.toDataURL() : null;
  } catch (e) {
    log(`quick ask screenshot: ${e.message}`);
    return null;
  } finally {
    if (q && !q.isDestroyed()) { q.setOpacity(1); q.focus(); setTimeout(() => { q.__capturing = false; }, 200); }
  }
}

// ── the nudge card (Phase 20.7) ────────────────────────────────────────────
// A small always-on-top card in the corner for a nudge that reached you nowhere
// else. It loads /nudge from the backend (the shell adds the token), shows the
// nudge, and the page itself sends Useful / Not useful / opened to the backend.

let nudgeWin = null;
let nudgeCurrent = null;
let nudgeTimer = null;
const getNudgeWin = () => (nudgeWin && !nudgeWin.isDestroyed() ? nudgeWin : null);
const isNudgeSender = (e) => { const w = getNudgeWin(); return !!w && e.sender === w.webContents; };

function createNudgeWindow() {
  if (getNudgeWin() || !backend || !backend.url) return getNudgeWin();
  nudgeWin = new BrowserWindow({
    ...nudgeCard.cardBounds(screen.getPrimaryDisplay().workArea), show: false, frame: false,
    transparent: true, resizable: false, movable: false, alwaysOnTop: true, skipTaskbar: true,
    focusable: true, fullscreenable: false, minimizable: false, maximizable: false, hasShadow: false,
    backgroundColor: "#00000000", title: `${appName()} — Nudge`,
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  nudgeWin.setAlwaysOnTop(true, "floating");
  nudgeWin.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  nudgeWin.webContents.on("will-navigate", (e) => e.preventDefault());
  nudgeWin.loadURL(`${backend.url}/nudge`);
  nudgeWin.on("closed", () => { nudgeWin = null; });
  return nudgeWin;
}

function hideNudge() {
  clearTimeout(nudgeTimer);
  nudgeCurrent = null;
  const w = getNudgeWin();
  if (w && w.isVisible()) w.hide();
}

function showNudge(msg) {
  const main = getWindow();
  const payload = nudgeCard.cardPayload(msg);
  if (!nudgeCard.shouldShowCard(payload, { mainFocused: !!(main && main.isVisible() && main.isFocused()) })) return;
  const w = getNudgeWin() || createNudgeWindow();
  if (!w) { showNotification({ title: payload.title, body: payload.body }); return; }
  nudgeCurrent = payload;
  w.setBounds(nudgeCard.cardBounds(screen.getPrimaryDisplay().workArea, w.getBounds().height));
  w.webContents.send("desktop:event", { type: "nudge", nudge: payload });
  w.showInactive();                       // never steals focus from what you're doing
  clearTimeout(nudgeTimer);
  const ms = nudgeCard.cardDuration(payload);
  if (ms) nudgeTimer = setTimeout(hideNudge, ms);
}

// ── voice orb + wake word (Phase 22.3) ──────────────────────────────────────
// "Hey <name>", heard by the backend's spotter, arrives as desktop_command
// voice_orb: a small always-on-top window at the bottom centre listens for the
// question, shows thinking / acting, and speaks the answer. The tray's "Listen
// for …" item turns the wake word on and off; the tooltip shows when it listens.

let orbWin = null;
let wakeState = null;
const getOrb = () => (orbWin && !orbWin.isDestroyed() ? orbWin : null);
const isOrbSender = (e) => { const w = getOrb(); return !!w && e.sender === w.webContents; };

function createOrbWindow() {
  if (getOrb() || !backend || !backend.url) return getOrb();
  orbWin = new BrowserWindow({
    ...voiceOrb.orbBounds(screen.getPrimaryDisplay().workArea), show: false, frame: false,
    transparent: true, resizable: false, movable: true, alwaysOnTop: true, skipTaskbar: true,
    fullscreenable: false, minimizable: false, maximizable: false, hasShadow: false,
    backgroundColor: "#00000000", title: `${appName()} — Voice`,
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  orbWin.setAlwaysOnTop(true, "floating");
  orbWin.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  orbWin.webContents.on("will-navigate", (e) => e.preventDefault());
  orbWin.loadURL(`${backend.url}/orb`);
  orbWin.on("closed", () => { orbWin = null; });
  return orbWin;
}

function showOrb() {
  const w = getOrb() || createOrbWindow();
  if (!w) return;
  w.setBounds(voiceOrb.orbBounds(screen.getPrimaryDisplay().workArea));
  const open = () => { w.webContents.send("desktop:event", { type: "orb-open" }); w.show(); };
  if (w.webContents.isLoading()) w.webContents.once("did-finish-load", open); else open();
}

function hideOrb() {
  const w = getOrb();
  if (!w) return;
  w.webContents.send("desktop:event", { type: "orb-close" });   // the page stops the microphone
  if (w.isVisible()) w.hide();
}

async function wakeCall(body) {
  if (!backend || !backend.url) return null;
  try {
    const r = await backendRequest(`${backend.url}/api/wake`, { method: body ? "POST" : "GET", token: backend.token, body });
    if (r.json) { wakeState = r.json; refreshTray(); }
    return r.json;
  } catch (e) { log(`wake: ${e.message}`); return null; }
}

function sendToPage(ev) {
  const w = getWindow();
  if (!w || isBootPage(w.webContents)) { pendingLink = ev; return; }
  w.webContents.send("desktop:event", ev);
}

function handleDeepLink(raw) {
  const action = parseDeepLink(raw);
  if (action && action.type === "pair") {          // namma://pair?url=…&code=… (pairing QR)
    log(`deep link pair -> ${action.url}`);
    showConnect({ url: action.url, code: action.code });
    return;
  }
  log(`deep link ${raw} -> ${JSON.stringify(action)}`);
  if (action && action.type === "doom") { openDoomFrom("link"); return; }
  showWindow();
  if (!action || action.type === "show") return;
  sendToPage(action);
}

// ── tray ────────────────────────────────────────────────────────────────────

// The tray shows the same picture as the app icon (Start, taskbar): one
// renderer draws both, with bolder ink at the small sizes where the fine
// engraving would smudge (scripts/make_tray_icons.py). On Windows the multi-size
// .ico lets the shell pick the frame for the display's scale.
function trayIcon() {
  return nativeImage.createFromPath(path.join(RESOURCES, process.platform === "win32" ? "tray.ico" : "tray.png"));
}

function buildTrayMenu() {
  const login = loginItem();
  return Menu.buildFromTemplate([
    { label: `Show ${appName()}`, click: showWindow },
    { label: "New chat", click: () => { showWindow(); sendToPage({ type: "new-chat" }); } },
    ...(doomSettings().enabled ? [{ label: "Doom…", click: () => openDoomFrom("tray") }] : []),
    { type: "separator" },
    { ...voiceOrb.wakeMenuItem(wakeState), type: "checkbox", click: (i) => wakeCall({ enabled: i.checked }) },
    { label: "Start at login", type: "checkbox", checked: login, click: (i) => setLoginItem(i.checked) },
    { label: "Keep running when the window is closed", type: "checkbox", checked: !!store.get("closeToTray"),
      click: (i) => store.set("closeToTray", i.checked) },
    { label: "Runs on", submenu: [
      { label: "This computer", type: "radio", checked: hostedMode() !== "hosted", click: () => { if (hostedMode() === "hosted") useLocal(); } },
      { label: store.get("remote") ? `Hosted agent (${savedTarget() || "saved"})` : "Hosted agent…", type: "radio", checked: hostedMode() === "hosted",
        click: () => { if (hostedMode() !== "hosted") useHosted(); } },
      { type: "separator" },
      { label: "Change hosted agent…", click: () => showConnect({ mode: "hosted" }) },
      { label: "Forget hosted agent", enabled: !!store.get("remote"), click: () => confirmForget() },
    ] },
    { label: "Check for updates…", click: () => updater.check({ userInitiated: true }) },
    { label: "Open logs folder", click: () => shell.openPath(logDir) },
    { type: "separator" },
    { label: "Quit", click: () => { quitting = true; app.quit(); } },
  ]);
}

function createTray() {
  tray = new Tray(trayIcon());
  tray.setToolTip(voiceOrb.trayTooltip(appName(), wakeState, doomState.phase === "listening"));
  tray.setContextMenu(buildTrayMenu());
  tray.on("click", toggleWindow);
  tray.on("double-click", showWindow);
}

const refreshTray = () => { if (tray) { tray.setContextMenu(buildTrayMenu()); tray.setToolTip(voiceOrb.trayTooltip(appName(), wakeState, doomState.phase === "listening")); } };

// ── start at login ──────────────────────────────────────────────────────────

function loginSettings() {
  return { path: process.execPath, args: ["--hidden"], name: LOGIN_ITEM_NAME };
}

function loginItem() {
  if (process.platform === "linux") return false;
  try {
    const s = app.getLoginItemSettings(loginSettings());
    // On Windows `openAtLogin` compares the arguments too and reads our quoted
    // "--hidden" back as none, so find our own Run entry by name instead.
    if (Array.isArray(s.launchItems)) return s.launchItems.some((i) => i.name === LOGIN_ITEM_NAME && i.enabled !== false);
    return !!s.openAtLogin;
  } catch { return false; }
}

function setLoginItem(on) {
  if (process.platform === "linux") return false;
  if (!app.isPackaged && on) {
    dialog.showMessageBox({ type: "info", message: "Start at login is available in the installed app.",
      detail: "A development run would register electron.exe, so it's left off here." });
    refreshTray();
    return false;
  }
  app.setLoginItemSettings({ openAtLogin: !!on, ...loginSettings() });
  refreshTray();
  return loginItem();
}

// ── native notifications (desktop_notify from the backend) ──────────────────

function showNotification({ title, body, action }) {
  if (!Notification.isSupported()) return false;
  const n = new Notification({
    title: String(title || appName()).slice(0, 200),
    body: String(body || "").slice(0, 1000),
    icon: path.join(RESOURCES, "icon.png"),
  });
  n.on("click", () => {
    showWindow();
    const route = safeRoute(action);
    if (route) sendToPage({ type: "navigate", route });
  });
  n.show();
  // Safety net: if Electron still wrote its own shortcut for our AUMID, drop
  // it before the next toast picks up its name.
  setTimeout(removeStrayShortcuts, 3000);
  return true;
}

function onBusEvent(msg) {
  if (msg.type === "desktop_notify") {
    log(`notify: ${String(msg.title || "").slice(0, 80)}`);
    showNotification(msg);
    return;
  }
  if (msg.type === "desktop_nudge") {
    log(`nudge: ${String(msg.source || "")}`);
    showNudge(msg);
    return;
  }
  if (msg.type === "desktop_doom") {
    if (msg.event === "key_up") onDoomKeyUp(msg);
    return;
  }
  if (msg.type === "desktop_layer") { onLayerEvent(msg); return; }
  if (msg.type === "desktop_hands") { onHandsEvent(msg); return; }
  if (msg.type === "desktop_capture") { onCaptureEvent(msg); return; }
  if (msg.type === "desktop_wake") {
    wakeState = { state: msg.state, phrase: msg.phrase, error: msg.error };
    refreshTray();
    return;
  }
  if (msg.type !== "desktop_command") return;
  log(`command ${msg.action}`);
  if (msg.action === "focus") showWindow();
  else if (msg.action === "voice_orb") showOrb();
  // The web UI checks on its own (update banner, About tab), so a forwarded
  // check is quiet: the shell only speaks up when an update actually exists.
  else if (msg.action === "update_check") updater.check();
  else if (msg.action === "update_apply") updater.apply();
  else if (msg.action === "uninstall") runUninstaller(msg.scope);
}

// ── uninstall (from Settings → About → Danger zone) ─────────────────────────

function uninstallerPath() {
  if (!app.isPackaged || process.platform !== "win32") return null;
  const p = path.join(path.dirname(process.execPath), `Uninstall ${app.getName()}.exe`);
  return fs.existsSync(p) ? p : null;
}

async function runUninstaller(scope) {
  const exe = uninstallerPath();
  if (!exe) {
    dialog.showMessageBox(getWindow() || undefined, { type: "info", message: "Nothing to uninstall here.",
      detail: "This is not an installed copy. Use Windows Settings → Apps for installed copies." });
    return;
  }
  // The choice was already made in Settings → About (keep my data / everything),
  // so pass it on and the uninstaller doesn't ask again (resources/installer.nsh).
  // Quit first so our files unlock; the uninstaller waits for the app to exit.
  const dataFlag = scope === "all" ? "--delete-app-data" : "--keep-app-data";
  log(`uninstall: ${exe} ${dataFlag}`);
  require("child_process").spawn(exe, ["/currentuser", dataFlag], { detached: true, stdio: "ignore" }).unref();
  quitting = true;
  app.quit();
}

// ── boot ────────────────────────────────────────────────────────────────────

const updater = createUpdater({
  log, getWindow, appName,
  beforeInstall: async () => { quitting = true; await shutdownBackend(); },
  onShow: () => showWindow(),
  // Tell the backend, so the web UI's update banner and Settings → About can
  // show "Update available" and drive "Update now" (/api/update/apply).
  onState: (st) => {
    if (backend && backend.alive() && !backend.remote) {
      backend.api("/api/desktop/update-state", { method: "POST", body: st }).catch(() => {});
    }
  },
});

function injectToken(b) {
  // Every request the page makes to its backend (fetch, <img>, the /ws upgrade)
  // carries the per-launch token, so the page itself never has to hold it.
  const filter = typeof b.requestFilter === "function"
    ? b.requestFilter()
    : { urls: [`http://127.0.0.1:${b.port}/*`, `ws://127.0.0.1:${b.port}/*`] };
  session.defaultSession.webRequest.onBeforeSendHeaders(filter, (d, cb) => {
    cb({ requestHeaders: { ...d.requestHeaders, "X-Namma-Token": b.token } });
  });
}

function permissions() {
  const allowed = new Set(["media", "clipboard-read", "clipboard-sanitized-write", "notifications", "fullscreen"]);
  session.defaultSession.setPermissionRequestHandler((wc, perm, cb, details) => {
    const origin = details.requestingUrl || wc.getURL();
    if (!isAppUrl(origin)) return cb(false);
    if (perm === "media") return cb(!(details.mediaTypes || []).includes("video"));
    cb(allowed.has(perm));
  });
}

async function openTunnel(sshCfg) {
  if (tunnel) tunnel.stop();
  tunnel = new SshTunnel({ target: sshCfg.target, keyFile: sshCfg.keyFile || "", remotePort: sshCfg.remotePort || 8000, log });
  // A stable local port keeps the page's origin (and its saved UI state) the same between launches.
  const last = store.get("tunnelPort");
  if (Number.isInteger(last) && last > 1024) {
    const { portFree } = require("./backend");
    // A tunnel that was just stopped (failover) can hold the port for a moment:
    // wait for it rather than moving to a new port (a new origin resets the page).
    for (let i = 0; i < 10 && typeof portFree === "function"; i++) {
      if (await portFree(last)) { tunnel.localPort = last; break; }
      await new Promise((r) => setTimeout(r, 300));
    }
  }
  const r = await tunnel.start();
  if (r.ok) store.set("tunnelPort", tunnel.localPort);
  return r;
}

/** One way to reach the hosted agent: open it (SSH tunnel or direct) and check our key works. */
async function tryRoute(route, cfg) {
  let url = route.url;
  if (route.via === "ssh") {
    const t = await openTunnel(route.ssh);
    if (!t.ok) { log(`route ${routeKey(route)}: ${t.error}`); return { ok: false, error: t.error }; }
    url = tunnel.url;
  } else if (tunnel) { tunnel.stop(); tunnel = null; }
  const b = new RemoteBackend({ url, token: cfg.token, logFile: path.join(logDir, "backend.log") });
  const healthy = await b.waitHealthy(route.via === "ssh" ? 20000 : 7000);
  if (!healthy) {
    log(`route ${routeKey(route)}: ${b.tail()}`);
    if (route.via === "ssh" && tunnel) { tunnel.stop(); tunnel = null; }
    return { ok: false, error: b.tail() || `Couldn't reach ${url}.`, revoked: !!(b.exitInfo && b.exitInfo.error === "unauthorized") };
  }
  return { ok: true, backend: b };
}

/** Learn the agent's other addresses (public / LAN), so another network can still reach it. */
async function learnRoutes() {
  if (!backend || !backend.remote) return;
  try {
    const r = await backend.api("/api/devices", { timeout: 8000 });
    const alt = altUrlsFrom(r.json && r.json.urls);
    const saved = store.get("remote");
    if (!saved || !alt.length) return;
    const merged = [...alt, ...(saved.alt || []).filter((u) => !alt.includes(u))].slice(0, 6);
    if (JSON.stringify(merged) !== JSON.stringify(saved.alt || [])) {
      store.set("remote", { ...saved, alt: merged });
      log(`hosted: other routes ${merged.join(", ")}`);
    }
  } catch { /* best effort */ }
}

async function startRemote(cfg) {
  bootFailure = null;
  const failures = [];
  for (const route of routeOrder(cfg)) {
    const r = await tryRoute(route, cfg);
    if (r.ok) {
      backend = r.backend;
      log(`remote agent: ${backend.url} (via ${routeKey(route)})`);
      const saved = store.get("remote");
      if (saved && saved.lastRoute !== routeKey(route)) store.set("remote", { ...saved, lastRoute: routeKey(route) });
      injectToken(backend);
      bus = new Bus({ url: backend.url, token: backend.token, onEvent: onBusEvent, isAlive: () => backend.alive(), log });
      bus.start();
      wakeCall();
      backend.api("/api/config").then((res) => {
        const name = res.json && (res.json.assistant_name || res.json.name);
        if (name) { store.set("assistantName", name); if (relay) relay.name = name; refreshTray(); }
      }).catch(() => {});
      learnRoutes();
      syncHands();
      if (store.get("relay") && store.get("relay").enabled) startRelay(store.get("relay").port || RELAY_PORT);
      startWatchdog();
      refreshTray();
      return true;
    }
    failures.push(r);
    if (r.revoked) break;            // this computer's key is gone: no other route can help
  }
  backend = null;
  bootError = (failures.find((f) => f.revoked || classifyFailure(f.error) === "auth") || failures[0] || {}).error
    || "This hosted agent has no address to try. Set it up again.";
  // A login that really fails (key refused, host key changed, device revoked) → reconfigure.
  // Anything else (offline, server restarting, timeouts) → keep retrying on our own.
  bootFailure = !failures.length || failures.some((f) => f.revoked || classifyFailure(f.error) === "auth") ? "auth" : "unreachable";
  log(`remote boot failed (${bootFailure}): ${bootError}`);
  return false;
}


// ── Doom's local hands for a hosted brain (26.11) ───────────────────────────
let handsBusy = Promise.resolve();

/** Start, restart or stop the hands to match: Windows, a reachable hosted agent, Doom on. */
function syncHands() {
  handsBusy = handsBusy.then(syncHandsNow, syncHandsNow).catch((e) => log(`hands: ${e.message}`));
  return handsBusy;
}

async function syncHandsNow() {
  const want = handsLogic.handsWanted({ platform: process.platform, remote: isRemote(),
    reachable: !!(backend && backend.remote && backend.alive()), doomEnabled: doomSettings().enabled });
  if (!want) { await stopHands(); return; }
  if (hands && hands.alive() && !handsLogic.handsNeedRestart(hands, backend.url)) return;
  await stopHands();
  const loc = locate({ packaged: app.isPackaged, resourcesPath: process.resourcesPath, repoRoot: REPO_ROOT });
  const port = await pickPort(store.get("handsPort"));
  store.set("handsPort", port);
  const h = new Backend({ ...loc, dataRoot: userData, logDir: path.join(logDir, "hands"), command: "hands",
    env: handsLogic.handsEnv({ brainUrl: backend.url, deviceToken: backend.token, label: require("os").hostname() }),
    onExit: ({ expected }) => {
      if (handsBus) { handsBus.stop(); handsBus = null; }
      if (hands === h) hands = null;
      if (!expected && !quitting) { log("hands: stopped unexpectedly; restarting soon"); setTimeout(syncHands, 5000); }
    } });
  h.brainUrl = backend.url;
  hands = h;
  await h.start(port);
  if (!(await h.waitHealthy(30000))) { log(`hands: didn't start: ${h.tail(5)}`); await stopHands(); return; }
  handsBus = new Bus({ url: h.url, token: h.token, onEvent: onBusEvent, isAlive: () => h.alive(), log });
  handsBus.start();
  log(`hands: up on ${h.url} for ${backend.url}`);
}

async function stopHands() {
  if (handsBus) { handsBus.stop(); handsBus = null; }
  const h = hands;
  hands = null;
  if (h && h.alive()) await h.stop(1500);
}

/** desktop_hands {state, text} from the hands: the tray tip, and a notification when it matters. */
function onHandsEvent(msg) {
  const tip = handsLogic.handsTip(msg.state);
  if (tip) doomTip(tip.replace(/^Doom: /, ""));
  const n = handsLogic.handsNotice(msg, appName());
  if (n) showNotification({ title: n.title, body: n.body, action: null });
}

// ── keeping a hosted session alive ──────────────────────────────────────────

function cancelReconnect() {
  if (reconnect.timer) clearTimeout(reconnect.timer);
  reconnect.timer = null; reconnect.nextAt = 0;
}

function scheduleReconnect() {
  cancelReconnect();
  const secs = retryDelay(reconnect.attempt);
  reconnect.nextAt = Date.now() + secs * 1000;
  reconnect.timer = setTimeout(() => { reconnect.timer = null; reconnect.attempt += 1; boot({ retrying: true }); }, secs * 1000);
}

function stopWatchdog() { if (watchdog) { clearInterval(watchdog.timer); watchdog = null; } }

/**
 * While hosted: check the agent every 20 s. After three misses in a row (~1
 * minute) try every route again — leaving home Wi-Fi drops a LAN route, but SSH
 * or the public address still work — and only if none answers show the
 * reconnecting page (never the setup page) and keep retrying.
 */
function startWatchdog() {
  stopWatchdog();
  const dog = { misses: 0, busy: false, timer: null };
  watchdog = dog;
  dog.timer = setInterval(async () => {
    if (watchdog !== dog || dog.busy || !backend || !backend.remote) return;
    dog.busy = true;
    try {
      let ok = false;
      try { ok = (await backend.api("/api/health", { timeout: 6000 })).status === 200; } catch { ok = false; }
      dog.misses = ok ? 0 : dog.misses + 1;
      if (dog.misses >= 3) {
        log("hosted: agent unreachable for a minute; trying every route");
        await failover();
      }
    } finally { dog.busy = false; }
  }, 20000);
}

async function failover() {
  const cfg = remoteConfig();
  if (!cfg) return;
  const oldUrl = backend && backend.url;
  stopWatchdog();
  if (bus) bus.stop();
  const ok = await startRemote(cfg);
  const w = getWindow();
  if (ok) {
    if (w && !isBootPage(w.webContents) && backend.url === oldUrl) return;   // same origin (the SSH tunnel came back)
    if (w) w.loadURL(`${backend.url}/`);
    return;
  }
  if (bootFailure === "auth") { showConnect({ mode: "hosted", error: bootError || "", reconfigure: "1" }); return; }
  reconnect.attempt = 0;
  showReconnecting();
  scheduleReconnect();
}

function showReconnecting() {
  const w = getWindow();
  if (w && !(w.webContents.getURL() || "").includes("reconnect.html")) w.loadURL(pagesUrl("reconnect.html", { target: savedTarget() }));
}

// ── phones through the desktop (hosted mode) ────────────────────────────────

async function startRelay(port = RELAY_PORT) {
  if (!relay) relay = new PhoneRelay({ getTarget: () => (backend && backend.remote ? backend.url : ""), name: appName(), version: app.getVersion(), log });
  const st = await relay.start(port);
  store.set("relay", { enabled: st.enabled, port });
  return st;
}

async function stopRelay() {
  if (relay) await relay.stop();
  store.set("relay", { enabled: false, port: (store.get("relay") || {}).port || RELAY_PORT });
  return relay ? relay.status() : { enabled: false, port: RELAY_PORT, urls: [] };
}

function hostInfo() {
  const r = store.get("remote") || {};
  const st = relay ? relay.status() : { enabled: false, port: (store.get("relay") || {}).port || RELAY_PORT, urls: [] };
  const route = String(r.lastRoute || "");
  const direct = route.startsWith("direct:");
  return {
    mode: isRemote() ? "hosted" : "local",
    via: isRemote() ? (direct ? "direct" : (r.via || "direct")) : null,
    target: isRemote() ? (direct ? route.slice("direct:".length) : savedTarget(r)) : null,
    // The hosted profile stays saved in local mode, so the app can switch back in one click.
    saved: store.get("remote") ? { target: savedTarget(r), via: r.via || "direct", routes: routeOrder(r).length } : null,
    name: appName(),
    relay: st,
  };
}

async function startBackend() {
  bootError = null;
  bootFailure = null;
  if (hostedMode() === "hosted") {
    const remote = remoteConfig();
    if (remote) return startRemote(remote);
    // A saved profile whose key can't be unsealed (OS keychain reset): only then reconfigure.
    bootError = "This computer's key for the hosted agent couldn't be read. Connect again.";
    bootFailure = "auth";
    return false;
  }
  const loc = locate({ packaged: app.isPackaged, resourcesPath: process.resourcesPath, repoRoot: REPO_ROOT });
  const port = await pickPort(store.get("port"));
  store.set("port", port);
  backend = new Backend({
    ...loc,
    dataRoot: userData,
    logDir,
    env: {
      NAMMA_DESKTOP_VERSION: app.getVersion(),
      ...(app.isPackaged ? { NAMMA_DESKTOP_EXE: process.execPath } : {}),
      ...(uninstallerPath() ? { NAMMA_DESKTOP_UNINSTALLER: uninstallerPath() } : {}),
    },
    onExit: ({ expected }) => {
      if (bus) bus.stop();
      if (expected || quitting) return;
      bootError = "The local engine stopped unexpectedly.";
      const w = getWindow();
      if (w) w.loadURL(pagesUrl("error.html"));
      showWindow();
    },
  });
  log(`backend: ${loc.python} (app ${loc.appRoot}) port ${port}`);
  await backend.start(port);
  injectToken(backend);
  const healthy = await backend.waitHealthy();
  if (!healthy) {
    bootError = backend.exitInfo
      ? `The local engine exited during start-up (${backend.exitInfo.error || `code ${backend.exitInfo.code}`}).`
      : "The local engine didn't respond within 90 seconds.";
    log(`boot failed: ${bootError}`);
    if (backend.alive()) await backend.stop(1000);
    return false;
  }
  bus = new Bus({ url: backend.url, token: backend.token, onEvent: onBusEvent, isAlive: () => backend.alive(), log });
  bus.start();
  wakeCall();
  // Check for updates right away (quiet), so the answer is ready when the web
  // UI's banner asks via /api/update/check.
  if (app.isPackaged || process.env.NAMMA_DESKTOP_UPDATE_URL) updater.check();
  // The configured assistant name (assistant.name) for the tray and splash.
  backend.api("/api/config").then((r) => {
    const name = r.json && (r.json.assistant_name || r.json.name);
    if (name) { store.set("assistantName", name); refreshTray(); }
  }).catch(() => {});
  return true;
}

async function boot({ retrying = false } = {}) {
  const w = getWindow();
  if (!retrying) { cancelReconnect(); reconnect.attempt = 0; w.loadURL(pagesUrl("splash.html")); }
  const ok = await startBackend();
  if (!getWindow()) return;
  if (!ok && hostedMode() === "hosted") {
    if (bootFailure === "auth") {
      cancelReconnect();
      showConnect({ mode: "hosted", error: bootError || "", reconfigure: "1" });
    } else {
      // Saved and valid, just not reachable right now: retry on our own, no setup page.
      showReconnecting();
      if (!retrying) showWindow();
      scheduleReconnect();
    }
    refreshTray();
    return;
  }
  if (!ok) { win.loadURL(pagesUrl("error.html")); showWindow(); return; }
  cancelReconnect();
  reconnect.attempt = 0;
  refreshTray();
  await win.loadURL(`${backend.url}/`);
  // The overlay follows the agent in use (this computer or a hosted one).
  const oldQuick = getQuick();
  if (oldQuick && oldQuick.webContents.getURL() !== `${backend.url}/quick`) oldQuick.destroy();
  createQuickWindow();
  const oldDoom = getDoomWin();
  if (oldDoom && oldDoom.webContents.getURL() !== `${backend.url}/doom`) oldDoom.destroy();
  if (doomSettings().enabled) createDoomWindow();
  if (pendingLink) {
    const link = pendingLink;
    pendingLink = null;
    if (typeof link === "string") handleDeepLink(link); else sendToPage(link);
  }
}

async function shutdownBackend() {
  stopWatchdog();
  await stopHands();
  if (bus) bus.stop();
  if (backend) await backend.stop();
  if (relay) await relay.stop();
  if (tunnel) { tunnel.stop(); tunnel = null; }
}

/** Use the local engine. The hosted profile stays saved, so switching back needs no setup. */
async function useLocal() {
  cancelReconnect();
  store.set("hostMode", "local");
  store.set("relay", { enabled: false, port: (store.get("relay") || {}).port || RELAY_PORT });
  await shutdownBackend();
  backend = null;
  refreshTray();
  boot();
}

/** Switch to the saved hosted agent (or set one up if there is none). */
async function useHosted() {
  if (!remoteConfig()) { showConnect({ mode: "hosted" }); return; }
  cancelReconnect();
  store.set("hostMode", "hosted");
  await shutdownBackend();
  backend = null;
  refreshTray();
  boot();
}

/** Forget the hosted agent: revoke this computer's key there (best effort), then use this computer. */
async function forgetHosted() {
  const r = store.get("remote");
  if (r && backend && backend.remote && r.deviceId) {
    await backend.api(`/api/devices/${encodeURIComponent(r.deviceId)}`, { method: "DELETE", timeout: 4000 }).catch(() => {});
  }
  store.set("remote", null);
  store.set("tunnelPort", null);
  await useLocal();
}

async function confirmForget() {
  const r = await dialog.showMessageBox(getWindow() || undefined, {
    type: "question", buttons: ["Forget", "Cancel"], defaultId: 1, cancelId: 1,
    message: `Forget the hosted agent on ${savedTarget() || "your server"}?`,
    detail: "This computer's key is revoked there (if it can be reached) and the app switches to this computer. You'd need to set it up again to use it.",
  });
  if (r.response === 0) forgetHosted();
}

// ── IPC (window.nammaDesktop) ───────────────────────────────────────────────

const HEX = /^#[0-9a-f]{6}([0-9a-f]{2})?$/i;

function registerIpc() {
  ipcMain.on("titlebar:set", (e, opts = {}) => {
    const w = BrowserWindow.fromWebContents(e.sender);
    if (!w || w !== getWindow()) return;
    const color = HEX.test(opts.color || "") ? opts.color : null;
    const symbolColor = HEX.test(opts.symbolColor || "") ? opts.symbolColor : null;
    const bg = HEX.test(opts.background || "") ? opts.background : null;
    if (!color || !symbolColor) return;
    try { w.setTitleBarOverlay({ color, symbolColor, height: TITLEBAR_HEIGHT }); } catch (err) { log(`overlay: ${err.message}`); }
    if (bg) w.setBackgroundColor(bg);
    store.set("theme", { band: color, fg: symbolColor, bg: bg || color });
    if (typeof opts.dark === "boolean") nativeTheme.themeSource = opts.dark ? "dark" : "light";
  });
  ipcMain.handle("notify", (_e, opts = {}) => showNotification(opts));
  // Quick Ask: the overlay page only.
  ipcMain.handle("quick:hide", (e) => { if (isQuickSender(e)) hideQuick(); });
  // The nudge card (Phase 20.7): only its own window may use these.
  ipcMain.handle("nudge:current", (e) => (isNudgeSender(e) ? nudgeCurrent : null));
  ipcMain.handle("nudge:close", (e) => { if (isNudgeSender(e)) hideNudge(); });
  ipcMain.handle("nudge:hold", (e) => { if (isNudgeSender(e)) clearTimeout(nudgeTimer); });
  ipcMain.handle("nudge:resize", (e, h) => {
    const w = getNudgeWin();
    if (!isNudgeSender(e) || !w) return;
    w.setBounds(nudgeCard.cardBounds(screen.getPrimaryDisplay().workArea, h));
  });
  ipcMain.handle("orb:hide", (e) => { if (isOrbSender(e)) hideOrb(); });
  // 26.8: "Hey {name}, …" + a task on the screen: Doom's panel takes it (only when Doom is on).
  ipcMain.handle("orb:to-doom", (e, text) => {
    if (!isOrbSender(e) || !doomSettings().enabled || !String(text || "").trim()) return false;
    if (!showDoomPanel()) return false;
    toDoomPanel({ type: "doom-ask", text: String(text).trim().slice(0, 2000) });
    hideOrb();
    return true;
  });
  ipcMain.handle("orb:open-full", (e, sessionId) => {
    if (!isOrbSender(e)) return false;
    const ev = quickAsk.handoffRoute(sessionId);
    if (!ev) return false;
    hideOrb();
    sendToPage(ev);
    showWindow();
    return true;
  });
  ipcMain.handle("wake:status", (e) => (isAppUrl(e.sender.getURL()) ? wakeCall() : null));
  ipcMain.handle("wake:set", (e, on) => (isAppUrl(e.sender.getURL()) ? wakeCall({ enabled: !!on }) : null));
  ipcMain.handle("nudge:open", (e, route) => {
    if (!isNudgeSender(e)) return;
    hideNudge();
    showWindow();
    const r = safeRoute(String(route || "/"));
    if (r) sendToPage({ type: "navigate", route: r });
  });
  ipcMain.handle("quick:resize", (e, h) => {
    if (!isQuickSender(e)) return;
    quickHeight = Number(h) || quickAsk.MIN_HEIGHT;
    const q = getQuick(); const cur = q.getBounds();
    const area = screen.getDisplayMatching(cur).workArea;
    const nb = quickAsk.overlayBounds(area, quickHeight);
    q.setBounds(quickAsk.keepInside(area, { ...cur, height: nb.height }));   // grows up near the bottom
  });
  ipcMain.handle("quick:compose", (e, ticked = {}) => (isQuickSender(e)
    ? capture.contextBlock(quickCtx, { window: !!ticked.window, selection: !!ticked.selection }) : ""));
  ipcMain.handle("quick:screenshot", (e) => (isQuickSender(e) ? quickScreenshot() : null));
  ipcMain.handle("quick:open-full", (e, sessionId) => {
    if (!isQuickSender(e)) return false;
    const ev = quickAsk.handoffRoute(sessionId);
    if (!ev) return false;
    hideQuick();
    sendToPage(ev);
    showWindow();
    return true;
  });
  // Quick Ask settings: the main app page only.
  ipcMain.handle("quick:settings", (e) => (isAppUrl(e.sender.getURL())
    ? { ...quickSettings(), registered: quickShortcut, defaultShortcut: quickAsk.DEFAULT_SHORTCUT,
      suggestions: doom.suggestionsFor(quickAsk.FALLBACKS, doomShortcut.ok ? doomShortcut.accelerator : null) } : null));
  ipcMain.handle("quick:set", (e, opts = {}) => {
    if (!isAppUrl(e.sender.getURL())) return null;
    if (typeof opts.selection === "boolean") store.set("quickAsk", { ...quickSettings(), selection: opts.selection });
    const res = typeof opts.shortcut === "string" ? applyQuickShortcut(opts.shortcut) : quickShortcut;
    return { ...quickSettings(), registered: res, current: quickShortcut };
  });
  // Doom's panel (26.2): only its own window may use these.
  // The hidden capture page (26.4): only it may use these.
  ipcMain.handle("frames:pick", (e, id) => { if (isFramesSender(e)) framesPick.push(String(id)); return true; });
  ipcMain.on("frames:frame", (e, meta, bytes) => {
    if (isFramesSender(e) && meta && bytes && typeof bytes.byteLength === "number") postFrame(meta, bytes);
  });
  // 26.13: Windows before 10 2004 — Doom's panel and layer step aside for the moment of a picture.
  ipcMain.handle("frames:hide", (e, on) => {
    if (!isFramesSender(e)) return false;
    const wins = [getDoomWin(), ...[...layerWins.values()].map((l) => l.win)].filter((w) => w && !w.isDestroyed());
    for (const w of wins) w.setOpacity(on ? 0 : 1);
    return true;
  });
  ipcMain.on("frames:log", (e, line) => { if (isFramesSender(e)) log(`frames page: ${String(line).slice(0, 300)}`); });
  ipcMain.handle("doom:hide", (e) => { if (isDoomSender(e)) hideDoomPanel(); });
  ipcMain.handle("doom:typing", (e, on) => { if (isDoomSender(e)) doomTyping(!!on); });
  ipcMain.handle("doom:state", (e, phase) => {
    if (!isDoomSender(e) || !["closed", "listening", "typing", "running"].includes(phase)) return;
    // A new ask clears Guide-mode ink from the last one (26.3).
    if (phase === "running" && doomState.phase !== "running") onLayerEvent({ op: "clear", what: "ink" });
    const wasListening = doomState.phase === "listening";
    doomState.phase = phase;
    syncFrames();                       // capture runs while a run does (26.4)
    if (wasListening !== (phase === "listening")) refreshTray();   // 26.8: the tooltip's listening marker
  });
  ipcMain.handle("doom:resize", (e, h) => {
    const w = getDoomWin();
    if (!isDoomSender(e) || !w) return;
    doomHeight = Number(h) || doom.PANEL_MIN_HEIGHT;
    const cur = w.getBounds();
    const area = screen.getDisplayMatching(cur).workArea;
    w.setBounds(quickAsk.keepInside(area, { ...cur, height: doom.panelBounds(area, doomHeight).height }));
  });
  ipcMain.handle("doom:open-full", (e, sessionId) => {
    if (!isDoomSender(e)) return false;
    const ev = quickAsk.handoffRoute(sessionId);
    if (!ev) return false;
    hideDoomPanel();
    sendToPage(ev);
    showWindow();
    return true;
  });
  // The on-screen layer (26.3): the page asks for clicks only while the pointer is over an ink ×.
  ipcMain.handle("layer:mouse", (e, on) => {
    if (!isLayerSender(e)) return;
    const w = BrowserWindow.fromWebContents(e.sender);
    if (w) w.setIgnoreMouseEvents(!on, { forward: true });
  });
  // Doom's shortcut settings (26.1): the main app page only.
  ipcMain.handle("doom:settings", (e) => (isAppUrl(e.sender.getURL()) ? doomSettingsView() : null));
  // 26.12: "Check my setup" runs on this PC: the local engine, or with a hosted agent the hands.
  ipcMain.handle("doom:check", async (e, parts) => {
    if (!isAppUrl(e.sender.getURL())) return null;
    const host = doomHost();
    if (!host) return { ok: false, error: isRemote() ? "Turn Doom on first: the check runs in Doom's helper on this PC." : "The engine isn't running." };
    try {
      const r = await backendRequest(`${host.url}/api/doom/check`,
        { method: "POST", token: host.token, body: parts ? { parts } : {}, timeout: 90000 });
      return r.json || { ok: false, error: `HTTP ${r.status}` };
    } catch (err) { return { ok: false, error: err.message }; }
  });
  ipcMain.handle("doom:set", async (e, opts = {}) => {
    if (!isAppUrl(e.sender.getURL())) return null;
    const s = doomSettings();
    const next = { ...s };
    if (typeof opts.enabled === "boolean") next.enabled = opts.enabled;
    if (doom.TRIGGERS.includes(opts.trigger)) next.trigger = opts.trigger;
    store.set("doom", next);
    let res = null;
    if (typeof opts.enabled === "boolean" && opts.enabled !== s.enabled) syncHands();
    if (typeof opts.enabled === "boolean" && opts.enabled !== s.enabled) {
      if (next.enabled) startDoom(); else applyDoomShortcut(next.shortcut);
      res = doomShortcut;
      refreshTray();
    }
    if (typeof opts.shortcut === "string" && next.enabled) {
      res = applyDoomShortcut(opts.shortcut);
      if (res.ok) { doomMoved = null; store.set("doom", { ...doomSettings(), chosen: true }); }
    }
    return doomSettingsView(res);
  });
  ipcMain.handle("open-external", (_e, url) => {
    if (typeof url === "string" && /^(https?:|mailto:)/i.test(url)) { shell.openExternal(url); return true; }
    return false;
  });
  ipcMain.handle("autostart:get", () => ({ supported: process.platform !== "linux", enabled: loginItem() }));
  ipcMain.handle("autostart:set", (_e, on) => ({ enabled: setLoginItem(!!on) }));
  ipcMain.handle("update:check", () => updater.check({ userInitiated: true }));
  ipcMain.handle("update:install", () => updater.apply());
  ipcMain.handle("app:info", () => ({
    version: app.getVersion(), electron: process.versions.electron, platform: process.platform,
    packaged: app.isPackaged, userData, logDir, port: backend && backend.port,
    remote: isRemote() ? backend.url : null,
  }));
  ipcMain.handle("logs:reveal", () => shell.openPath(logDir));
  ipcMain.handle("boot:info", (e) => (isBootPage(e.sender) ? {
    name: appName(), detail: bootError, tail: backend ? backend.tail() : "",
    logFile: backend ? backend.logFile : path.join(logDir, "backend.log"),
    hosted: hostedMode() === "hosted", target: savedTarget(), failure: bootFailure,
    attempt: reconnect.attempt, nextAt: reconnect.nextAt,
    saved: store.get("remote") ? { target: savedTarget(), via: store.get("remote").via || "direct" } : null,
  } : null));
  ipcMain.handle("boot:retry", async (e) => {
    if (!isBootPage(e.sender)) return false;
    if (backend && backend.alive()) await backend.stop(1000);
    if (reconnect.timer) { cancelReconnect(); boot({ retrying: true }); return true; }
    boot();
    return true;
  });
  ipcMain.handle("boot:change", (e) => { if (!isBootPage(e.sender)) return false; cancelReconnect(); showConnect({ mode: "hosted" }); return true; });
  ipcMain.handle("boot:use-hosted", async (e) => { if (!isBootPage(e.sender)) return false; await useHosted(); return true; });
  ipcMain.handle("boot:forget-hosted", async (e) => { if (!isBootPage(e.sender)) return false; await forgetHosted(); return true; });
  ipcMain.handle("boot:quit", (e) => { if (isBootPage(e.sender)) { quitting = true; app.quit(); } });
  // Remote mode: pair with an agent elsewhere (connect page only).
  ipcMain.handle("boot:connect", async (e, opts = {}) => {
    if (!isBootPage(e.sender)) return { ok: false };
    const r = opts.via === "ssh" ? await connectSsh(opts) : await connectDirect(opts);
    if (!r.ok) return r;
    await shutdownBackend();
    boot();
    return { ok: true };
  });
  // "Back" on the connect page: return to the agent that is still running.
  ipcMain.handle("boot:back", async (e) => {
    if (!isBootPage(e.sender) || !backend || !backend.alive()) return false;
    await getWindow().loadURL(`${backend.url}/`);
    return true;
  });
  ipcMain.handle("boot:can-go-back", (e) => isBootPage(e.sender) && !!(backend && backend.alive()));
  ipcMain.handle("boot:ssh-defaults", (e) => (isBootPage(e.sender)
    ? { ssh: !!findSsh(), keys: defaultKeys(), last: (store.get("remote") || {}).ssh || null } : null));
  ipcMain.handle("boot:pick-key", async (e) => {
    if (!isBootPage(e.sender)) return "";
    const r = await dialog.showOpenDialog(getWindow() || undefined, {
      title: "Choose your SSH private key", defaultPath: path.join(require("os").homedir(), ".ssh"),
      properties: ["openFile", "showHiddenFiles"],
    });
    return r.canceled || !r.filePaths[0] ? "" : r.filePaths[0];
  });
  // The app's Settings → Devices: which mode we're in, and phones through the desktop.
  ipcMain.handle("host:info", (e) => (isAppUrl(e.sender.getURL()) ? hostInfo() : null));
  ipcMain.handle("host:change", (e, mode) => {
    if (!isAppUrl(e.sender.getURL())) return false;
    if (mode === "local") { if (isRemote()) useLocal(); }
    else if (mode === "hosted" && !isRemote() && remoteConfig()) useHosted();     // the saved one, no setup
    else if (mode === "forget") confirmForget();
    else showConnect({ mode: "hosted" });
    return true;
  });
  ipcMain.handle("relay:set", async (e, on, port) => {
    if (!isAppUrl(e.sender.getURL()) || !isRemote()) return null;
    const p = Number(port) || RELAY_PORT;
    return on ? startRelay(p) : stopRelay();
  });
  ipcMain.handle("relay:pairing", async (e) => {
    if (!isAppUrl(e.sender.getURL()) || !isRemote() || !relay || !relay.running) return { ok: false, error: "Turn on phone access first." };
    const url = relay.urls()[0];
    if (!url) return { ok: false, error: "This computer has no network address phones can use." };
    const r = await backend.api("/api/devices/pairing", { method: "POST", body: { label: "Phone (via desktop)", url } });
    return r.status === 200 && r.json ? r.json : { ok: false, error: (r.json && r.json.error) || `The hosted agent answered HTTP ${r.status}.` };
  });
  ipcMain.handle("boot:use-local", async (e) => {
    if (!isBootPage(e.sender)) return false;
    await useLocal();
    return true;
  });
}

// ── connecting to a hosted agent ────────────────────────────────────────────

async function connectDirect(opts) {
  const os = require("os");
  const r = await pairRemote(opts.url, String(opts.code || ""), `${os.hostname()} (desktop)`, { appVersion: app.getVersion() });
  if (!r.ok) return r;
  store.set("remote", { via: "direct", url: r.url, token: sealToken(r.token), deviceId: r.deviceId, name: r.name,
    lastRoute: `direct:${r.url}` });
  store.set("hostMode", "hosted");
  return { ok: true };
}

/** SSH: open the tunnel, get a pairing code (minted over SSH, or typed), pair. */
async function connectSsh(opts) {
  const os = require("os");
  const t = parseTarget(opts.target);
  if (!t) return { ok: false, error: "Enter the server as user@host, e.g. ubuntu@203.0.113.7" };
  const sshCfg = { target: targetString(t), keyFile: String(opts.keyFile || ""), remotePort: Number(opts.remotePort) || 8000 };
  // A separate tunnel for the attempt: a failed try must not break the agent you're using now.
  const attempt = new SshTunnel({ target: sshCfg.target, keyFile: sshCfg.keyFile, remotePort: sshCfg.remotePort, log });
  const up = await attempt.start();
  if (!up.ok) return up;
  const base = attempt.url;
  let info;
  try { info = await callUrl(`${base}/api/gateway/info`, { timeout: 8000 }); } catch (err) { info = null; }
  if (!info || !info.json || info.json.product !== "namma-agent") {
    attempt.stop();
    return { ok: false, error: `SSH works, but no Namma Agent answered on the server's port ${sshCfg.remotePort}. Is the service running (sudo systemctl status namma-agent)?` };
  }
  let code = String(opts.code || "").trim();
  if (!code) {
    // Without a master token the tunnel counts as "this machine" on the server,
    // so it may mint a code directly; otherwise ask the server over SSH.
    const direct = await callUrl(`${base}/api/devices/pairing`, { method: "POST", body: { label: "Desktop (SSH)" }, timeout: 8000 }).catch(() => null);
    if (direct && direct.status === 200 && direct.json && direct.json.code) code = direct.json.code;
    else {
      const minted = await attempt.mintCode();
      if (!minted.ok) { attempt.stop(); return { ok: false, needCode: true, error: minted.error }; }
      code = minted.code;
    }
  }
  const r = await pairRemote(base, code, `${os.hostname()} (desktop)`, { appVersion: app.getVersion() });
  attempt.stop();
  if (!r.ok) return r;
  store.set("tunnelPort", attempt.localPort);
  store.set("remote", { via: "ssh", url: base, ssh: sshCfg, token: sealToken(r.token), deviceId: r.deviceId, name: r.name,
    lastRoute: `ssh:${sshCfg.target}` });
  store.set("hostMode", "hosted");
  return { ok: true };
}

// ── app events ──────────────────────────────────────────────────────────────

app.on("second-instance", (_e, argv) => {
  const link = findDeepLink(argv);
  if (link) handleDeepLink(link); else showWindow();
});

app.on("open-url", (e, url) => { e.preventDefault(); if (app.isReady()) handleDeepLink(url); else pendingLink = url; });

app.whenReady().then(() => {
  pages.servePages(protocol, path.join(__dirname, "pages"));
  if (app.isPackaged) app.setAsDefaultProtocolClient(PROTOCOL);
  ensureToastShortcut();
  Menu.setApplicationMenu(null);
  registerIpc();
  permissions();
  createWindow();
  createTray();
  // Show/hide from anywhere. Best-effort: another app may own the chord.
  try { globalShortcut.register("CommandOrControl+Alt+N", toggleWindow); } catch { /* taken */ }
  // Quick Ask (19.1): Alt+Space by default, rebindable in Settings → Behavior.
  applyQuickShortcut(quickSettings().shortcut, { ignoreDoom: true });
  // Doom (26.1): after Quick Ask, so a Quick Ask already on Ctrl+Alt+Space keeps it.
  startDoom();
  boot();
  // Back from sleep: reconnect a waiting hosted session right away instead of at the next retry.
  // Phase 22.3: the wake word closes the microphone while the screen is locked.
  powerMonitor.on("lock-screen", () => { wakeCall({ locked: true }); hideOrb(); });
  powerMonitor.on("unlock-screen", () => { wakeCall({ locked: false }); });
  powerMonitor.on("resume", () => { if (reconnect.timer) { cancelReconnect(); boot({ retrying: true }); } });
  // The on-screen layer (26.3) follows the displays: one window each, rebuilt on any change.
  for (const ev of ["display-added", "display-removed", "display-metrics-changed"]) {
    screen.on(ev, () => {
      if (layerWins.size) syncLayers();
      if (getFramesWin()) { stopFrames(); setTimeout(syncFrames, 300); }   // new display set, new streams
    });
  }
  // And again every 6 hours for long-running sessions (quiet; notifies once).
  if (app.isPackaged) setInterval(() => updater.check(), 6 * 60 * 60 * 1000);
});

// Test hook for driving the shell from a Node inspector session (verification
// of the tray menu etc.). Off unless NAMMA_DESKTOP_DEBUG=1.
if (process.env.NAMMA_DESKTOP_DEBUG === "1") {
  globalThis.__nammaDesktop = {
    get tray() { return tray; }, get win() { return win; }, get backend() { return backend; },
    store, showNotification, handleDeepLink, buildTrayMenu, setLoginItem, loginItem, updater,
    openQuick, hideQuick, get quickWin() { return getQuick(); }, get quickShortcut() { return quickShortcut; },
    get doomShortcut() { return doomShortcut; }, get doomMoved() { return doomMoved; }, doomState, onDoomShortcut,
    get doomWin() { return getDoomWin(); }, showDoomPanel, hideDoomPanel, doomAct,
    onDoomKeyUp, applyDoomShortcut, startDoom, doomSettingsView, openDoomFrom,
    onLayerEvent, syncLayers, closeLayers, layerWins, layerRoute,
    onCaptureEvent, syncFrames, stopFrames, framesStats, get framesWin() { return getFramesWin(); },
  };
}

let finalQuit = false;
app.on("before-quit", (e) => {
  quitting = true;
  if (finalQuit) return;
  e.preventDefault();
  finalQuit = true;
  globalShortcut.unregisterAll();
  shutdownBackend().finally(() => app.quit());
});

app.on("window-all-closed", () => { if (process.platform !== "darwin") app.quit(); });
