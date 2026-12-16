// Settings → Lab (Phase 24): the frontier features, each off until turned on here.
// The master switch first; a feature runs only when it and its own switch are on.

import { useEffect, useState } from "react";
import { deleteMail, fetchCloudBrowser, fetchLab, fetchMailbox, fetchMesh, fetchOpenCommerce, newCommerceKeys, newMailboxSecret, saveCloudBrowser, saveLab, saveMailboxSenders, saveOpenCommerce } from "../../api.js";
import { Block, Toggle } from "./shared.jsx";

const WHERE = { server: "Runs on the server", desktop: "Runs on this computer", phone: "Runs on your phone" };

export function LabTab() {
  const [lab, setLab] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    fetchLab().then((d) => (d && Array.isArray(d.features) ? setLab(d) : setErr("Couldn't load the Lab settings.")));
  }, []);
  const save = (body) => saveLab(body).then((d) => {
    if (d && d.features) { setLab(d); setErr(""); } else setErr("Couldn't save. Try again.");
  });

  if (!lab) return <p className="text-sm text-fg-subtle">{err || "Loading…"}</p>;
  return (
    <div className="space-y-8">
      <Block title="Lab features"
             hint="Early features that may change or break. Each one stays off until you turn it on, and you can turn it off again at any time.">
        <div className="rounded-xl border border-border px-3.5 py-3">
          <Toggle label="Turn on Lab features" checked={lab.enabled} onChange={(v) => save({ enabled: v })} />
        </div>
        {err && <p role="alert" className="text-xs text-danger">{err}</p>}
      </Block>
      <ul className={"rounded-xl border border-border divide-y divide-border " + (lab.enabled ? "" : "opacity-50")}
          aria-label="Lab features">
        {lab.features.map((f) => (
          <li key={f.id} className="px-3.5 py-3 space-y-1" data-lab={f.id}>
            <fieldset disabled={!lab.enabled}>
              <Toggle label={f.label} checked={f.on} onChange={(v) => save({ features: { [f.id]: v } })} />
            </fieldset>
            <p className="text-xs text-fg-subtle leading-relaxed">{f.description}</p>
            <p className="text-2xs text-fg-subtle">{WHERE[f.where] || f.where}{f.active ? " · on" : ""}</p>
          </li>
        ))}
      </ul>
      {lab.features.some((f) => f.id === "mesh" && f.active) && <MeshDevices />}
      {lab.features.some((f) => f.id === "cloud_browser" && f.active) && <CloudBrowser />}
      {lab.features.some((f) => f.id === "mailbox" && f.active) && <Mailbox />}
      {lab.features.some((f) => f.id === "open_commerce" && f.active) && <OpenCommerce />}
    </div>
  );
}

// 24.2: what each device can do right now (this instance + the linked phone).
function MeshDevices() {
  const [mesh, setMesh] = useState(null);
  useEffect(() => { fetchMesh().then(setMesh); }, []);
  if (!mesh) return null;
  return (
    <Block title="Devices right now" hint="Your agent picks where each step runs from this. A phone shows up while its app is linked and connected.">
      <ul className="rounded-xl border border-border divide-y divide-border" aria-label="Devices right now">
        {mesh.devices.map((d) => (
          <li key={d.id} className="px-3.5 py-2.5 text-sm">
            <div className="text-fg">{d.label}{d.local ? " (this one)" : ""}{d.online ? "" : " · offline"}</div>
            <div className="text-xs text-fg-subtle">
              {[d.kind, d.battery != null ? `battery ${d.battery}%${d.charging ? " charging" : ""}` : "",
                d.kind === "phone" && d.network !== "unknown" ? d.network : "",
                d.unlocked === false ? "locked" : "", d.apps?.length ? `UPI: ${d.apps.join(", ")}` : "",
                d.situation ? `“${d.situation}”` : ""].filter(Boolean).join(" · ")}
            </div>
            <div className="text-2xs text-fg-subtle">Can: {d.caps.join(", ")}</div>
          </li>
        ))}
      </ul>
    </Block>
  );
}

