// Unit tests for the shell's pure logic (node --test; no Electron needed).
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const net = require("net");

const { parseDeepLink, findDeepLink, safeRoute } = require("../src/deeplink");
const { restoreBounds } = require("../src/windowState");
const { locate, pickPort, PREFERRED_PORT } = require("../src/backend");

test("deep links map to safe in-app actions", () => {
  assert.deepEqual(parseDeepLink("namma://"), { type: "show" });
  assert.deepEqual(parseDeepLink("namma://new"), { type: "new-chat" });
  assert.deepEqual(parseDeepLink("namma://chat/new"), { type: "new-chat" });
  assert.deepEqual(parseDeepLink("namma://settings/notifications"), { type: "navigate", route: "/settings/notifications" });
  assert.deepEqual(parseDeepLink("NAMMA://projects/abc-1"), { type: "navigate", route: "/projects/abc-1" });
  assert.deepEqual(parseDeepLink("namma://memory/"), { type: "navigate", route: "/memory" });
});

test("deep links reject anything outside the allowlist", () => {
  for (const bad of ["namma://evil.com/x", "namma://settings/../../etc", "namma://projects/a/b",
    "http://settings", "namma://settings/<script>", "", null, "namma://javascript:alert(1)"]) {
    const r = parseDeepLink(bad);
    assert.ok(r === null, `${bad} → ${JSON.stringify(r)}`);
  }
});

test("finds the deep link in a second instance's argv", () => {
  assert.equal(findDeepLink(["C:\\app.exe", "--hidden", "namma://new"]), "namma://new");
  assert.equal(findDeepLink(["C:\\app.exe"]), null);
});

test("notification actions are limited to in-app routes", () => {
  assert.equal(safeRoute("/settings/notifications?x=1"), "/settings/notifications");
  assert.equal(safeRoute("/"), "/");
  assert.equal(safeRoute("https://evil.example"), null);
  assert.equal(safeRoute("/../x"), null);
  assert.equal(safeRoute(null), null);
});

test("window bounds are restored only when visible", () => {
  const primary = { x: 0, y: 0, width: 1920, height: 1040 };
  const ok = restoreBounds({ x: 100, y: 80, width: 1300, height: 900, maximized: true }, [primary], primary);
  assert.deepEqual(ok, { x: 100, y: 80, width: 1300, height: 900, maximized: true });
  // On a monitor that's gone: centred on the primary display instead.
  const gone = restoreBounds({ x: 4000, y: 100, width: 1200, height: 800 }, [primary], primary);
  assert.equal(gone.x, Math.round((1920 - 1200) / 2));
  assert.ok(gone.y >= 0);
  // First run: a sensible default, clamped to the screen.
  const small = { x: 0, y: 0, width: 1024, height: 700 };
  const first = restoreBounds(undefined, [small], small);
  assert.ok(first.width <= 1024 && first.height <= 700);
  // Never smaller than the minimum.
  const tiny = restoreBounds({ x: 10, y: 10, width: 100, height: 100 }, [primary], primary);
  assert.ok(tiny.width >= 720 && tiny.height >= 560);
});

test("locate: packaged builds use the bundled runtime", () => {
  const r = locate({ packaged: true, resourcesPath: path.join("R"), repoRoot: "X", env: {} });
  assert.equal(r.bundled, true);
  assert.equal(r.appRoot, path.join("R", "backend"));
  assert.ok(r.python.startsWith(path.join("R", "python")));
});

test("locate: dev runs find the nearest .venv walking up", () => {
  const repo = path.join(path.sep, "a", "b", "worktree");
  const venv = path.join(path.sep, "a", process.platform === "win32" ? ".venv\\Scripts\\python.exe" : ".venv/bin/python3");
  const r = locate({ packaged: false, resourcesPath: "", repoRoot: repo, env: {}, exists: (p) => p === venv });
  assert.equal(r.python, venv);
  assert.equal(r.appRoot, repo);
  const forced = locate({ packaged: true, resourcesPath: "", repoRoot: repo, env: { NAMMA_DESKTOP_PYTHON: "py" } });
  assert.equal(forced.python, "py");
});

