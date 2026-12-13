// Quick Ask context chips (Phase 19.2): the active window's title and app, and the
// selected text. Read once, when the overlay opens: before it takes focus, so the
// copy keystroke reaches the app the user was in. Kept in the main process only;
// a chip goes to the agent only if the user ticks it, and all of it is dropped
// when the overlay hides. The screenshot chip is separate (main.js, desktopCapturer)
// and is taken only when its box is ticked.
//
// Every OS command goes through an injected `run(cmd, args, {input, timeout})`, so
// each backend is tested with mocks.
"use strict";

const { execFile } = require("child_process");

const MAX_SELECTION = 20000;

// Windows: one PowerShell run reads the foreground window, waits for the user to let
// go of the shortcut's modifiers (else Ctrl+C would arrive as Ctrl+Alt+C), then sends
// Ctrl+C. Sent as -EncodedCommand: the script is fixed, and the only input (whether
// to copy) travels in an environment variable.
const WIN_SCRIPT = String.raw`
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @"
using System; using System.Runtime.InteropServices; using System.Text;
public static class NammaFg {
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p);
  [DllImport("user32.dll")] public static extern short GetAsyncKeyState(int k);
}
"@
$h = [NammaFg]::GetForegroundWindow()
$sb = New-Object System.Text.StringBuilder 512
[void][NammaFg]::GetWindowText($h, $sb, 512)
$procId = [uint32]0
[void][NammaFg]::GetWindowThreadProcessId($h, [ref]$procId)
$app = ''
try { $app = (Get-Process -Id $procId).ProcessName } catch { }
$copied = $false
if ($env:NAMMA_QA_COPY -eq '1') {
  $deadline = (Get-Date).AddMilliseconds(700)
  while ((Get-Date) -lt $deadline -and ((([NammaFg]::GetAsyncKeyState(0x12) -band 0x8000) -ne 0) -or (([NammaFg]::GetAsyncKeyState(0x11) -band 0x8000) -ne 0) -or (([NammaFg]::GetAsyncKeyState(0x10) -band 0x8000) -ne 0) -or (([NammaFg]::GetAsyncKeyState(0x5B) -band 0x8000) -ne 0))) { Start-Sleep -Milliseconds 20 }
  Add-Type -AssemblyName System.Windows.Forms
  [System.Windows.Forms.SendKeys]::SendWait('^c')
  $copied = $true
}
@{ title = $sb.ToString(); app = $app; copied = $copied } | ConvertTo-Json -Compress
`;

const WIN_ENCODED = Buffer.from(WIN_SCRIPT, "utf16le").toString("base64");

function defaultRun(cmd, args, opts = {}) {
  return new Promise((resolve) => {
    const child = execFile(cmd, args, { timeout: opts.timeout || 4000, windowsHide: true, env: { ...process.env, ...(opts.env || {}) },
      maxBuffer: 1024 * 1024 }, (err, stdout, stderr) => {
      resolve({ ok: !err, code: err ? (err.code ?? 1) : 0, stdout: String(stdout || ""), stderr: String(stderr || "") });
    });
    if (opts.input != null) { child.stdin.end(opts.input); }
  });
}

/** Which backend this machine uses. */
function backendFor(platform = process.platform, env = process.env) {
  if (platform === "win32") return "win32";
  if (platform === "darwin") return "darwin";
  if (platform === "linux") {
    const wayland = (env.XDG_SESSION_TYPE || "").toLowerCase() === "wayland" || !!env.WAYLAND_DISPLAY;
    return wayland ? "wayland" : "x11";
  }
  return "none";
}

function clean(s, max = 300) {
  return String(s || "").replace(/[\u0000-\u0008\u000b-\u001f\u007f]/g, "").trim().slice(0, max);
}

// ── the active window ───────────────────────────────────────────────────────────

