// Phase 19: Quick Ask overlay logic and the context-capture backends (mocked; no Electron).
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const qa = require("../src/quickask");
const cap = require("../src/capture");

// ── shortcuts ────────────────────────────────────────────────────────────────

test("shortcuts need a modifier and one key", () => {
  assert.equal(qa.normalizeAccelerator("Alt+Space"), "Alt+Space");
  assert.equal(qa.normalizeAccelerator("ctrl+shift+k"), "Ctrl+Shift+K");
  assert.equal(qa.normalizeAccelerator("CommandOrControl+Alt+f5"), "CommandOrControl+Alt+F5");
  for (const bad of ["Space", "K", "Shift+K", "Alt+Alt+K", "Alt+Banana", "Alt+", "", null, "Alt+Shift+Ctrl+Super+K"]) {
    assert.equal(qa.normalizeAccelerator(bad), null, String(bad));
  }
});

function fakeShortcuts(taken = []) {
  const owned = new Map(taken.map((t) => [t, "other app"]));
  return {
    owned,
    register(a, fn) { if (owned.has(a)) return false; owned.set(a, fn); return true; },
    unregister(a) { owned.delete(a); },
    isRegistered(a) { return owned.has(a); },
  };
}

test("registers the default and replaces the old shortcut on rebinding", () => {
  const gs = fakeShortcuts();
  const fire = () => {};
  const a = qa.registerShortcut(gs, qa.DEFAULT_SHORTCUT, fire, null);
  assert.deepEqual(a, { ok: true, accelerator: "Alt+Space" });
  const b = qa.registerShortcut(gs, "Ctrl+Shift+K", fire, a.accelerator);
  assert.equal(b.ok, true);
  assert.equal(gs.isRegistered("Alt+Space"), false);
  assert.equal(gs.owned.get("Ctrl+Shift+K"), fire);
});

test("a taken shortcut is reported with free alternatives, and the old one stays", () => {
  const gs = fakeShortcuts(["Alt+Space", "Alt+Shift+Space"]);
  const r = qa.registerShortcut(gs, "Alt+Space", () => {}, null);
  assert.equal(r.ok, false);
  assert.equal(r.error, "taken");
  assert.ok(!r.suggestions.includes("Alt+Shift+Space") && r.suggestions.length > 0);
  const gs2 = fakeShortcuts(["Ctrl+Shift+K"]);
  qa.registerShortcut(gs2, "Alt+Space", () => {}, null);
  assert.equal(qa.registerShortcut(gs2, "Ctrl+Shift+K", () => {}, "Alt+Space").ok, false);
  // unregistering happens only once the new one is free… so the caller keeps its record
});

test("the full window's Ctrl+Alt+N can't be taken, and junk is refused", () => {
  const gs = fakeShortcuts();
  assert.equal(qa.registerShortcut(gs, "Ctrl+Alt+N", () => {}, null).error, "reserved");
  assert.equal(qa.registerShortcut(gs, "CommandOrControl+Alt+N", () => {}, null).error, "reserved");
  assert.equal(qa.registerShortcut(gs, "Q", () => {}, null).error, "invalid");
  assert.equal(gs.owned.size, 0);
});

// ── window placement and hand-off ─────────────────────────────────────────────

test("the overlay sits centred in the top third and never outgrows the screen", () => {
  const wa = { x: 1920, y: 0, width: 1920, height: 1040 };
  const b = qa.overlayBounds(wa, 200);
  assert.equal(b.width, qa.WIDTH);
  assert.equal(b.x, 1920 + (1920 - qa.WIDTH) / 2);
  assert.ok(b.y < wa.height / 3);
  assert.equal(qa.overlayBounds(wa, 5000).height, Math.round(1040 * 0.6));
  assert.equal(qa.overlayBounds(wa, 10).height, qa.MIN_HEIGHT);
  assert.ok(qa.overlayBounds({ x: 0, y: 0, width: 400, height: 700 }).width <= 400);
});

