// Settings → Skills → Plugins (Phase 18.11): install a plugin bundle (skills,
// connectors, MCP servers, tools, hooks) after reading what it will do. Install only
// goes ahead with the digest of the bundle whose permissions were shown.

import { useEffect, useState } from "react";
import { fetchPlugins, installPlugin, previewPlugin, uninstallPlugin } from "../../api.js";

const input = "w-full rounded-lg border border-border bg-bg px-3 py-2 text-sm outline-none focus:border-brand";
const ghost = "px-3 py-1.5 rounded-lg border border-border hover:bg-surface-hover text-sm disabled:opacity-50";
const primary = "px-3 py-1.5 rounded-lg bg-brand text-white hover:bg-brand-deep disabled:opacity-50 text-sm";

const SIG = {
  trusted: (s) => ({ tone: "text-success", text: `Signed by ${s.signer}` }),
  signed: () => ({ tone: "text-warning", text: "Signed, by a key you haven't trusted" }),
  unsigned: () => ({ tone: "text-warning", text: "Unsigned: the author can't be checked" }),
  unverifiable: (s) => ({ tone: "text-warning", text: s.error || "Signature can't be checked here" }),
  invalid: (s) => ({ tone: "text-danger", text: `Signature check failed: ${s.error || ""}` }),
};

function readSource(text) {
  const t = text.trim();
  if (t.startsWith("https://")) return { url: t };
  try { return { bundle: JSON.parse(t) }; } catch { return null; }
}

export function PluginPreview({ data, onInstall, onCancel, busy }) {
  const sig = (SIG[data.signature?.status] || SIG.unsigned)(data.signature || {});
  const [showCode, setShowCode] = useState(false);
  const code = [...(data.code?.tools || []).map((c) => ({ ...c, kind: "tools" })),
    ...(data.code?.hooks || []).map((c) => ({ ...c, kind: "hooks" }))];
  return (
    <div className="rounded-xl border border-border p-3 space-y-2" aria-label="Plugin preview">
      <div className="flex flex-wrap items-baseline gap-2">
        <span className="font-medium">{data.name || "Plugin"}</span>
        {data.version && <span className="text-xs text-fg-subtle">{data.version}</span>}
        {data.author && <span className="text-xs text-fg-subtle">by {data.author}</span>}
        <span className={`text-xs ${sig.tone}`}>{sig.text}</span>
      </div>
      {data.description && <p className="text-sm text-fg-soft">{data.description}</p>}
      {data.errors?.length > 0 && (
        <ul role="alert" className="text-sm text-danger list-disc pl-5">{data.errors.map((e) => <li key={e}>{e}</li>)}</ul>
      )}
      {data.permissions?.length > 0 && (
        <div>
          <p className="text-sm font-medium">Installing it will:</p>
          <ul className="text-sm list-disc pl-5 space-y-0.5">{data.permissions.map((p) => <li key={p}>{p}</li>)}</ul>
        </div>
      )}
      {data.warnings?.length > 0 && (
        <ul className="text-xs text-warning list-disc pl-5">{data.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
      )}
      {code.length > 0 && (
        <div>
          <button type="button" className="text-xs underline text-fg-subtle" onClick={() => setShowCode((v) => !v)}>
            {showCode ? "Hide the code" : `Read the code (${code.length} file${code.length > 1 ? "s" : ""})`}</button>
          {showCode && code.map((c) => (
            <div key={`${c.kind}/${c.file}`} className="mt-2">
              <div className="text-xs font-mono text-fg-subtle">{c.kind}/{c.file}</div>
              <pre className="max-h-64 overflow-auto rounded bg-surface-raised p-2 text-xs">{c.code}</pre>
            </div>
          ))}
        </div>
      )}
      <div className="flex gap-2">
        {data.ok && <button type="button" className={primary} disabled={busy} onClick={onInstall}>
          {data.reinstall ? "Approve and update" : "Approve and install"}</button>}
        <button type="button" className={ghost} onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

export function PluginsPanel({ onChanged }) {
  const [list, setList] = useState([]);
  const [text, setText] = useState("");
  const [src, setSrc] = useState(null);
  const [preview, setPreview] = useState(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const load = () => fetchPlugins().then((r) => setList(r?.plugins || [])).catch(() => setList([]));
  useEffect(() => { load(); }, []);

  async function look() {
    const s = readSource(text);
    if (!s) { setNote("Paste the bundle's JSON or an https link to it."); return; }
    setBusy(true); setNote(""); setSrc(s);
    setPreview(await previewPlugin(s));
    setBusy(false);
  }
  async function install() {
    setBusy(true);
    const r = await installPlugin(src, preview.digest);
    setBusy(false);
    if (!r?.ok) { setPreview(r); return; }
    setPreview(null); setText("");
    setNote(`Installed ${r.name}.${r.restart_needed ? " Restart the assistant to start its hooks." : ""} Its skills are off until you turn them on.`);
    load(); onChanged?.();
  }
  async function remove(name) {
    const r = await uninstallPlugin(name);
    setNote(r?.ok ? `Removed ${name}.${r.restart_needed ? " Restart to unload its code." : ""}` : (r?.error || "Couldn't remove it."));
    load(); onChanged?.();
  }
  async function upload(e) {
    const f = e.target.files?.[0];
    if (f) setText(await f.text());
  }

  return (
    <div className="space-y-3">
      <p className="text-sm text-fg-subtle">
        A plugin bundles skills, connectors, MCP servers, tools and hooks in one file. You see
        everything it will add, and any code it runs, before it installs.
      </p>
      <textarea aria-label="Plugin bundle" rows={4} spellCheck={false} className={`${input} font-mono text-xs`}
                placeholder='Paste a plugin bundle ({"format": "namma-plugin/1", …}) or an https link to one'
                value={text} onChange={(e) => setText(e.target.value)} />
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={ghost} disabled={!text.trim() || busy} onClick={look}>Preview</button>
        <label className={`${ghost} cursor-pointer`}>Open a file
          <input type="file" accept=".json,application/json" className="hidden" onChange={upload} /></label>
        {note && <span role="status" className="text-xs text-fg-subtle">{note}</span>}
      </div>
      {preview && <PluginPreview data={preview} busy={busy} onInstall={install} onCancel={() => setPreview(null)} />}
      {list.length > 0 && (
        <ul className="rounded-xl border border-border divide-y divide-border" aria-label="Installed plugins">
          {list.map((p) => (
            <li key={p.name} className="flex flex-wrap items-center gap-2 px-3 py-2 text-sm">
              <span className="font-medium">{p.name}</span>
              <span className="text-xs text-fg-subtle">{p.version} · {p.signature?.status}</span>
              <span className="text-xs text-fg-subtle">{Object.entries(p.files || {}).filter(([, v]) => v.length)
                .map(([k, v]) => `${v.length} ${k.replace("_", " ")}`).join(", ")}</span>
              <button type="button" className="ml-auto text-xs underline text-fg-subtle hover:text-danger"
                      onClick={() => remove(p.name)}>Remove</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export default PluginsPanel;
