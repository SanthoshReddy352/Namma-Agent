// Settings → Connectors (Phase 18.3): sign in to services, link several accounts,
// set read/write per connector, test, revoke — and add a custom connector for any
// service with no preset. Tokens never reach this page; it only sees accounts,
// scopes, toggles and health.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  connectConnector, deleteCustomConnector, disconnectConnector, discoverConnector, exportConnector,
  fetchAddons, fetchConnectors, importConnector, pollConnectorDevice, saveCustomConnector, setConnectorCredential,
  testConnector, updateAddon, updateConnector,
} from "../../api.js";
import { prepareSignIn } from "../../signinWindow.js";
import { SecretField } from "../SetupUI.jsx";
import { Section } from "./shared.jsx";

const inputCls = "w-full rounded-lg border border-border bg-bg px-3 py-1.5 text-sm outline-none focus:border-brand";
const btn = "px-3 py-1.5 rounded-lg border border-border text-sm hover:bg-surface-raised disabled:opacity-40";
const primary = "px-3 py-1.5 rounded-lg bg-brand text-white text-sm hover:bg-brand-deep disabled:opacity-40";

function Toggle({ label, checked, onChange, hint }) {
  return (
    <label className="inline-flex items-center gap-1.5 text-xs text-fg-soft" title={hint}>
      <input type="checkbox" role="switch" aria-label={label} checked={!!checked}
             onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  );
}

export function CopyField({ value, label = "Redirect URI" }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex items-center gap-2">
      <code aria-label={label} className="flex-1 truncate rounded bg-surface-raised px-2 py-1 text-xs">{value}</code>
      <button type="button" className={btn} onClick={() => {
        navigator.clipboard?.writeText(value).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); });
      }}>{copied ? "Copied" : "Copy"}</button>
    </div>
  );
}

// "Needs an OAuth client": the redirect URI to paste, then the client ID and secret.
function ClientSetup({ c, onSaved }) {
  const [clientId, setClientId] = useState("");
  const [note, setNote] = useState(null);
  async function save(ev) {
    ev.preventDefault();
    const r = await updateConnector(c.id, { client_id: clientId.trim() });
    if (r?.ok) { setClientId(""); setNote("Saved."); onSaved?.(); } else setNote(r?.error || "Couldn't save it.");
  }
  return (
    <div className="mt-2 rounded-lg border border-dashed border-border p-3 space-y-2 text-sm">
      <p className="text-fg-soft">
        {c.title} needs an OAuth app of your own first. Create one
        {c.docs_url ? <> at <a className="text-brand hover:underline" href={c.docs_url} target="_blank" rel="noreferrer noopener">its developer console ↗</a></> : " in its developer console"},
        and paste this as the redirect URI:
      </p>
      <CopyField value={c.redirect_uri} />
      <form onSubmit={save} className="flex gap-2 items-end">
        <label className="flex-1 text-xs text-fg-subtle space-y-0.5"><span>Client ID</span>
          <input aria-label="Client ID" className={inputCls} value={clientId} onChange={(e) => setClientId(e.target.value)} spellCheck={false} />
        </label>
        <button type="submit" className={primary} disabled={!clientId.trim()}>Save</button>
      </form>
      {c.client_secret_env && c.client_auth !== "none" && (
        <SecretField name={c.client_secret_env} label={`${c.title} client secret`} compact
                     why="Stored in the vault; used only to finish the sign-in." onSaved={onSaved} />
      )}
      {note && <div role="status" className="text-xs text-fg-subtle">{note}</div>}
    </div>
  );
}

