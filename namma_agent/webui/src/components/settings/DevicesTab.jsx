// Settings → Devices (Phase 8): link the Android app or another computer to this
// agent with a one-time pairing code + QR, choose how phones reach it, and
// revoke any device's key.
//
// In the desktop app there are two modes (window.nammaDesktop.host):
//  - This computer: the local engine does the work; "Allow phones on this
//    Wi-Fi" opens its LAN listener, so a phone uses this computer.
//  - Hosted agent: the app is only a window onto an agent on a server; phone
//    access then relays through this computer to that agent (desktop/src/relay.js),
//    and the phone shows the hosted agent.

import { useEffect, useMemo, useState } from "react";
import qrcode from "qrcode-generator";
import {
  createPairing, fetchAccessKey, fetchDevices, fetchGatewaySettings, revokeDevice, renameDevice, saveGatewaySettings,
  setLanAccess, setTunnel,
} from "../../api.js";
import { agoTs, Section, _box, _btn, _btnGhost, _pinput } from "./shared.jsx";

const PLATFORM = { android: "Android phone", ios: "iPhone", desktop: "Desktop app", web: "Browser", cli: "Terminal", other: "Device" };

/** A QR drawn in the page, so it never depends on the agent having a QR library. */
export function PairingQr({ text, size = 192 }) {
  const src = useMemo(() => {
    if (!text) return "";
    try {
      const qr = qrcode(0, "M");
      qr.addData(text);
      qr.make();
      return `data:image/svg+xml;utf8,${encodeURIComponent(qr.createSvgTag({ cellSize: 4, margin: 2, scalable: true }))}`;
    } catch {
      return "";
    }
  }, [text]);
  if (!src) return null;
  return <img src={src} alt="Pairing QR code" width={size} height={size} className="rounded-lg bg-white p-2" style={{ imageRendering: "pixelated" }} />;
}