test("Quick Ask opens where it was dragged, if that spot is still on a screen", () => {
  const left = { x: 0, y: 0, width: 1920, height: 1040 };
  const right = { x: 1920, y: 0, width: 1920, height: 1040 };
  const centred = qa.overlayBounds(left, 200);
  assert.deepEqual(qa.placeOverlay(left, 200, null, [left, right]), centred);
  const moved = qa.placeOverlay(left, 200, { x: 2500, y: 700 }, [left, right]);
  assert.deepEqual([moved.x, moved.y, moved.width, moved.height], [2500, 700, qa.WIDTH, 200]);
  // the screen it was on is gone: back to the centre of the cursor's screen
  assert.deepEqual(qa.placeOverlay(left, 200, { x: 2500, y: 700 }, [left]), centred);
  // near the bottom edge it is pulled up so the whole box shows
  const low = qa.placeOverlay(left, 400, { x: 100, y: 1000 }, [left]);
  assert.equal(low.y, 1040 - 400);
  assert.deepEqual(qa.keepInside(left, { x: 1800, y: -20, width: 680, height: 132 }), { x: 1240, y: 0, width: 680, height: 132 });
});

test("open in full chat hands over a session id, nothing else", () => {
  assert.deepEqual(qa.handoffRoute("s_abc-123"), { type: "open-session", sessionId: "s_abc-123" });
  for (const bad of ["../x", "a/b", "", null, "x".repeat(81), "javascript:alert(1)"]) {
    assert.equal(qa.handoffRoute(bad), null);
  }
});

test("Linux: Wayland uses the GlobalShortcuts portal, X11 the native API", () => {
  assert.deepEqual(qa.linuxShortcutPlan({ XDG_SESSION_TYPE: "wayland" }, "linux").switches,
    [["enable-features", "GlobalShortcutsPortal"]]);
  assert.equal(qa.linuxShortcutPlan({ WAYLAND_DISPLAY: "wayland-0" }, "linux").backend, "portal");
  assert.equal(qa.linuxShortcutPlan({ XDG_SESSION_TYPE: "x11", DISPLAY: ":0" }, "linux").backend, "x11");
  assert.deepEqual(qa.linuxShortcutPlan({}, "win32").switches, []);
});

// ── capture backends ──────────────────────────────────────────────────────────

function fakeClipboard(initial = { text: "user's own clip", formats: { "text/plain": Buffer.from("user's own clip") } }) {
  const c = {
    text: initial.text, formats: { ...initial.formats }, log: [],
    availableFormats() { return Object.keys(this.formats); },
    readBuffer(f) { return this.formats[f]; },
    writeBuffer(f, b) { this.formats[f] = b; if (f === "text/plain") this.text = b.toString(); },
    readText() { return this.text; },
    writeText(t) { this.text = t; this.formats = { "text/plain": Buffer.from(t) }; this.log.push(t); },
    clear() { this.text = ""; this.formats = {}; },
  };
  return c;
}

test("backend choice per system", () => {
  assert.equal(cap.backendFor("win32", {}), "win32");
  assert.equal(cap.backendFor("darwin", {}), "darwin");
  assert.equal(cap.backendFor("linux", { XDG_SESSION_TYPE: "wayland" }), "wayland");
  assert.equal(cap.backendFor("linux", { DISPLAY: ":0" }), "x11");
  assert.equal(cap.backendFor("aix", {}), "none");
});

test("Windows: one PowerShell run reads the window and copies; the clipboard is put back", async () => {
  const clip = fakeClipboard();
  const calls = [];
  const run = async (cmd, args, opts) => {
    calls.push({ cmd, args, opts });
    if (opts.env.NAMMA_QA_COPY === "1") clip.writeText("the selected words");   // the app answered Ctrl+C
    return { ok: true, stdout: '{"title":"Budget.xlsx - Excel","app":"EXCEL","copied":true}\r\n' };
  };
  const ctx = await cap.captureContext({ clipboard: clip, run, platform: "win32", env: {} });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].cmd, "powershell.exe");
  assert.ok(calls[0].args.includes("-EncodedCommand"));
  assert.equal(Buffer.from(calls[0].args[calls[0].args.length - 1], "base64").toString("utf16le"), cap.WIN_SCRIPT);
  assert.deepEqual(ctx.window, { title: "Budget.xlsx - Excel", app: "EXCEL", copied: true });
  assert.equal(ctx.selection, "the selected words");
  assert.equal(clip.readText(), "user's own clip");
});