// Starts a sign-in and follows it: a popup for the browser flow, a code for the
// device flow, a key field for API-key connectors. Flips on connector events.
export function SignIn({ c, label = "", device = false, onDone, autoStart = false }) {
  const [state, setState] = useState(null);   // {mode, user_code, …}
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  const poll = useCallback((flowId, interval) => {
    timer.current = setTimeout(async () => {
      const r = await pollConnectorDevice(c.id, flowId);
      if (r?.status === "ok") { setState({ mode: "done" }); onDone?.(); return; }
      if (!r?.ok) { setErr(r?.error || "Sign-in failed."); setState(null); return; }
      poll(flowId, r.status === "slow_down" ? interval + 5 : interval);
    }, Math.max(2, interval) * 1000);
  }, [c.id, onDone]);
  async function start() {
    // Reserve the sign-in window now, while this is still the user's click.
    const win = !device && (c.kind || "oauth") === "oauth" ? prepareSignIn() : null;
    setBusy(true); setErr(null);
    const r = await connectConnector(c.id, { label, device });
    setBusy(false);
    if (!r?.ok || r.mode !== "redirect") win?.cancel();
    if (!r?.ok) { setErr(r?.error || "Couldn't start the sign-in."); return; }
    if (r.mode === "redirect") {
      const opened = win ? win.go(r.authorize_url) : false;
      setState({ ...r, opened });
    } else setState(r);
    if (r.mode === "device") poll(r.flow_id, r.interval || 5);
  }
  useEffect(() => { if (autoStart) start(); }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  if (state?.mode === "secret") return <KeyForm c={c} label={label} onDone={onDone} />;
  return (
    <div className="space-y-1.5">
      {!state && <button type="button" className={primary} disabled={busy} onClick={start}>
        {busy ? "Starting…" : device ? "Sign in with a code" : `Sign in to ${c.title}`}</button>}
      {state?.mode === "redirect" && (state.opened ? (
        <p className="text-xs text-fg-subtle">A sign-in window opened. Approve there; this updates by itself.{" "}
          <a className="text-brand hover:underline" href={state.authorize_url} target="_blank" rel="noreferrer noopener">Open it again ↗</a></p>
      ) : (
        <div className="space-y-1">
          <a className={`${primary} inline-block`} href={state.authorize_url} target="_blank" rel="noreferrer noopener">
            Continue to {c.title} ↗</a>
          <p className="text-xs text-fg-subtle">Your browser blocked the sign-in window. Use this button; this page updates by itself.</p>
        </div>
      ))}
      {state?.mode === "device" && (
        <p className="text-sm">Open <a className="text-brand hover:underline" href={state.verification_uri_complete || state.verification_uri}
             target="_blank" rel="noreferrer noopener">{state.verification_uri}</a> and enter{" "}
          <code className="text-base font-semibold tracking-widest">{state.user_code}</code></p>
      )}
      {err && <div role="alert" className="text-xs text-danger">{err}</div>}
    </div>
  );
}

function KeyForm({ c, label, onDone }) {
  const [value, setValue] = useState("");
  const [err, setErr] = useState(null);
  async function save(ev) {
    ev.preventDefault();
    const r = await setConnectorCredential(c.id, value, label);
    setValue("");
    if (r?.ok) onDone?.(); else setErr(r?.error || "Couldn't save it.");
  }
  return (
    <form onSubmit={save} className="flex gap-2 items-end">
      <label className="flex-1 text-xs text-fg-subtle space-y-0.5"><span>{c.title} {String(c.kind || "key").replace("_", " ")}</span>
        <input aria-label={`${c.title} key`} type="password" autoComplete="new-password" className={inputCls}
               value={value} onChange={(e) => setValue(e.target.value)} />
      </label>
      <button type="submit" className={primary} disabled={!value}>Save</button>
      {err && <span className="text-xs text-danger">{err}</span>}
    </form>
  );
}

function Account({ c, a, onChanged }) {
  const [note, setNote] = useState(null);
  const health = a.health || {};
  return (
    <li className="flex flex-wrap items-center gap-2 py-1.5 text-sm">
      <span className="font-medium">{a.label}</span>
      {a.identity && a.identity !== a.label && <span className="text-fg-subtle">{a.identity}</span>}
      {a.default && <span className="rounded bg-brand/10 px-1.5 text-xs text-brand">default</span>}
      <span className={`text-xs ${health.ok === false ? "text-danger" : "text-fg-subtle"}`}>
        {health.ok === true ? "✓ working" : health.ok === false ? `failing: ${health.detail}` : "untested"}
      </span>
      <span className="ml-auto flex gap-2">
        <button type="button" className="text-xs underline text-fg-subtle hover:text-fg"
                onClick={async () => { const r = await testConnector(c.id, a.id); setNote(r?.ok ? `OK (${r.identity || r.detail})` : `Failed: ${r?.detail}`); onChanged(); }}>Test</button>
        {!a.default && <button type="button" className="text-xs underline text-fg-subtle hover:text-fg"
                               onClick={async () => { await updateConnector(c.id, { default_account: a.id }); onChanged(); }}>Make default</button>}
        <button type="button" className="text-xs underline text-fg-subtle hover:text-danger"
                onClick={async () => { await disconnectConnector(c.id, a.id); onChanged(); }}>Disconnect</button>
      </span>
      {note && <span role="status" className="basis-full text-xs text-fg-subtle">{note}</span>}
    </li>
  );
}

function ConnectorRow({ c, onChanged }) {
  const [adding, setAdding] = useState(false);
  const [label, setLabel] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [editing, setEditing] = useState(null);     // the definition text while editing
  const badge = c.mcp ? "MCP" : c.custom ? "custom" : null;
  async function exportIt(asPlugin = false) {
    const r = await exportConnector(c.id, asPlugin);
    if (!r?.ok) return;
    const blob = new Blob([JSON.stringify(r.bundle, null, 1)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = `${c.id}.${asPlugin ? "plugin" : "connector"}.json`; a.click();
  }
  async function edit() {
    const r = await exportConnector(c.id);
    if (r?.ok) setEditing(JSON.stringify(r.bundle.connector, null, 1));
  }
  return (
    <li className="p-3 space-y-1.5" aria-label={c.title}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{c.title}</span>
        {badge && <span className="rounded border border-border px-1.5 text-xs text-fg-subtle">{badge}</span>}
        <span className="text-xs text-fg-subtle">{c.description}</span>
        <span className="ml-auto flex gap-3">
          <Toggle label="Read" checked={c.read} hint="Tools that only read"
                  onChange={async (v) => { await updateConnector(c.id, { read: v }); onChanged(); }} />
          <Toggle label="Write" checked={c.write} hint="Tools that change things — each asks for approval"
                  onChange={async (v) => { await updateConnector(c.id, { write: v }); onChanged(); }} />
        </span>
      </div>
      {c.accounts?.length > 0 && (
        <ul className="pl-3 border-l border-border">{c.accounts.map((a) => <Account key={a.id} c={c} a={a} onChanged={onChanged} />)}</ul>
      )}
      {c.needs_client ? <ClientSetup c={c} onSaved={onChanged} /> : (
        <div className="flex flex-wrap items-end gap-2">
          {!adding && <button type="button" className={btn} onClick={() => setAdding(true)}>
            {c.connected ? "Add another account" : "Connect"}</button>}
          {adding && (
            <>
              <label className="text-xs text-fg-subtle space-y-0.5"><span>Account name (optional)</span>
                <input aria-label="Account name" className={inputCls} value={label} placeholder="Work, Personal…"
                       onChange={(e) => setLabel(e.target.value)} />
              </label>
              <SignIn c={c} label={label} onDone={() => { setAdding(false); onChanged(); }} />
              {c.has_device_flow && <SignIn c={c} label={label} device onDone={() => { setAdding(false); onChanged(); }} />}
              <button type="button" className={btn} onClick={() => setAdding(false)}>Cancel</button>
            </>
          )}
        </div>
      )}
      {editing !== null && (
        <AddCustom initial={editing} lockId={c.id} onCancel={() => setEditing(null)}
                   onSaved={() => { setEditing(null); onChanged(); }} />
      )}
      {c.custom && editing === null && (
        <div className="flex flex-wrap gap-3 text-xs">
          <button type="button" className="underline text-fg-subtle hover:text-fg" onClick={edit}>Edit</button>
          <button type="button" className="underline text-fg-subtle hover:text-fg" onClick={() => exportIt(false)}>Export</button>
          <button type="button" className="underline text-fg-subtle hover:text-fg" onClick={() => exportIt(true)}>Export as plugin</button>
          {!confirm && <button type="button" className="underline text-fg-subtle hover:text-danger" onClick={() => setConfirm(true)}>Remove</button>}
          {confirm && <>
            <span>Remove {c.title} and sign out of every account?</span>
            <button type="button" className="underline text-danger" onClick={async () => { await deleteCustomConnector(c.id); onChanged(); }}>Remove</button>
            <button type="button" className="underline" onClick={() => setConfirm(false)}>Keep</button>
          </>}
        </div>
      )}
    </li>
  );
}

const TEMPLATE = {
  id: "", title: "", kind: "oauth", authorize_url: "", token_url: "", scopes: [],
  client_auth: "client_secret_post", pkce: true, client_id_env: "", client_secret_env: "",
  api_base: "", test_path: "", docs_url: "",
};

function AddCustom({ onSaved, initial = "", lockId = "", onCancel }) {
  const [service, setService] = useState("");
  const [text, setText] = useState(initial);
  const [note, setNote] = useState(null);
  const [pending, setPending] = useState(null);   // {show, body, kind}
  async function discover() {
    setNote("Looking for published OAuth metadata…");
    const r = await discoverConnector(service);
    if (!r?.ok) { setNote(r?.error || "Nothing published; fill the endpoints in from the service's docs."); return; }
    const host = service.replace(/^https?:\/\//, "").split("/")[0];
    const id = host.split(".").slice(-2, -1)[0] || "custom";
    setText(JSON.stringify({ ...TEMPLATE, id, title: id[0].toUpperCase() + id.slice(1),
      authorize_url: r.authorize_url, token_url: r.token_url, device_url: r.device_url || undefined,
      revoke_url: r.revoke_url || undefined, registration_url: r.registration_url || undefined,
      pkce: r.pkce, client_auth: r.client_auth,
      client_id_env: `${id.toUpperCase()}_OAUTH_CLIENT_ID`,
      client_secret_env: r.client_auth === "none" ? "" : `${id.toUpperCase()}_OAUTH_CLIENT_SECRET` }, null, 1));
    setNote(`Found at ${r.source}. Add the API base and a test path, then save.`);
  }
  async function save(confirmed = false) {
    let body;
    try { body = JSON.parse(text); } catch { setNote("That isn't valid JSON."); return; }
    if (body?.format === "namma-plugin/1") { setNote("That's a plugin: install it from Settings → Skills → Plugins, where you'll see what it adds."); return; }
    if (lockId && body?.id !== lockId) { setNote(`Keep the id "${lockId}" (to rename, add a new connector and remove this one).`); return; }
    const isBundle = body?.format === "namma-connector/1";
    const r = isBundle ? await importConnector(body, confirmed)
      : await saveCustomConnector({ definition: body, service, confirmed });
    if (r?.needs_confirmation) { setPending({ show: r.show }); return; }
    setPending(null);
    if (r?.ok) { setText(""); setNote("Saved."); onSaved?.(); } else setNote(r?.error || "Couldn't save it.");
  }
  return (
    <div className="space-y-2">
      {!lockId && <div className="flex gap-2 items-end">
        <label className="flex-1 text-xs text-fg-subtle space-y-0.5"><span>Service domain</span>
          <input aria-label="Service domain" className={inputCls} placeholder="strava.com" value={service}
                 onChange={(e) => setService(e.target.value)} />
        </label>
        <button type="button" className={btn} disabled={!service.trim()} onClick={discover}>Find endpoints</button>
      </div>}
      <label className="block text-xs text-fg-subtle space-y-0.5"><span>Definition, or an exported connector file</span>
        <textarea aria-label="Connector definition" rows={8} spellCheck={false} className={`${inputCls} font-mono text-xs`}
                  value={text} onChange={(e) => setText(e.target.value)}
                  placeholder={JSON.stringify(TEMPLATE, null, 1)} />
      </label>
      {pending && (
        <div role="alert" className="rounded-lg border border-warning/50 p-3 text-sm space-y-1">
          <p>These endpoints weren't published by the service itself. Check they belong to it before saving:</p>
          <ul className="text-xs font-mono">{Object.entries(pending.show || {}).map(([k, v]) => <li key={k}>{k}: {v}</li>)}</ul>
          <button type="button" className={primary} onClick={() => save(true)}>They're right, save</button>
        </div>
      )}
      <div className="flex items-center gap-2">
        <button type="button" className={primary} disabled={!text.trim()} onClick={() => save(false)}>Save connector</button>
        {onCancel && <button type="button" className={btn} onClick={onCancel}>Cancel</button>}
        {note && <span role="status" className="text-xs text-fg-subtle">{note}</span>}
      </div>
      <p className="text-xs text-fg-subtle">Definitions never hold secrets: name the client secret in <code>client_secret_env</code> and save its value through the secure field.</p>
    </div>
  );
}

export function Addons() {
  const [rows, setRows] = useState(null);
  const load = () => fetchAddons().then((r) => setRows(r?.addons || [])).catch(() => setRows([]));
  useEffect(() => { load(); }, []);
  if (!rows) return null;
  async function set(id, body) { await updateAddon(id, body); load(); }
  return (
    <ul className="rounded-xl border border-border divide-y divide-border">
      {rows.map((a) => (
        <li key={a.id} className="p-3 space-y-1.5" aria-label={a.title}>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{a.title}</span>
            {!a.verified_live && <span className="rounded border border-border px-1.5 text-xs text-fg-subtle">not live-tested</span>}
            <span className="ml-auto flex gap-3">
              <Toggle label="On" checked={a.enabled} onChange={(v) => set(a.id, { enabled: v })} />
              {a.enabled && <Toggle label="Write" checked={a.write} hint="Changes in those apps — each asks for approval"
                                    onChange={(v) => set(a.id, { write: v })} />}
            </span>
          </div>
          {a.enabled && <>
            <p role="note" className="text-xs text-warning">{a.warning}</p>
            {!a.key_set && <SecretField name={a.key_env} label={`${a.title} key`} url={a.docs_url} why="Kept in the vault; the assistant never sees it." compact onSaved={load} />}
            {a.needs_project && (
              <label className="block text-xs text-fg-subtle space-y-0.5"><span>Project id</span>
                <input aria-label={`${a.title} project id`} className={inputCls} defaultValue={a.project_id}
                       onBlur={(e) => e.target.value !== a.project_id && set(a.id, { project_id: e.target.value })} />
              </label>
            )}
          </>}
        </li>
      ))}
    </ul>
  );
}

export function ConnectorsTab() {
  const [data, setData] = useState(null);
  const [notice, setNotice] = useState(null);
  const load = useCallback(() => fetchConnectors().then(setData).catch(() => setData({ connectors: [] })), []);
  useEffect(() => {
    load();
    const q = new URLSearchParams(window.location.search);
    if (q.get("connected")) setNotice(`Connected ${q.get("connected")}.`);
    if (q.get("oauth_error")) setNotice(`Sign-in failed: ${q.get("oauth_error")}`);
    const on = (e) => {
      const d = e.detail || {};
      if (d.type === "connector_failed") setNotice(`Sign-in failed: ${d.error}`);
      if (d.type === "connector_connected") setNotice(`Connected ${d.title || d.connector}${d.identity ? ` as ${d.identity}` : ""}.`);
      load();
    };
    window.addEventListener("namma-connector", on);
    return () => window.removeEventListener("namma-connector", on);
  }, [load]);
  if (!data) return <div className="text-sm text-fg-subtle">Loading…</div>;
  const list = data.connectors || [];
  const connected = list.filter((c) => c.connected);
  const available = list.filter((c) => !c.connected);
  return (
    <div className="space-y-6">
      {notice && <div role="status" className="rounded-lg border border-border bg-surface-raised px-3 py-2 text-sm">{notice}</div>}
      <Section title="Connected" hint="Each account keeps its own sign-in. Writes are off until you turn them on, and each one still asks.">
        {connected.length ? <ul className="rounded-xl border border-border divide-y divide-border">
          {connected.map((c) => <ConnectorRow key={c.id} c={c} onChanged={load} />)}</ul>
          : <p className="text-sm text-fg-subtle">Nothing connected yet.</p>}
      </Section>
      <Section title="Available" hint="Sign in once; the assistant uses the service without ever seeing a token.">
        <ul className="rounded-xl border border-border divide-y divide-border">
          {available.map((c) => <ConnectorRow key={c.id} c={c} onChanged={load} />)}</ul>
      </Section>
      <Section title="Add any other service" hint="Custom connectors use the same sign-in, refresh and revoke as the built-in ones.">
        <AddCustom onSaved={load} />
      </Section>
      <Section title="Add-ons" hint="Optional services that hold sign-ins to many more apps, with your own account there. Off until you turn one on; a service you connect above always wins.">
        <Addons />
      </Section>
    </div>
  );
}

export default ConnectorsTab;