test("pickPort prefers the last port, then the stable one, skipping busy ports", async () => {
  // If something (a running dev app) already holds the stable port, it is the blocker.
  const blocker = net.createServer();
  const owned = await new Promise((r) => {
    blocker.once("error", () => r(false));
    blocker.listen(PREFERRED_PORT, "127.0.0.1", () => r(true));
  });
  try {
    const p = await pickPort(null);
    assert.notEqual(p, PREFERRED_PORT);
    assert.ok(p > 1024);
    const again = await pickPort(p);
    assert.equal(again, p);
  } finally {
    if (owned) await new Promise((r) => blocker.close(r));
  }
});

test("every icon main.js loads ships in resources/ and in the packaged files", () => {
  const fs = require("fs");
  const dir = path.join(__dirname, "..");
  const main = fs.readFileSync(path.join(dir, "src", "main.js"), "utf8");
  const builder = fs.readFileSync(path.join(dir, "electron-builder.yml"), "utf8");
  const names = new Set([...main.matchAll(/"((?:icon|tray)[^"]*\.(?:ico|png))"/g)].map((m) => m[1]));
  assert.ok(names.has("tray.ico"), "Windows tray uses its own high-contrast icon");
  for (const n of names) {
    assert.ok(fs.existsSync(path.join(dir, "resources", n)), `resources/${n} exists`);
    const listed = builder.includes(`resources/${n}`) || (n.startsWith("tray") && n.endsWith(".png") && builder.includes("resources/tray*.png"));
    assert.ok(listed, `resources/${n} is packaged`);
  }
});

test("toast identity: release and dev never share an AUMID or CLSID", () => {
  const { toastIdentity } = require("../src/toast");
  const rel = toastIdentity(true);
  const dev = toastIdentity(false);
  assert.equal(rel.aumid, "com.namma.agent");
  assert.equal(rel.displayName, "Namma Agent");
  assert.equal(dev.displayName, "Namma Agent (Dev)");
  assert.equal(rel.shortcut, `${rel.displayName}.lnk`);
  assert.equal(dev.shortcut, `${dev.displayName}.lnk`);
  assert.notEqual(rel.aumid, dev.aumid);
  assert.notEqual(rel.clsid, dev.clsid);
  const guid = /^\{[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\}$/;
  assert.match(rel.clsid, guid);
  assert.match(dev.clsid, guid);
});

test("main.js pins the toast CLSID and writes it onto its shortcut", () => {
  const src = require("fs").readFileSync(path.join(__dirname, "..", "src", "main.js"), "utf8");
  assert.match(src, /setToastActivatorCLSID\(TOAST\.clsid\)/);
  assert.match(src, /toastActivatorClsid: TOAST\.clsid/);
  assert.match(src, /removeStrayShortcuts/);
});

test("right-click menu: spelling suggestions, add to dictionary, edit actions", () => {
  const { buildContextMenuTemplate, MAX_SUGGESTIONS } = require("../src/contextMenu");
  const replaced = [];
  const added = [];
  const t = buildContextMenuTemplate({
    isEditable: true, misspelledWord: "adf", dictionarySuggestions: ["ad", "add", "adz", "ado", "ads", "adj"],
    editFlags: { canUndo: true, canRedo: false, canCut: true, canCopy: true, canPaste: true, canSelectAll: true },
  }, { replaceMisspelling: (w) => replaced.push(w), addToDictionary: (w) => added.push(w) });
  const labels = t.map((i) => i.label || i.type);
  assert.deepEqual(labels.slice(0, MAX_SUGGESTIONS), ["ad", "add", "adz", "ado", "ads"]);
  assert.ok(labels.includes("Add to dictionary"));
  for (const want of ["Undo", "Redo", "Cut", "Copy", "Paste", "Select all"]) assert.ok(labels.includes(want), want);
  t[1].click();
  t.find((i) => i.label === "Add to dictionary").click();
  assert.deepEqual(replaced, ["add"]);
  assert.deepEqual(added, ["adf"]);
  assert.equal(t.find((i) => i.label === "Redo").enabled, false);
  assert.notEqual(t[t.length - 1].type, "separator");
});

test("right-click menu: links and plain selections; nothing for an empty click", () => {
  const { buildContextMenuTemplate } = require("../src/contextMenu");
  const opened = [];
  const link = buildContextMenuTemplate({ linkURL: "https://example.com", selectionText: "" }, { openExternal: (u) => opened.push(u) });
  link[0].click();
  assert.deepEqual(opened, ["https://example.com"]);
  assert.ok(buildContextMenuTemplate({ linkURL: "javascript:alert(1)" }).every((i) => !/link/i.test(i.label || "")));
  assert.deepEqual(buildContextMenuTemplate({ selectionText: "hi" }).map((i) => i.label), ["Copy", "Select all"]);
  assert.deepEqual(buildContextMenuTemplate({}), []);
  const src = require("fs").readFileSync(path.join(__dirname, "..", "src", "main.js"), "utf8");
  assert.match(src, /attachContextMenu\(win/);
});

test("paste reaches the page: the shell only takes DevTools and reload keys", () => {
  const { shellKeyAction } = require("../src/keys");
  const key = (k, mods = {}) => ({ type: "keyDown", key: k, control: false, meta: false, shift: false, alt: false, ...mods });
  // Ctrl+V (a screenshot, files copied in Explorer), Ctrl+Shift+V, and the other editing keys are never swallowed.
  for (const input of [key("v", { control: true }), key("V", { control: true, shift: true }), key("v", { meta: true }),
    key("c", { control: true }), key("x", { control: true }), key("a", { control: true }), key("z", { control: true }),
    key("Insert", { shift: true }), key("Enter")]) {
    assert.equal(shellKeyAction(input, { packaged: false }), null, JSON.stringify(input));
    assert.equal(shellKeyAction(input, { packaged: true }), null, JSON.stringify(input));
  }
  assert.equal(shellKeyAction(key("v", { control: true, type: "keyUp" })), null);
  // DevTools: development builds (or the env switch) only.
  assert.equal(shellKeyAction(key("I", { control: true, shift: true }), { packaged: false }), "devtools");
  assert.equal(shellKeyAction(key("F12"), { packaged: true }), null);
  assert.equal(shellKeyAction(key("F12"), { packaged: true, devtoolsEnv: true }), "devtools");
  // Reload: not on the boot pages.
  assert.equal(shellKeyAction(key("r", { control: true })), "reload");
  assert.equal(shellKeyAction(key("F5"), { bootPage: true }), null);
  // The window wires it, and the right-click menu offers Paste in text fields.
  const src = require("fs").readFileSync(path.join(__dirname, "..", "src", "main.js"), "utf8");
  assert.match(src, /shellKeyAction\(input/);
  const { buildContextMenuTemplate } = require("../src/contextMenu");
  const paste = buildContextMenuTemplate({ isEditable: true, editFlags: { canPaste: true } }).find((i) => i.role === "paste");
  assert.equal(paste.enabled, true);
});

// ── Phase 8: remote mode (desktop as a client of a hosted agent) ──────────────

test("pairing deep links only pass http(s) agents and code-shaped values", () => {
  assert.deepEqual(parseDeepLink("namma://pair?url=https%3A%2F%2Fagent.example.com&code=ABCD2345"),
    { type: "pair", url: "https://agent.example.com", code: "ABCD2345" });
  assert.equal(parseDeepLink("namma://pair?url=file%3A%2F%2F%2Fc%3A%2Fx&code=ABCD2345"), null);
  assert.equal(parseDeepLink("namma://pair?url=https%3A%2F%2Fa.example"), null);
});

test("remote: addresses are normalised the way people type them", () => {
  const { normalizeUrl } = require("../src/remote");
  assert.equal(normalizeUrl("192.168.1.20:8000"), "http://192.168.1.20:8000");
  assert.equal(normalizeUrl("agent.example.com/"), "https://agent.example.com");
  assert.equal(normalizeUrl("https://agent.example.com/namma/"), "https://agent.example.com/namma");
  assert.equal(normalizeUrl("ftp://x"), "");
  assert.equal(normalizeUrl(""), "");
});

function fakeFetch(routes) {
  const seen = [];
  const impl = async (url, opts = {}) => {
    seen.push({ url, opts });
    const path = new URL(url).pathname;
    const [status, body] = routes[path] || [404, { error: "nope" }];
    return { status, text: async () => JSON.stringify(body) };
  };
  return { impl, seen };
}

test("remote: pairing exchanges the code for this computer's key", async () => {
  const { pairRemote } = require("../src/remote");
  const f = fakeFetch({
    "/api/gateway/info": [200, { product: "namma-agent", name: "Jarvis" }],
    "/api/devices/pair": [200, { ok: true, token: "nmd_x", device: { id: "d1" }, name: "Jarvis" }],
  });
  const r = await pairRemote("agent.example.com", "ABCD-2345", "PC", { fetchImpl: f.impl });
  assert.deepEqual(r, { ok: true, url: "https://agent.example.com", token: "nmd_x", deviceId: "d1", name: "Jarvis" });
  const body = JSON.parse(f.seen[1].opts.body);
  assert.equal(body.platform, "desktop");
  assert.equal(body.code, "ABCD-2345");
});

test("remote: a non-Namma server or a bad code is reported, not trusted", async () => {
  const { pairRemote } = require("../src/remote");
  const other = fakeFetch({ "/api/gateway/info": [200, { hello: "world" }] });
  assert.match((await pairRemote("x.example", "C", "PC", { fetchImpl: other.impl })).error, /isn't a Namma Agent/);
  const bad = fakeFetch({
    "/api/gateway/info": [200, { product: "namma-agent" }],
    "/api/devices/pair": [400, { ok: false, error: "That pairing code is wrong or has expired." }],
  });
  assert.match((await pairRemote("x.example", "C", "PC", { fetchImpl: bad.impl })).error, /expired/);
});

test("remote: the backend stand-in sends the key and spots a revoked device", async () => {
  const { RemoteBackend } = require("../src/remote");
  const ok = fakeFetch({ "/api/config": [200, { assistant_name: "Jarvis" }] });
  const b = new RemoteBackend({ url: "https://agent.example.com", token: "nmd_k", fetchImpl: ok.impl });
  assert.equal(b.port, 443);
  assert.equal(await b.waitHealthy(2000), true);
  assert.equal(ok.seen[0].opts.headers["X-Namma-Token"], "nmd_k");
  assert.deepEqual(b.requestFilter().urls, ["https://agent.example.com/*", "wss://agent.example.com/*"]);
  const revoked = fakeFetch({ "/api/config": [401, { error: "unauthorized" }] });
  const r = new RemoteBackend({ url: "http://10.0.0.2:8000", token: "nmd_k", fetchImpl: revoked.impl });
  assert.equal(await r.waitHealthy(2000), false);
  assert.match(r.tail(), /revoked/);
});

test("remote: the shell wires the connect page, tray switch and sealed key", () => {
  const src = require("fs").readFileSync(path.join(__dirname, "..", "src", "main.js"), "utf8");
  assert.match(src, /boot:connect/);
  assert.match(src, /safeStorage\.encryptString/);
  assert.match(src, /Hosted agent/);
  assert.match(src, /This computer/);
  const preload = require("fs").readFileSync(path.join(__dirname, "..", "src", "preload.js"), "utf8");
  assert.match(preload, /connect: \(opts\)/);
});

// ── hosted mode: SSH tunnel + phone relay ───────────────────────────────────

const { parseTarget, targetString, tunnelArgs, explain } = require("../src/ssh");
const { PhoneRelay, upstreamHeaders, lanAddresses } = require("../src/relay");

test("SSH targets are parsed strictly", () => {
  assert.deepEqual(parseTarget("ubuntu@203.0.113.7"), { user: "ubuntu", host: "203.0.113.7", port: 22 });
  assert.deepEqual(parseTarget("opc@vm.example.com:2222"), { user: "opc", host: "vm.example.com", port: 2222 });
  assert.deepEqual(parseTarget("myvps"), { user: "", host: "myvps", port: 22 });
  assert.equal(parseTarget("-oProxyCommand=evil"), null);   // never an ssh option
  assert.equal(parseTarget("a b"), null);
  assert.equal(parseTarget(""), null);
  assert.equal(targetString({ user: "u", host: "h", port: 2222 }), "u@h:2222");
});

test("the tunnel forwards a loopback-only port and never prompts", () => {
  const a = tunnelArgs(parseTarget("ubuntu@1.2.3.4:2222"), { keyFile: "C:/k.key", localPort: 50000, remotePort: 8000 });
  assert.ok(a.includes("BatchMode=yes"));
  assert.ok(a.includes("ExitOnForwardFailure=yes"));
  assert.ok(a.includes("127.0.0.1:50000:127.0.0.1:8000"));
  assert.deepEqual(a.slice(a.indexOf("-p"), a.indexOf("-p") + 2), ["-p", "2222"]);
  assert.deepEqual(a.slice(a.indexOf("-i"), a.indexOf("-i") + 2), ["-i", "C:/k.key"]);
  assert.equal(a[a.length - 1], "ubuntu@1.2.3.4");
  assert.match(explain("ubuntu@1.2.3.4: Permission denied (publickey)."), /refused the SSH key/);
});

test("relayed requests are marked as forwarded (so the agent requires the phone's own key)", () => {
  const h = upstreamHeaders({ host: "10.0.0.2:8765", connection: "keep-alive", "x-namma-token": "nmd_x" }, new URL("http://127.0.0.1:5000"), "10.0.0.9");
  assert.equal(h.host, "127.0.0.1:5000");
  assert.equal(h["x-forwarded-for"], "10.0.0.9");
  assert.equal(h["x-namma-token"], "nmd_x");
  assert.equal(h.connection, undefined);
  const addrs = lanAddresses({ "Wi-Fi": [{ family: "IPv4", address: "192.168.1.20", internal: false }],
    "vEthernet (WSL)": [{ family: "IPv4", address: "172.20.0.1", internal: false }], lo: [{ family: "IPv4", address: "127.0.0.1", internal: true }] });
  assert.deepEqual(addrs, ["192.168.1.20", "172.20.0.1"]);
});

test("the relay forwards HTTP and WebSocket upgrades to the hosted agent", async () => {
  const http = require("http");
  const seen = [];
  const upstream = http.createServer((req, res) => {
    seen.push({ url: req.url, xff: req.headers["x-forwarded-for"], tok: req.headers["x-namma-token"] });
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ ok: true, path: req.url }));
  });
  upstream.on("upgrade", (req, socket) => {
    socket.write("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n");
    socket.on("data", (d) => socket.write(d));   // echo
    socket.on("end", () => socket.end());
    socket.on("error", () => {});
  });
  await new Promise((r) => upstream.listen(0, "127.0.0.1", r));
  const up = `http://127.0.0.1:${upstream.address().port}`;
  const port = await new Promise((r) => { const s = net.createServer(); s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => r(p)); }); });
  const relay = new PhoneRelay({ getTarget: () => up });
  relay._startDiscovery = () => {};            // no UDP in tests
  const st = await relay.start(port);
  assert.equal(st.enabled, true);
  try {
    const body = await new Promise((resolve, reject) => {
      http.get({ host: "127.0.0.1", port, path: "/api/config?x=1", headers: { "x-namma-token": "nmd_phone" } }, (res) => {
        let b = ""; res.on("data", (c) => { b += c; }); res.on("end", () => resolve(JSON.parse(b)));
      }).on("error", reject);
    });
    assert.equal(body.path, "/api/config?x=1");
    assert.equal(seen[0].tok, "nmd_phone");
    assert.equal(seen[0].xff, "127.0.0.1");
    const echoed = await new Promise((resolve, reject) => {
      const s = net.connect(port, "127.0.0.1", () => {
        s.write("GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n");
      });
      let buf = "";
      s.on("data", (d) => {
        buf += d.toString();
        if (buf.includes("101") && !buf.includes("ping")) s.write("ping");
        if (buf.includes("ping")) { s.destroy(); resolve(buf); }
      });
      s.on("error", reject);
    });
    assert.match(echoed, /101 Switching Protocols/);
  } finally {
    await relay.stop();
    upstream.closeAllConnections();
    await new Promise((r) => upstream.close(r));
  }
});