export function DevicesTab() {
  const desk = typeof window !== "undefined" ? window.nammaDesktop : null;
  const [host, setHost] = useState(null);
  const [data, setData] = useState(null);
  const [gw, setGw] = useState(null);
  const [url, setUrl] = useState("");
  const [saved, setSaved] = useState("");
  const [pair, setPair] = useState(null);
  const [left, setLeft] = useState(0);
  const [confirm, setConfirm] = useState("");
  const [err, setErr] = useState("");
  const [lanBusy, setLanBusy] = useState(false);
  const [tunnelBusy, setTunnelBusy] = useState("");

  const hosted = host?.mode === "hosted";
  const load = () => {
    fetchDevices().then((r) => setData(r || { devices: [] }));
    fetchGatewaySettings().then((r) => { setGw(r); setUrl(r?.urls?.public || ""); });
    desk?.host?.info?.().then((h) => setHost(h || null)).catch(() => {});
  };
  useEffect(() => { load(); }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!pair) return undefined;
    setLeft(pair.ttl || 600);
    const t = setInterval(() => setLeft((s) => Math.max(0, s - 1)), 1000);
    return () => clearInterval(t);
  }, [pair]);

  // Phone access: the engine's LAN listener here, or the desktop's relay to the hosted agent.
  const lan = hosted ? (host?.relay || {}) : (gw?.lan || {});
  const toggleLan = async () => {
    setLanBusy(true); setErr("");
    const r = hosted ? await desk.phones.set(!lan.enabled, lan.port || 8765) : await setLanAccess(!lan.enabled, lan.port || 8765);
    setLanBusy(false);
    if (r?.error) setErr(r.error);
    load();
  };
  const tunnel = async (kind) => {
    setTunnelBusy(kind || "stop"); setErr("");
    const r = await setTunnel(kind);
    setTunnelBusy("");
    if (r?.tunnel?.error) setErr(r.tunnel.error);
    load();
  };
  const startPair = async () => {
    setErr("");
    if (hosted && lan.enabled) {
      const r = await desk.phones.pairing();
      if (r?.ok) setPair(r); else setErr(r?.error || "Couldn't create a pairing code.");
      return;
    }
    if (!(gw?.urls?.best)) {
      setErr(hosted
        ? "Turn on “Allow phones on this Wi-Fi” below, so phones can reach your hosted agent through this computer."
        : "Phones can't reach this computer yet. Turn on “Allow phones on this Wi-Fi” (or share over the internet) first.");
      return;
    }
    const r = await createPairing();
    if (r?.ok) setPair(r); else setErr(r?.error || "Couldn't create a pairing code.");
  };
  const saveUrl = async () => {
    setSaved("");
    const r = await saveGatewaySettings(url.trim());
    if (r?.ok) { setSaved("Saved"); load(); } else setSaved(r?.error || "Couldn't save");
  };
  const revoke = async (id) => { setConfirm(""); await revokeDevice(id); load(); };
  const rename = async (d) => {
    const name = window.prompt("Name this device", d.name);
    if (name && name.trim()) { await renameDevice(d.id, name.trim()); load(); }
  };

  const urls = gw?.urls || data?.urls || {};
  const devices = data?.devices || [];
  const mm = String(Math.floor(left / 60));
  const ss = String(left % 60).padStart(2, "0");
  const qrText = pair ? (pair.qr_link || pair.link || "") : "";

  return (
    <>
      {host && (
        <Section title="Where your agent runs"
                 hint="This computer: the agent works on this machine. Hosted agent: it runs on your server and this app is only the window onto it.">
          <div className={`${_box} flex flex-wrap items-center gap-3`}>
            <div className="flex-1 min-w-[12rem]">
              <div className="text-sm font-medium">{hosted ? "Hosted agent" : "This computer"}</div>
              <div className="text-xs text-fg-muted">
                {hosted
                  ? <>On <span className="font-mono">{host.target}</span>{host.via === "ssh" ? " · connected over SSH" : ""}. Nothing runs on this computer.</>
                  : "Chats, files and tools run here."}
              </div>
            </div>
            {hosted
              ? <>
                  <button className={_btnGhost} onClick={() => desk.host.change("configure")}>Change server</button>
                  <button className={_btnGhost} onClick={() => desk.host.change("local")}>Use this computer</button>
                </>
              : host.saved
                // The hosted agent stays saved while this computer runs it: switch back in one click.
                ? <>
                    <button className={_btnGhost} onClick={() => desk.host.change("hosted")}>Switch to {host.saved.target}</button>
                    <button className={_btnGhost} onClick={() => desk.host.change("configure")}>Change server…</button>
                  </>
                : <button className={_btnGhost} onClick={() => desk.host.change("configure")}>Use a hosted agent…</button>}
          </div>
        </Section>
      )}

      <AccessKey />

      <Section title="Link a device"
               hint={hosted
                 ? "Link the Android app to your hosted agent. The phone gets its own key on the server; at home it connects through this computer."
                 : "Use this agent from the Android app, another computer, or a browser elsewhere. Each device gets its own key that you can revoke at any time."}>
        <div className={_box}>
          {!pair ? (
            <div className="flex flex-wrap items-center gap-3">
              <button className={_btn} onClick={startPair}>Pair a phone or computer</button>
              <span className="text-sm text-fg-muted">Shows a one-time code and QR, valid for 10 minutes.</span>
            </div>
          ) : (
            <div className="flex flex-col sm:flex-row gap-5 items-center" data-testid="pairing">
              {pair.qr ? <img src={pair.qr} alt="Pairing QR code" className="w-48 h-48 rounded-lg bg-white p-2" /> : <PairingQr text={qrText} />}
              <div className="space-y-2 text-center sm:text-left">
                <div className="text-xs uppercase tracking-wider text-fg-subtle">Pairing code</div>
                <div className="font-mono text-3xl tracking-[0.2em]" aria-label={`Pairing code ${pair.display.split("").join(" ")}`}>{pair.display}</div>
                <div className="text-sm text-fg-muted">Server: <span className="font-mono">{pair.url || "set a public address below"}</span></div>
                <div className={`text-sm ${left ? "text-fg-muted" : "text-danger"}`}>
                  {left ? `Expires in ${mm}:${ss} · works once` : "Expired — create a new one."}
                </div>
                <div className="text-sm text-fg-muted">Scan it with the app (<b>Connect → Scan pairing QR</b>) or the phone's camera, or type the server and code.</div>
                <div className="flex gap-2 justify-center sm:justify-start pt-1">
                  <button className={_btnGhost} onClick={startPair}>New code</button>
                  <button className={_btnGhost} onClick={() => { setPair(null); load(); }}>Done</button>
                </div>
              </div>
            </div>
          )}
          {err && <div className="text-sm text-danger mt-2" role="alert">{err}</div>}
        </div>
      </Section>

      <Section title={hosted ? "Reach your hosted agent from your phone" : "Reach this computer from your phone"}
               hint={hosted
                 ? "Phones on the same Wi-Fi connect to this computer, which passes everything to your hosted agent. Each phone still pairs and gets its own key."
                 : "The desktop engine only listens to this computer. Turn this on to let phones on the same Wi-Fi connect (each still needs a pairing code), or share it over the internet with a free tunnel."}>
        <div className={`${_box} space-y-3`}>
          <div className="flex flex-wrap items-center gap-3">
            <button className={lan.enabled ? _btnGhost : _btn} onClick={toggleLan} disabled={lanBusy || (hosted && !desk?.phones)} aria-pressed={!!lan.enabled}>
              {lanBusy ? "…" : lan.enabled ? "Stop phone access" : "Allow phones on this Wi-Fi"}
            </button>
            {lan.enabled && <span className="text-sm text-success">On · port {lan.port}{lan.discovery ? " · discoverable" : ""}</span>}
          </div>
          {lan.enabled && (lan.urls || []).length > 0 && (
            <div className="text-xs text-fg-muted">Phones on this network: <span className="font-mono">{lan.urls.join(", ")}</span> — the app also finds it under “On this Wi-Fi”.</div>
          )}
          {lan.error && <div className="text-xs text-danger">{lan.error}</div>}
          {!hosted && (
            <>
              <div className="flex flex-wrap items-center gap-2">
                {lan.tunnel?.url
                  ? <>
                      <span className="text-sm">Internet address: <span className="font-mono">{lan.tunnel.url}</span></span>
                      <button className={_btnGhost} onClick={() => tunnel("")} disabled={!!tunnelBusy}>Stop sharing</button>
                    </>
                  : ["cloudflared", "ngrok"].map((k) => (
                      <button key={k} className={_btnGhost} onClick={() => tunnel(k)} disabled={!!tunnelBusy}
                              title={(lan.tunnel?.available || []).includes(k) ? "" : `${k} isn't installed`}>
                        {tunnelBusy === k ? "Starting…" : `Share over the internet (${k})`}
                      </button>
                    ))}
              </div>
              {!lan.tunnel?.url && (lan.tunnel?.available || []).length === 0 && (
                <div className="text-xs text-fg-subtle">For internet sharing install cloudflared (<span className="font-mono">winget install --id Cloudflare.cloudflared</span>) — free, no account.</div>
              )}
            </>
          )}
          {lan.enabled && <div className="text-xs text-fg-subtle">Windows may ask whether to allow the app on your network the first time. Allow it for private networks.</div>}
        </div>
      </Section>

      <Section title="Public address (servers only)"
               hint="Leave this empty unless the agent runs on a server with its own HTTPS address (Caddy, a Cloudflare tunnel, Tailscale). It goes into pairing QRs so phones can connect from anywhere.">
        <div className="flex flex-wrap gap-2 items-center">
          <input className={`${_pinput} max-w-md`} value={url} onChange={(e) => setUrl(e.target.value)}
                 placeholder="https://agent.example.com" aria-label="Public URL" />
          <button className={_btn} onClick={saveUrl}>Save</button>
          {saved && <span className="text-sm text-fg-muted">{saved}</span>}
        </div>
        <div className="text-xs text-fg-subtle mt-2 space-y-0.5">
          {urls.best ? <div>Pairing QRs point to <span className="font-mono">{urls.best}</span></div>
            : <div>No address for other devices yet{hosted ? "" : " — turn on phone access above"}.</div>}
          {gw && !gw.master_token && urls.public && (
            <div className="text-warning">No master access token is set. Linked devices still need their own keys; set server.auth_token for full protection on a public server.</div>
          )}
        </div>
      </Section>

      <Section title={`Linked devices (${devices.length})`}>
        {devices.length === 0 && <div className="text-sm text-fg-muted">No devices yet.</div>}
        <ul className="divide-y divide-border">
          {devices.map((d) => (
            <li key={d.id} className="py-2.5 flex items-center gap-3">
              <div className="flex-1 min-w-0">
                <div className="text-sm font-medium truncate">{d.name}{d.id === data?.me ? " (this device)" : ""}</div>
                <div className="text-xs text-fg-muted">
                  {PLATFORM[d.platform] || d.platform} · active {agoTs(d.last_seen)}{d.last_ip ? ` · ${d.last_ip}` : ""}{d.app_version ? ` · v${d.app_version}` : ""}
                </div>
              </div>
              <button className={_btnGhost} onClick={() => rename(d)}>Rename</button>
              {confirm === d.id
                ? <button className="px-3 py-1.5 rounded-lg bg-danger text-white" onClick={() => revoke(d.id)}>Confirm revoke</button>
                : <button className={_btnGhost} onClick={() => setConfirm(d.id)}>Revoke</button>}
            </li>
          ))}
        </ul>
      </Section>
    </>
  );
}