async function activeWindowWin32(run, { copy = false } = {}) {
  const r = await run("powershell.exe", ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
    "-EncodedCommand", WIN_ENCODED], { timeout: 5000, env: { NAMMA_QA_COPY: copy ? "1" : "0" } });
  if (!r.ok) return { error: "couldn't read the active window" };
  try {
    const j = JSON.parse(r.stdout.trim().split(/\r?\n/).pop());
    return { title: clean(j.title), app: clean(j.app, 80), copied: !!j.copied };
  } catch { return { error: "couldn't read the active window" }; }
}

async function activeWindowDarwin(run) {
  const script = 'tell application "System Events" to set p to first application process whose frontmost is true\n'
    + 'set n to name of p\nset t to ""\ntry\nset t to name of front window of p\nend try\nreturn n & "\n" & t';
  const r = await run("osascript", ["-e", script], { timeout: 3000 });
  if (!r.ok) return { error: "allow Accessibility for the app in System Settings → Privacy" };
  const [app, ...rest] = r.stdout.replace(/\n$/, "").split("\n");
  return { app: clean(app, 80), title: clean(rest.join(" ")) };
}

async function activeWindowX11(run) {
  const id = await run("xdotool", ["getactivewindow"], { timeout: 2000 });
  if (!id.ok) return { error: "install xdotool to read the active window" };
  const wid = id.stdout.trim();
  if (!/^\d+$/.test(wid)) return { error: "no active window" };
  const [name, cls] = await Promise.all([
    run("xdotool", ["getwindowname", wid], { timeout: 2000 }),
    run("xprop", ["-id", wid, "WM_CLASS"], { timeout: 2000 }),
  ]);
  const m = /"([^"]*)"\s*$/.exec(cls.ok ? cls.stdout : "");
  return { title: clean(name.stdout), app: clean(m ? m[1] : "", 80) };
}

// ── the selected text ───────────────────────────────────────────────────────────

/** Copy the selection with the app's own copy keystroke, read it, and put the user's
 * clipboard back exactly as it was. `clipboard` is Electron's clipboard (or a mock):
 * either the async Clipboard-API shape (read/write ClipboardItems, async readText,
 * as in Electron 45 here) or the older sync one (availableFormats/readBuffer). */