// ── hosted profile: keep it, reconnect on our own, several routes ───────────

const hosted = require("../src/hosted");

test("hosted: only a real login failure asks to reconfigure", () => {
  for (const auth of ["The server refused the SSH key. Pick the key…", "This computer's key was revoked on the agent. Pair it again.",
    "The server's SSH host key changed. If you rebuilt it…", "Key file not found: C:\k.pem", "No SSH client found. On Windows…"]) {
    assert.equal(hosted.classifyFailure(auth), "auth", auth);
  }
  for (const transient of ["The server didn't answer on the SSH port. Is it running, and is port 22 open?",
    "That server name doesn't resolve. Check the address.", "Can't reach https://agent.example.com: timed out",
    "The agent answered HTTP 502.", "SSH couldn't set up the port forward.", ""]) {
    assert.equal(hosted.classifyFailure(transient), "unreachable", transient);
  }
});

test("hosted: routes try the last good one first and never a stale loopback tunnel", () => {
  const remote = { via: "ssh", url: "http://127.0.0.1:64969", ssh: { target: "ubuntu@129.0.0.1" },
    alt: ["https://agent.example.com", "http://192.168.1.20:8765", "http://127.0.0.1:8000"] };
  assert.deepEqual(hosted.routeOrder(remote).map(hosted.routeKey),
    ["ssh:ubuntu@129.0.0.1", "direct:https://agent.example.com", "direct:http://192.168.1.20:8765"]);
  // Off home Wi-Fi the public address worked last: it goes first next time.
  const moved = { ...remote, lastRoute: "direct:https://agent.example.com" };
  assert.equal(hosted.routeKey(hosted.routeOrder(moved)[0]), "direct:https://agent.example.com");
  // A direct profile set up on the LAN still learns the public address.
  const lan = { via: "direct", url: "http://192.168.1.20:8765", alt: ["https://agent.example.com", "http://192.168.1.20:8765"] };
  assert.deepEqual(hosted.routeOrder(lan).map(hosted.routeKey), ["direct:http://192.168.1.20:8765", "direct:https://agent.example.com"]);
  assert.deepEqual(hosted.routeOrder(null), []);
});