// The key this app uses to reach the agent, viewable again any time (the owner may
// not have kept the one the installer printed). A linked device sees only its own key.
export function AccessKey() {
  const [info, setInfo] = useState(null);
  const [shown, setShown] = useState(false);
  const [copied, setCopied] = useState(false);
  useEffect(() => { fetchAccessKey().then(setInfo).catch(() => setInfo(null)); }, []);
  if (info?.kind === "desktop") {
    return (
      <Section title="Access key"
               hint="This app runs the agent on this computer and needs no access key: it uses a private one made fresh each time it starts. Phones, browsers and other computers each get their own key when you link them below, and you can revoke any of them.">
        <span />
      </Section>
    );
  }
  if (!info?.key) return null;
  const owner = info.kind === "owner";
  const copy = async () => {
    try { await navigator.clipboard.writeText(info.key); setCopied(true); setTimeout(() => setCopied(false), 1500); }
    catch { setShown(true); }
  };
  return (
    <Section title="Access key"
             hint={owner
               ? "The server's master access key. Anyone with it has full control of this agent: keep it private."
               : `This app's own key${info.device?.name ? ` (${info.device.name})` : ""}. Revoking this device below turns it off. To open the agent in a browser, link it with a sign-in code instead of sharing this key.`}>
      <div className={_box}>
        <div className="flex flex-wrap items-center gap-2">
          <code className="flex-1 min-w-0 truncate rounded-lg border border-border bg-bg px-3 py-2 text-sm" data-testid="access-key">
            {shown ? info.key : "•".repeat(Math.min(32, info.key.length))}
          </code>
          <button type="button" className={_btnGhost} onClick={() => setShown((v) => !v)}>{shown ? "Hide" : "Show"}</button>
          <button type="button" className={_btn} onClick={copy}>{copied ? "Copied" : "Copy"}</button>
        </div>
      </div>
    </Section>
  );
}