test("Windows: with selection reading off, no copy keystroke is sent", async () => {
  const clip = fakeClipboard();
  let env;
  const run = async (_c, _a, opts) => { env = opts.env; return { ok: true, stdout: '{"title":"x","app":"y","copied":false}' }; };
  const ctx = await cap.captureContext({ clipboard: clip, run, platform: "win32", env: {}, selection: false });
  assert.equal(env.NAMMA_QA_COPY, "0");
  assert.equal(ctx.selection, "");
  assert.deepEqual(clip.log, []);
});

test("nothing selected: the selection is empty and the clipboard is unchanged", async () => {
  const clip = fakeClipboard();
  const run = async () => ({ ok: true, stdout: '{"title":"Notepad","app":"notepad","copied":true}' });
  const ctx = await cap.captureContext({ clipboard: clip, run, platform: "win32", env: {} });
  assert.equal(ctx.selection, "");
  assert.equal(clip.readText(), "user's own clip");
});

test("an image on the clipboard survives the copy", async () => {
  const png = Buffer.from([0x89, 0x50, 0x4e, 0x47]);
  const clip = fakeClipboard({ text: "", formats: { "image/png": png } });
  const run = async (_c, _a, o) => { if (o.env.NAMMA_QA_COPY === "1") clip.writeText("sel"); return { ok: true, stdout: '{"title":"a","app":"b"}' }; };
  const ctx = await cap.captureContext({ clipboard: clip, run, platform: "win32", env: {} });
  assert.equal(ctx.selection, "sel");
  assert.deepEqual(clip.formats, { "image/png": png });
});

test("macOS: System Events for the window and the copy", async () => {
  const clip = fakeClipboard();
  const scripts = [];
  const run = async (cmd, args) => {
    scripts.push(args[1]);
    if (args[1].includes("keystroke")) { clip.writeText("mac words"); return { ok: true, stdout: "" }; }
    return { ok: true, stdout: "Safari\nApple — Start Page\n" };
  };
  const ctx = await cap.captureContext({ clipboard: clip, run, platform: "darwin", env: {} });
  assert.deepEqual(ctx.window, { app: "Safari", title: "Apple — Start Page" });
  assert.equal(ctx.selection, "mac words");
  assert.equal(clip.readText(), "user's own clip");
  const denied = await cap.activeWindowDarwin(async () => ({ ok: false, stdout: "" }));
  assert.match(denied.error, /Accessibility/);
});

test("X11: xdotool and xprop for the window, PRIMARY for the selection (no keystroke)", async () => {
  const clip = fakeClipboard();
  const run = async (cmd, args) => {
    if (cmd === "xdotool" && args[0] === "getactivewindow") return { ok: true, stdout: "4194311\n" };
    if (cmd === "xdotool") return { ok: true, stdout: "README.md - Visual Studio Code\n" };
    if (cmd === "xprop") return { ok: true, stdout: 'WM_CLASS(STRING) = "code", "Code"\n' };
    if (cmd === "xclip") return { ok: true, stdout: "primary text" };
    return { ok: false, stdout: "" };
  };
  const ctx = await cap.captureContext({ clipboard: clip, run, platform: "linux", env: { DISPLAY: ":0" } });
  assert.deepEqual(ctx.window, { title: "README.md - Visual Studio Code", app: "Code" });
  assert.equal(ctx.selection, "primary text");
  assert.deepEqual(clip.log, []);
  const missing = await cap.activeWindowX11(async () => ({ ok: false, stdout: "" }));
  assert.match(missing.error, /xdotool/);
});