test("hosted: other addresses come from the agent's gateway URLs, public first", () => {
  assert.deepEqual(hosted.altUrlsFrom({ public: "https://agent.example.com/", lan: ["http://192.168.1.20:8765", "http://127.0.0.1:8000"] }),
    ["https://agent.example.com", "http://192.168.1.20:8765"]);
  assert.deepEqual(hosted.altUrlsFrom({ public: "", lan: [] }), []);
  assert.deepEqual(hosted.altUrlsFrom(null), []);
  assert.deepEqual(hosted.altUrlsFrom({ public: "ftp://x", lan: "nope" }), []);
});

test("hosted: switching to this computer keeps the hosted profile; old settings boot hosted", () => {
  assert.equal(hosted.bootMode({ hostMode: "local", remote: { url: "x" } }), "local");
  assert.equal(hosted.bootMode({ hostMode: "hosted", remote: { url: "x" } }), "hosted");
  assert.equal(hosted.bootMode({ hostMode: "hosted", remote: null }), "local");
  assert.equal(hosted.bootMode({ remote: { url: "x" } }), "hosted");      // before hostMode existed
  assert.equal(hosted.bootMode({}), "local");
});

test("hosted: reconnect backs off to every 30 seconds", () => {
  assert.deepEqual([0, 1, 2, 3, 4, 5, 20].map(hosted.retryDelay), [3, 6, 12, 24, 30, 30, 30]);
});

