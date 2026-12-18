// Phase 26.0 spike: Electron desktopCapturer speed, and whether setContentProtection keeps
// our own windows out of captures (Electron's stream and Pillow's ImageGrab).
// Run: desktop\node_modules\electron\dist\electron.exe scripts\doom_spike\electron_capture\main.js
"use strict";
const { app, BrowserWindow, desktopCapturer, ipcMain, screen, session } = require("electron");
const path = require("path");
const { execFileSync } = require("child_process");

const N = Number(process.env.DOOM_BENCH_N || 200);
const PY = path.resolve(__dirname, "../../../.venv/Scripts/python.exe");

function colourWin(x, color, protect) {
  const w = new BrowserWindow({ x, y: 300, width: 400, height: 300, frame: false, alwaysOnTop: true,
    focusable: false, skipTaskbar: true, show: false, backgroundColor: color });
  w.loadURL(`data:text/html,<body style="margin:0;background:${color}"></body>`);
  if (protect) w.setContentProtection(true);
  w.showInactive();
  return w;
}

app.whenReady().then(async () => {
  const d = screen.getPrimaryDisplay();
  const sf = d.scaleFactor;
  const protectedWin = colourWin(300, "#ff00ff", true);    // magenta, protected
  const controlWin = colourWin(800, "#00ff00", false);      // green, not protected
  await new Promise((r) => setTimeout(r, 800));
  const centre = (x) => [Math.round((x + 200) * sf), Math.round((300 + 150) * sf)];
  const points = { protected: centre(300), control: centre(800) };

  session.defaultSession.setDisplayMediaRequestHandler(async (_req, cb) => {
    const sources = await desktopCapturer.getSources({ types: ["screen"] });
    cb({ video: sources[0] });
  });
  const cap = new BrowserWindow({ show: false, webPreferences: {
    preload: path.join(__dirname, "preload.js"), backgroundThrottling: false } });
  cap.setContentProtection(true);
  await cap.loadFile(path.join(__dirname, "page.html"));

  const cpuOf = () => app.getAppMetrics().reduce((a, m) => a + (m.cpu ? m.cpu.cumulativeCPUUsage || 0 : 0), 0);
  let border = null;
  ipcMain.once("streaming", () => {
    try {
      const code = `import ctypes,json;ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
from PIL import ImageGrab;im=ImageGrab.grab().convert('RGB');w,h=im.size
edge=[im.getpixel((x,y)) for x in range(0,w,40) for y in (0,1,h-1,h-2)]+[im.getpixel((x,y)) for y in range(0,h,40) for x in (0,1,w-1,w-2)]
yellow=sum(1 for r,g,b in edge if r>200 and g>170 and b<90);print(json.dumps({'edge_samples':len(edge),'yellowish':yellow}))`;
      border = JSON.parse(execFileSync(PY, ["-c", code], { encoding: "utf8" }).trim());
    } catch (e) { border = { error: String(e).slice(0, 200) }; }
  });
  const c0 = cpuOf(), w0 = Date.now();
  const result = await new Promise((resolve) => {
    ipcMain.once("done", (_e, r) => resolve(r));
    cap.webContents.send("start", { n: N, points });
  });
  const cpuSec = cpuOf() - c0, wallSec = (Date.now() - w0) / 1000;
  result.cpu_pct_of_machine = +((cpuSec / wallSec) * 100 / require("os").cpus().length).toFixed(2);
  result.capture_border = border;

  // Pillow's ImageGrab at the same points, while both windows are still up.
  let pillow = null;
  try {
    const code = `import ctypes,json;ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
from PIL import ImageGrab;im=ImageGrab.grab();print(json.dumps({k:im.getpixel(tuple(v))[:3] for k,v in ${JSON.stringify(points)}.items()}))`;
    pillow = JSON.parse(execFileSync(PY, ["-c", code], { encoding: "utf8" }).trim());
  } catch (e) { pillow = { error: String(e).slice(0, 200) }; }

  console.log(JSON.stringify({ method: "electron_desktopCapturer", electron: process.versions.electron,
    scaleFactor: sf, points, ...result, pillow_pixels: pillow }));
  protectedWin.destroy(); controlWin.destroy(); app.quit();
});