test("Wayland: no window access, the primary selection through wl-paste", async () => {
  const run = async (cmd) => (cmd === "wl-paste" ? { ok: true, stdout: "wayland words" } : { ok: false, stdout: "" });
  const ctx = await cap.captureContext({ clipboard: fakeClipboard(), run, platform: "linux", env: { WAYLAND_DISPLAY: "w" } });
  assert.match(ctx.window.error, /Wayland/);
  assert.equal(ctx.selection, "wayland words");
});

test("only ticked chips are sent, and a selection can't break out of its fence", () => {
  const ctx = { window: { title: "Inbox", app: "OUTLOOK" }, selection: "has ``` fence" };
  assert.equal(cap.contextBlock(ctx, {}), "");
  const w = cap.contextBlock(ctx, { window: true });
  assert.match(w, /Active window: Inbox — OUTLOOK/);
  assert.doesNotMatch(w, /fence/);
  const s = cap.contextBlock(ctx, { selection: true });
  assert.match(s, /````\nhas ``` fence\n````/);
  assert.equal(cap.contextBlock({ window: { error: "x" }, selection: "" }, { window: true, selection: true }), "");
  assert.equal(cap.contextBlock(null, { window: true }), "");
});

test("long selections are capped", async () => {
  const clip = fakeClipboard();
  const run = async (_c, _a, o) => { if (o.env.NAMMA_QA_COPY === "1") clip.writeText("x".repeat(50000)); return { ok: true, stdout: "{}" }; };
  const ctx = await cap.captureContext({ clipboard: clip, run, platform: "win32", env: {} });
  assert.equal(ctx.selection.length, cap.MAX_SELECTION);
});

// Electron 45's main-process clipboard is the async Clipboard API: read() gives items whose
// data is read lazily and which can't be written back, so they are copied into new items.
class FakeItem { constructor(data) { this.data = data; this.fresh = true; } get types() { return Object.keys(this.data); } }
function fakeAsyncClipboard(initial) {
  const c = {
    items: initial,
    async readText() { const it = this.items.find((i) => i["text/plain"]); return it ? it["text/plain"].toString() : ""; },
    async writeText(t) { this.items = [{ "text/plain": Buffer.from(t) }]; },
    async read() {
      const snapshot = () => c.items;          // lazy: reads whatever is there when asked
      return c.items.map((_, n) => ({ types: Object.keys(c.items[n]), async getType(t) { return snapshot()[n]?.[t]; } }));
    },
    async write(list) {
      if (!list.every((i) => i instanceof FakeItem)) throw new Error("construct a new ClipboardItem to write");
      this.items = list.map((i) => ({ ...i.data }));
    },
    async clear() { this.items = []; },
  };
  return c;
}

test("async clipboard: the selection is read and every format is put back", async () => {
  const png = Buffer.from([0x89, 0x50]);
  const clip = fakeAsyncClipboard([{ "text/plain": Buffer.from("user's clip"), "image/png": png }]);
  const run = async (_c, _a, o) => { if (o.env.NAMMA_QA_COPY === "1") await clip.writeText("async selection"); return { ok: true, stdout: '{"title":"Doc","app":"WINWORD"}' }; };
  const ctx = await cap.captureContext({ clipboard: clip, ClipboardItem: FakeItem, run, platform: "win32", env: {} });
  assert.equal(ctx.selection, "async selection");
  assert.equal(await clip.readText(), "user's clip");
  assert.deepEqual(clip.items[0]["image/png"], png);
});

test("async clipboard: an empty clipboard stays empty", async () => {
  const clip = fakeAsyncClipboard([]);
  const run = async () => ({ ok: true, stdout: '{"title":"Doc","app":"x"}' });
  const ctx = await cap.captureContext({ clipboard: clip, ClipboardItem: FakeItem, run, platform: "win32", env: {} });
  assert.equal(ctx.selection, "");
  assert.deepEqual(clip.items, []);
});