// 24.4: where the cloud browser runs, and the live view.
function CloudBrowser() {
  const [st, setSt] = useState(null);
  const [addr, setAddr] = useState("");
  const [msg, setMsg] = useState("");
  useEffect(() => { fetchCloudBrowser().then((d) => { if (d) { setSt(d); } }); }, []);
  const save = () => saveCloudBrowser(addr.trim()).then((d) => {
    if (d && "configured" in d) { setSt(d); setMsg(d.configured ? "Saved. The agent's next browser step uses it." : "Cleared: the agent uses this computer's browser."); }
    else setMsg("Couldn't save: give an address like http://127.0.0.1:9222.");
  });
  return (
    <Block title="Cloud browser"
           hint="A Chromium on your own server (see deploy/cloud-browser). Leave the address empty to watch this computer's agent browser instead.">
      <div className="flex gap-2">
        <input value={addr} onChange={(e) => setAddr(e.target.value)} aria-label="Cloud browser address"
               placeholder={st?.configured ? "Saved — type a new address to change it" : "http://127.0.0.1:9222"}
               className="flex-1 rounded-lg border border-border bg-bg px-3 py-1.5 text-sm outline-none focus:border-accent" />
        <button type="button" onClick={save} className="rounded-lg border border-border px-3 py-1.5 text-sm text-fg">Save</button>
      </div>
      {msg && <p className="text-xs text-fg-subtle" role="status">{msg}</p>}
      <div className="flex items-center gap-3">
        <button type="button" onClick={() => window.dispatchEvent(new CustomEvent("namma-open-live-browser"))}
                className="rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-accent-fg">Open live view</button>
        <span className="text-xs text-fg-subtle">
          {st ? `${st.running ? (st.cloud ? "Cloud browser connected" : "This computer's browser is open") : "The agent's browser isn't open yet"}${st.control === "user" ? " · you have control" : ""}` : ""}
        </span>
      </div>
    </Block>
  );
}

// 24.5: the agent's mailbox: who may forward, the worker's secret, what arrived.
function Mailbox() {
  const [st, setSt] = useState(null);
  const [senders, setSenders] = useState("");
  const [secret, setSecret] = useState("");
  const [msg, setMsg] = useState("");
  const load = () => fetchMailbox().then((d) => { if (d) { setSt(d); setSenders((d.allowed_senders || []).join(", ")); } });
  useEffect(() => { load(); }, []);
  useEffect(() => {
    const on = () => load();
    window.addEventListener("namma-mailbox", on);
    return () => window.removeEventListener("namma-mailbox", on);
  }, []);
  const save = () => saveMailboxSenders(senders.split(/[\s,]+/).filter(Boolean)).then((d) => {
    if (d && d.allowed_senders) { setSt(d); setMsg("Saved."); } else setMsg("Couldn't save: use full addresses like you@gmail.com, or @your-domain.");
  });
  const fresh = () => newMailboxSecret().then((d) => { if (d?.secret) { setSecret(d.secret); load(); } else setMsg("Couldn't make a secret."); });
  const facts = (f) => Object.entries(f || {}).map(([k, v]) => `${k} ${v}`).join(" · ");
  return (
    <Block title="Mailbox"
           hint="Forward receipts and tickets to your agent's address. Set up the Cloudflare mail worker from deploy/mailbox.">
      <label className="block text-xs text-fg-subtle" htmlFor="mailbox-senders">Your addresses (only mail from these is kept)</label>
      <div className="flex gap-2">
        <input id="mailbox-senders" value={senders} onChange={(e) => setSenders(e.target.value)}
               placeholder="you@gmail.com, @your-domain.com"
               className="flex-1 rounded-lg border border-border bg-bg px-3 py-1.5 text-sm outline-none focus:border-accent" />
        <button type="button" onClick={save} className="rounded-lg border border-border px-3 py-1.5 text-sm text-fg">Save</button>
      </div>
      <div className="flex items-center gap-3">
        <button type="button" onClick={fresh} className="rounded-lg border border-border px-3 py-1.5 text-sm text-fg">
          {st?.has_secret ? "Replace the secret" : "New secret"}
        </button>
        <span className="text-xs text-fg-subtle">{st?.has_secret ? "The mail worker has a secret." : "No secret yet: mail can't arrive."}</span>
      </div>
      {secret && (
        <p className="text-xs text-fg" role="status">
          Put this in the worker (<code>wrangler secret put NAMMA_MAILBOX_SECRET</code>). It's shown only now:{" "}
          <code className="select-all break-all">{secret}</code>
        </p>
      )}
      {msg && <p className="text-xs text-fg-subtle" role="status">{msg}</p>}
      <ul className="divide-y divide-border" aria-label="Forwarded mail">
        {(st?.items || []).map((m) => (
          <li key={m.id} className="flex items-start gap-2 py-1.5 text-sm">
            <span className="rounded bg-surface px-1.5 text-xs text-fg-subtle">{m.kind}</span>
            <span className="flex-1 min-w-0">
              <span className="block truncate text-fg">{m.subject || "(no subject)"}</span>
              <span className="block truncate text-xs text-fg-subtle">{m.sender}{facts(m.facts) ? ` · ${facts(m.facts)}` : ""}{m.flagged ? " · flagged" : ""}</span>
            </span>
            <button type="button" aria-label={`Delete ${m.subject || "message"}`} onClick={() => deleteMail(m.id).then(load)}
                    className="text-xs text-fg-subtle hover:text-danger">Delete</button>
          </li>
        ))}
        {st && !(st.items || []).length && <li className="py-1.5 text-xs text-fg-subtle">Nothing forwarded yet.</li>}
      </ul>
    </Block>
  );
}