async function withClipboardRestored(clipboard, sendCopy, waitMs = 180, ClipboardItem = null) {
  const asyncApi = typeof clipboard.availableFormats !== "function" && typeof clipboard.read === "function";
  const restore = asyncApi ? await snapshotAsync(clipboard, ClipboardItem) : snapshotSync(clipboard);
  const marker = `namma-qa-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  await clipboard.writeText(marker);
  let text = "";
  try {
    await sendCopy();
    const until = Date.now() + waitMs;
    do {
      const now = await clipboard.readText();
      if (now && now !== marker) { text = now; break; }
      await new Promise((r) => setTimeout(r, 30));
    } while (Date.now() < until);
  } finally {
    await restore();
  }
  return text.length > MAX_SELECTION ? text.slice(0, MAX_SELECTION) : text;
}

function snapshotSync(clipboard) {
  const saved = {};
  for (const f of clipboard.availableFormats()) {
    try { saved[f] = clipboard.readBuffer(f); } catch { /* unreadable format */ }
  }
  const savedText = clipboard.readText();
  return async () => {
    clipboard.clear();
    const formats = Object.keys(saved);
    if (formats.length) {
      for (const f of formats) { try { clipboard.writeBuffer(f, saved[f]); } catch { /* skip */ } }
      if (savedText && clipboard.readText() !== savedText) clipboard.writeText(savedText);
    } else if (savedText) clipboard.writeText(savedText);
  };
}

/** Every item and every type, read into memory now: items from read() can't be written
 * back, and their data is read lazily, so it must be copied before the clipboard changes. */
async function snapshotAsync(clipboard, ClipboardItem) {
  const savedText = await clipboard.readText().catch(() => "");
  const items = [];
  try {
    for (const it of await clipboard.read()) {
      const data = {};
      for (const t of it.types || []) { try { data[t] = await it.getType(t); } catch { /* unreadable type */ } }
      if (Object.keys(data).length) items.push(data);
    }
  } catch { /* nothing readable */ }
  return async () => {
    let ok = false;
    if (items.length && ClipboardItem) {
      try { await clipboard.write(items.map((d) => new ClipboardItem(d))); ok = true; } catch {
        // Some app-private formats may refuse; keep the standard ones.
        const std = items.map((d) => Object.fromEntries(Object.entries(d).filter(([k]) => !k.startsWith("electron "))))
          .filter((d) => Object.keys(d).length);
        try { if (std.length) { await clipboard.write(std.map((d) => new ClipboardItem(d))); ok = true; } } catch { /* fall through */ }
      }
    }
    if (savedText && (await clipboard.readText().catch(() => "")) !== savedText) { await clipboard.writeText(savedText); ok = true; }
    if (!ok && !items.length && !savedText) await clipboard.clear();
  };
}

/** Everything for one overlay opening: {window: {title, app} | {error}, selection: "" , backend}. */
async function captureContext({ clipboard, ClipboardItem = null, run = defaultRun, platform = process.platform,
  env = process.env, selection = true } = {}) {
  const backend = backendFor(platform, env);
  const out = { backend, window: null, selection: "" };
  if (backend === "win32") {
    let win = null;
    out.selection = selection ? await withClipboardRestored(clipboard, async () => {
      win = await activeWindowWin32(run, { copy: true });
    }, 250, ClipboardItem) : "";
    out.window = win || await activeWindowWin32(run, { copy: false });
  } else if (backend === "darwin") {
    out.window = await activeWindowDarwin(run);
    if (selection) {
      out.selection = await withClipboardRestored(clipboard, () => run("osascript",
        ["-e", 'tell application "System Events" to keystroke "c" using command down'], { timeout: 2000 }), 180, ClipboardItem);
    }
  } else if (backend === "x11") {
    out.window = await activeWindowX11(run);
    if (selection) {
      // X11 keeps the selection in PRIMARY: no keystroke, the clipboard is untouched.
      const r = await run("xclip", ["-o", "-selection", "primary"], { timeout: 1500 });
      out.selection = r.ok ? r.stdout.slice(0, MAX_SELECTION) : "";
    }
  } else if (backend === "wayland") {
    // Wayland doesn't let one app read another's window. The primary selection is
    // still readable with wl-clipboard where the compositor supports it.
    out.window = { error: "Wayland doesn't share the active window with other apps" };
    if (selection) {
      const r = await run("wl-paste", ["--primary", "--no-newline"], { timeout: 1500 });
      out.selection = r.ok ? r.stdout.slice(0, MAX_SELECTION) : "";
    }
  } else {
    out.window = { error: "not supported on this system" };
  }
  return out;
}

/** The text the chips add to the ask, only for the ticked ones. */
function contextBlock(ctx, ticked = {}) {
  const parts = [];
  if (ticked.window && ctx?.window && !ctx.window.error && (ctx.window.title || ctx.window.app)) {
    parts.push(`Active window: ${ctx.window.title || "(untitled)"}${ctx.window.app ? ` — ${ctx.window.app}` : ""}`);
  }
  if (ticked.selection && ctx?.selection) {
    const fence = ctx.selection.includes("```") ? "````" : "```";
    parts.push(`Selected text:\n${fence}\n${ctx.selection}\n${fence}`);
  }
  return parts.length ? `[Context from my screen, shared for this question]\n${parts.join("\n\n")}` : "";
}

module.exports = {
  WIN_SCRIPT, MAX_SELECTION, backendFor, captureContext, withClipboardRestored, contextBlock,
  activeWindowWin32, activeWindowDarwin, activeWindowX11, defaultRun,
};