test("hosted: the shell keeps the profile on 'use this computer' and retries instead of re-setup", () => {
  const src = require("fs").readFileSync(path.join(__dirname, "..", "src", "main.js"), "utf8");
  const useLocal = src.slice(src.indexOf("async function useLocal()"), src.indexOf("async function useHosted()"));
  assert.doesNotMatch(useLocal, /store\.set\("remote", null\)/);
  assert.match(useLocal, /hostMode", "local"/);
  assert.match(src, /reconnect\.html/);
  assert.match(src, /bootFailure === "auth"/);
  assert.match(src, /learnRoutes\(\)/);
  assert.ok(require("fs").existsSync(path.join(__dirname, "..", "src", "pages", "reconnect.html")));
  const preload = require("fs").readFileSync(path.join(__dirname, "..", "src", "preload.js"), "utf8");
  assert.match(preload, /useHosted/);
  assert.match(preload, /forgetHosted/);
});

test("boot pages: served on namma-page://, never file:// (the release fuse blocks file:// in app.asar)", () => {
  const pages = require("../src/pages");
  const dir = path.join(__dirname, "..", "src", "pages");
  const url = pages.pageUrl("connect.html", "bg=&name=Namma+Agent&mode=hosted");
  assert.equal(url, "namma-page://app/connect.html?bg=&name=Namma+Agent&mode=hosted");
  assert.ok(pages.isPageUrl(url));
  const hit = pages.resolvePage(dir, url);
  assert.equal(hit.file, path.join(dir, "connect.html"));
  assert.match(hit.type, /^text\/html/);
  assert.equal(pages.resolvePage(dir, "namma-page://app/icon.png").type, "image/png");   // splash's relative <img>
  for (const f of ["connect.html", "splash.html", "error.html", "reconnect.html", "icon.png"]) {
    assert.ok(require("fs").existsSync(pages.resolvePage(dir, pages.pageUrl(f)).file), f);
  }
  // Nothing outside the pages folder, no other host, no unknown types.
  for (const bad of ["namma-page://app/..%2Fmain.js", "namma-page://app/%2E%2E%5Cmain.js", "namma-page://app/sub/x.html",
    "namma-page://app/.hidden.html", "namma-page://evil/connect.html", "namma-page://app/main.json", "file:///C:/x/connect.html",
    "not a url"]) {
    assert.equal(pages.resolvePage(dir, bad), null, bad);
  }
  assert.equal(pages.isPageUrl("file:///C:/app.asar/src/pages/connect.html"), false);

  const src = require("fs").readFileSync(path.join(__dirname, "..", "src", "main.js"), "utf8");
  assert.doesNotMatch(src, /`file:\/\//);                        // no page URL built on file://
  assert.doesNotMatch(src, /startsWith\("file:\/\/"\)/);
  const reg = src.indexOf("pages.registerPageScheme(protocol)");
  const ready = src.indexOf("app.whenReady()");
  assert.ok(reg > 0 && reg < ready, "scheme registered before ready");
  assert.ok(src.indexOf("pages.servePages(protocol") > ready, "served once ready");
});

test("26.8: the shortcut opens Doom's mic, a hold's release goes to the panel, the orb hands screen tasks to Doom", () => {
  const src = require("fs").readFileSync(path.join(__dirname, "..", "src", "main.js"), "utf8");
  assert.match(src, /case "open-listen":\s*\n\s*if \(showDoomPanel\(\)\) toDoomPanel\(\{ type: "doom-listen", source \}\);/);
  assert.match(src, /voice: true \}\);/);
  assert.match(src, /toDoomPanel\(\{ type: "doom-release", tap: false \}\)/);
  const orb = src.slice(src.indexOf('ipcMain.handle("orb:to-doom"'), src.indexOf('ipcMain.handle("orb:to-doom"') + 400);
  assert.match(orb, /isOrbSender\(e\)/);                 // only the orb window may hand off
  assert.match(orb, /doomSettings\(\)\.enabled/);       // and only when Doom is on
  const pre = require("fs").readFileSync(path.join(__dirname, "..", "src", "preload.js"), "utf8");
  assert.match(pre, /toDoom: \(text\) => ipcRenderer\.invoke\("orb:to-doom"/);
});