// 24.7: the open network (ONDC / Beckn): this agent's network identity, its signing key,
// and where orders go. The seller collects any money; the agent never holds it.
const OC_FIELDS = [
  ["bap_id", "Your buyer-app id (subscriber id)", "agent.your-domain"],
  ["bap_uri", "Callback address", "https://agent.your-domain/api/beckn"],
  ["gateway_url", "Gateway search address", "https://gateway…/search"],
  ["registry_url", "Registry address (for sellers' keys)", "https://registry…"],
];
const ADDR = [["building", "House / building"], ["locality", "Area"], ["city", "City"], ["state", "State"], ["area_code", "PIN code"]];

function OpenCommerce() {
  const [st, setSt] = useState(null);
  const [form, setForm] = useState({});
  const [msg, setMsg] = useState("");
  const fill = (d) => { setSt(d); setForm({ ...Object.fromEntries(OC_FIELDS.map(([k]) => [k, d[k] || ""])), ...(d.delivery || {}),
    address: { ...((d.delivery || {}).address || {}) } }); };
  useEffect(() => { fetchOpenCommerce().then((d) => d && fill(d)); }, []);
  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }));
  const setAddr = (k, v) => setForm((f) => ({ ...f, address: { ...f.address, [k]: v } }));
  const save = () => saveOpenCommerce({
    ...Object.fromEntries(OC_FIELDS.map(([k]) => [k, form[k] || ""])),
    delivery: { name: form.name || "", phone: form.phone || "", gps: form.gps || "", address: form.address || {} },
  }).then((d) => { if (d && "missing" in d) { fill(d); setMsg("Saved."); } else setMsg("Couldn't save: network addresses must be https://."); });
  const keys = () => newCommerceKeys().then((d) => { if (d?.public_key) { setMsg("New signing key made. Register this public key with the network."); fetchOpenCommerce().then((x) => x && fill(x)); } });
  const input = (id, label, value, onChange, ph = "") => (
    <label key={id} className="block text-xs text-fg-subtle">{label}
      <input value={value || ""} onChange={(e) => onChange(e.target.value)} placeholder={ph} aria-label={label}
             className="mt-0.5 block w-full rounded-lg border border-border bg-bg px-3 py-1.5 text-sm text-fg outline-none focus:border-accent" />
    </label>
  );
  if (!st) return null;
  return (
    <Block title="Open commerce"
           hint="Search, order and track with open-network (ONDC / Beckn) sellers. Live ONDC needs you registered as a network participant; a sandbox works for trying it.">
      <div className="grid gap-2 sm:grid-cols-2">
        {OC_FIELDS.map(([k, label, ph]) => input(k, label, form[k], (v) => set(k, v), ph))}
      </div>
      <div className="flex items-center gap-3">
        <button type="button" onClick={keys} className="rounded-lg border border-border px-3 py-1.5 text-sm text-fg">
          {st.has_key ? "Replace the signing key" : "Make a signing key"}
        </button>
        {st.public_key && <code className="text-xs text-fg-subtle break-all select-all" aria-label="Public signing key">{st.public_key}</code>}
      </div>
      <div className="text-xs font-medium text-fg">Deliver to</div>
      <div className="grid gap-2 sm:grid-cols-2">
        {input("name", "Name", form.name, (v) => set("name", v))}
        {input("phone", "Phone", form.phone, (v) => set("phone", v))}
        {ADDR.map(([k, label]) => input(`a-${k}`, label, form.address?.[k], (v) => setAddr(k, v)))}
        {input("gps", "Location (lat,long)", form.gps, (v) => set("gps", v), "12.97,77.59")}
      </div>
      <div className="flex items-center gap-3">
        <button type="button" onClick={save} className="rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-accent-fg">Save</button>
        <span className="text-xs text-fg-subtle" role="status">
          {msg || (st.missing.length ? `Still needed: ${st.missing.join(", ")}` : st.delivery_missing.length ? `Delivery still needs: ${st.delivery_missing.join(", ")}` : "Ready.")}
        </span>
      </div>
    </Block>
  );
}
