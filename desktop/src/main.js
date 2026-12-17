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
const pages = require("./pages");

// Boot pages are served on namma-page:// (see pages.js); the scheme has to be
// registered before the app is ready.
pages.registerPageScheme(protocol);

const { Backend, locate, pickPort, request: backendRequest } = require("./backend");
const { RemoteBackend, pairRemote, call: callUrl } = require("./remote");
const { SshTunnel, parseTarget, targetString, defaultKeys, findSsh } = require("./ssh");
const { PhoneRelay, DEFAULT_PORT: RELAY_PORT } = require("./relay");
const { classifyFailure, altUrlsFrom, routeOrder, routeKey, bootMode, retryDelay } = require("./hosted");
const { Bus } = require("./bus");
const { PROTOCOL, findDeepLink, parseDeepLink, safeRoute } = require("./deeplink");
const { Store } = require("./store");
const { createUpdater } = require("./updater");
const { LEGACY_DEV_SHORTCUTS, STRAY_SHORTCUTS, toastIdentity } = require("./toast");
const { attachContextMenu } = require("./contextMenu");
const windowState = require("./windowState");
const quickAsk = require("./quickask");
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
});

let win = null;
let tray = null;
let backend = null;
let bus = null;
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
  wc.on("before-input-event", (e, input) => {
    if (input.type !== "keyDown") return;
    const devtools = (input.control || input.meta) && input.shift && input.key.toLowerCase() === "i";
    if ((devtools || input.key === "F12") && (!app.isPackaged || process.env.NAMMA_DESKTOP_DEVTOOLS)) {
      wc.toggleDevTools(); e.preventDefault();
    }
    if (input.key === "F5" || ((input.control || input.meta) && input.key.toLowerCase() === "r")) {
      if (!isBootPage(wc)) { wc.reload(); e.preventDefault(); }
    }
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

function applyQuickShortcut(wanted) {
  const prev = quickShortcut.ok ? quickShortcut.accelerator : null;
  const res = quickAsk.registerShortcut(globalShortcut, wanted, () => { openQuick(); }, prev);
  if (res.ok) {
    quickShortcut = res;
    store.set("quickAsk", { ...quickSettings(), shortcut: res.accelerator });
  } else if (!quickShortcut.ok) {
    quickShortcut = res;
  }
  log(`quick ask shortcut ${res.accelerator}: ${res.ok ? "registered" : res.error}`);
  return res;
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
  tray.setToolTip(voiceOrb.trayTooltip(appName(), wakeState));
  tray.setContextMenu(buildTrayMenu());
  tray.on("click", toggleWindow);
  tray.on("double-click", showWindow);
}

const refreshTray = () => { if (tray) { tray.setContextMenu(buildTrayMenu()); tray.setToolTip(voiceOrb.trayTooltip(appName(), wakeState)); } };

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
  if (pendingLink) {
    const link = pendingLink;
    pendingLink = null;
    if (typeof link === "string") handleDeepLink(link); else sendToPage(link);
  }
}

async function shutdownBackend() {
  stopWatchdog();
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
    ? { ...quickSettings(), registered: quickShortcut, defaultShortcut: quickAsk.DEFAULT_SHORTCUT, suggestions: quickAsk.FALLBACKS } : null));
  ipcMain.handle("quick:set", (e, opts = {}) => {
    if (!isAppUrl(e.sender.getURL())) return null;
    if (typeof opts.selection === "boolean") store.set("quickAsk", { ...quickSettings(), selection: opts.selection });
    const res = typeof opts.shortcut === "string" ? applyQuickShortcut(opts.shortcut) : quickShortcut;
    return { ...quickSettings(), registered: res, current: quickShortcut };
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
  applyQuickShortcut(quickSettings().shortcut);
  boot();
  // Back from sleep: reconnect a waiting hosted session right away instead of at the next retry.
  // Phase 22.3: the wake word closes the microphone while the screen is locked.
  powerMonitor.on("lock-screen", () => { wakeCall({ locked: true }); hideOrb(); });
  powerMonitor.on("unlock-screen", () => { wakeCall({ locked: false }); });
  powerMonitor.on("resume", () => { if (reconnect.timer) { cancelReconnect(); boot({ retrying: true }); } });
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
