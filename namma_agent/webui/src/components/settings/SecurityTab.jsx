// Settings → SecurityTab (split out of Settings.jsx, Phase 9 W1).

import { useEffect, useState } from "react";
import { deleteVaultSecret, fetchDoomDestination, fetchDoomSettings, fetchSecurityOverview, fetchUndo, migrateSecrets, runUndo, saveDoomConsent, setVaultSecret } from "../../api.js";
import { CollapsibleSection, Section } from "./shared.jsx";
import DecisionWhy, { decisionHeadline } from "../DecisionWhy.jsx";
import { destinationLabel } from "../../doom.js";

// ── Security tab (Phase 1e) — the whole trust model on one screen ──
export const SecChip = ({ tone = "gray", children }) => {
  const tones = {
    green: "bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300",
    amber: "bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300",
    red: "bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300",
    gray: "bg-surface-hover text-fg-subtle",
  };
  return <span className={`inline-block px-1.5 py-0.5 rounded text-2xs font-medium ${tones[tone]}`}>{children}</span>;
};

export const SecCard = ({ children }) => (
  <div className="rounded-xl border border-border divide-y divide-border overflow-hidden">{children}</div>
);

export const SecEmpty = ({ children }) => (
  <div className="px-3.5 py-3 text-sm text-fg-subtle">{children}</div>
);

export function SecurityTab() {
  const [data, setData] = useState(null);
  const [migrating, setMigrating] = useState(false);
  const [migrateNote, setMigrateNote] = useState("");

  const refresh = () => fetchSecurityOverview().then((d) => d && d.ok && setData(d));
  useEffect(() => { refresh(); }, []);

  if (!data) return <div className="text-sm text-fg-subtle">Loading…</div>;

  const q = data.quarantine || {};
  const quarantineCount = (q.memory?.length || 0) + (q.documents?.length || 0) + (q.web?.length || 0);
  const sandbox = data.sandbox || {};
  const urlguard = data.urlguard || {};
  const shellBackend = data.shell_backend || {};
  const trustTone = { owner: "green", trusted: "amber", untrusted: "red" };

  async function migrate() {
    setMigrating(true); setMigrateNote("");
    const r = await migrateSecrets(false);
    setMigrateNote(r?.migrated?.length
      ? `Moved ${r.migrated.length} secret(s) into the ${r.backend} vault.`
      : (r?.error || "Nothing to migrate — no secret-looking entries in .env."));
    setMigrating(false);
    refresh();
  }

  const fmtTime = (iso) => (iso || "").replace("T", " ").slice(0, 16);

  return (
    <>
      <Section title="How trust works here"
               hint="Plain language, no fine print — this is the model everything below enforces.">
        <div className="text-sm leading-relaxed text-fg-soft space-y-1.5">
          <p>• Messages are trusted by <b>where they come from</b>. Your own channels run at full capability; messages from an <b>untrusted</b> channel can't run destructive tools, are marked as data (not instructions) to the AI, and can't write memory — attempts are quarantined below.</p>
          <p>• Everything the AI fetches from the web is <b>screened for prompt injection</b>; suspicious pages are delivered wrapped in a warning, never silently.</p>
          <p>• Shell commands run inside an <b>OS sandbox</b> with resource caps, and destructive tools always need your approval (declines are recorded).</p>
          <p>• Tokens and API keys live in the <b>OS vault</b>, and known secret values are masked everywhere the AI (or the log) could repeat them.</p>
          <p>• When the AI fetches a URL, it <b>can't reach into private networks</b> — your router, your NAS, or the cloud metadata service that hands out server credentials.</p>
        </div>
      </Section>

      <Section title="Per-channel trust" hint="Change levels in Settings → Messaging.">
        <SecCard>
          {Object.entries(data.trust || {}).map(([ch, lvl]) => (
            <div key={ch} className="px-3.5 py-2 flex items-center gap-3">
              <span className="text-sm capitalize text-fg">{ch}</span>
              <span className="ml-auto"><SecChip tone={trustTone[lvl] || "gray"}>{lvl}</SecChip></span>
            </div>
          ))}
        </SecCard>
      </Section>

      <Section title="Shell sandbox">
        <SecCard>
          <div className="px-3.5 py-2.5 flex items-center gap-2.5">
            <span className={`h-2.5 w-2.5 rounded-full shrink-0 ${sandbox.active ? "bg-emerald-500" : sandbox.enabled ? "bg-amber-400" : "bg-border"}`} />
            <span className="text-sm text-fg">
              {sandbox.enabled
                ? (sandbox.active === false ? "Enabled, but the OS refused — running uncapped" : "Enabled")
                : "Disabled in config"}
            </span>
            <span className="ml-auto text-xs text-fg-subtle">
              {sandbox.mechanism === "job-object" ? "Windows Job Object" : "POSIX rlimits"}
              {sandbox.memory_mb ? ` · ${(sandbox.memory_mb / 1024).toFixed(0)} GB cap` : ""}
              {sandbox.max_processes ? ` · ${sandbox.max_processes} procs` : ""}
            </span>
          </div>
          <div className="px-3.5 py-2.5 flex items-center gap-2.5">
            <span className={`h-2.5 w-2.5 rounded-full shrink-0 ${shellBackend.backend === "local" ? "bg-border" : shellBackend.state === "running" || shellBackend.backend === "ssh" ? "bg-emerald-500" : "bg-amber-400"}`} />
            <span className="text-sm text-fg">
              {shellBackend.backend === "docker"
                ? `Runs in a container (${shellBackend.container}${shellBackend.state ? ` · ${shellBackend.state}` : ""})`
                : shellBackend.backend === "ssh"
                  ? `Runs on ${shellBackend.host}`
                  : "Runs on this machine"}
            </span>
            <span className="ml-auto text-xs text-fg-subtle text-right">
              {shellBackend.caps || shellBackend.detail}
            </span>
          </div>
        </SecCard>
        {shellBackend.backend !== "local" && (
          <div className="text-xs text-fg-subtle leading-relaxed">
            The resource caps above bound the local {shellBackend.backend} client, not the
            work itself — {shellBackend.backend === "docker"
              ? "the container's own limits do that."
              : "the remote host's own limits do that."}
          </div>
        )}
      </Section>

      <Section title="Web fetch guard"
               hint="Stops a fetched URL reaching your private network — the confused-deputy case (an untrusted sender asking the AI to read an internal address).">
        <SecCard>
          <div className="px-3.5 py-2.5 flex items-center gap-2.5">
            <span className={`h-2.5 w-2.5 rounded-full shrink-0 ${urlguard.enabled ? "bg-emerald-500" : "bg-amber-400"}`} />
            <span className="text-sm text-fg">
              {urlguard.enabled
                ? "Private, loopback and cloud-metadata addresses are blocked"
                : "Off — private addresses are reachable (allow_private_urls is on)"}
            </span>
            <span className="ml-auto text-xs text-fg-subtle">
              {(urlguard.schemes || []).join("/") || "http/https"} only · redirects checked
            </span>
          </div>
        </SecCard>
      </Section>

      {((data.extensions?.hooks?.count || 0) > 0
        || (data.extensions?.user_tools || []).length > 0
        || (data.extensions?.hooks?.errors || []).length > 0) && (
        <Section title="Your extensions"
                 hint="Code you added yourself, running in-process with the assistant. Listed here because it should never be invisible — even though you put it there.">
          <SecCard>
            {(data.extensions?.user_tools || []).map((n) => (
              <div key={n} className="px-3.5 py-2 flex items-center gap-3">
                <span className="text-sm font-mono text-fg">{n}</span>
                <span className="ml-auto"><SecChip tone="amber">custom tool</SecChip></span>
              </div>
            ))}
            {(data.extensions?.hooks?.hooks || []).map((h) => (
              <div key={h.name} className="px-3.5 py-2 flex items-center gap-3">
                <span className="text-sm font-mono text-fg">{h.name}</span>
                <span className="text-xs text-fg-subtle">{h.events.join(", ")}</span>
                <span className="ml-auto"><SecChip tone="amber">hook</SecChip></span>
              </div>
            ))}
            {(data.extensions?.hooks?.errors || []).map((e) => (
              <div key={e.name} className="px-3.5 py-2 flex items-center gap-3">
                <span className="text-sm font-mono text-fg">{e.name}</span>
                <span className="text-xs text-warning truncate">{e.error}</span>
                <span className="ml-auto"><SecChip tone="red">failed to load</SecChip></span>
              </div>
            ))}
          </SecCard>
        </Section>
      )}

      <Section title="Secrets vault"
               hint="Names only — values never leave the OS store. Known secret values are masked in tool output and logs.">
        <SecCard>
          <div className="px-3.5 py-2 flex items-center gap-3">
            <span className="text-sm text-fg">Backend</span>
            <span className="ml-auto"><SecChip tone="green">{data.secrets?.backend}</SecChip></span>
          </div>
          {(data.secrets?.names || []).map((n) => (
            <SecretRow key={n} name={n} onChanged={refresh} />
          ))}
          {!(data.secrets?.names || []).length && <SecEmpty>The vault is empty.</SecEmpty>}
        </SecCard>
        <AddSecret onSaved={refresh} />
        <div className="flex items-center gap-3">
          <button onClick={migrate} disabled={migrating}
                  className="px-3 py-1.5 rounded-lg border border-border hover:bg-surface-hover disabled:opacity-40 text-sm">
            {migrating ? "Moving…" : "Move .env tokens into the vault"}
          </button>
          {migrateNote && <span className="text-xs text-fg-subtle">{migrateNote}</span>}
        </div>
      </Section>

      <DoomPrivacy />

      <Section title={`Quarantine log${quarantineCount ? ` (${quarantineCount})` : ""}`}
               hint="Content that was caught and held: memory writes from unverified senders, injection-flagged documents, and suspicious web pages.">
        <SecCard>
          {(q.memory || []).map((m) => (
            <div key={m.id} className="px-3.5 py-2.5 space-y-1">
              <div className="flex items-center gap-2">
                <SecChip tone={m.status === "untrusted" ? "red" : "amber"}>
                  {m.status === "untrusted" ? "untrusted sender" : "injection-flagged"}
                </SecChip>
                <span className="text-xs text-fg-subtle">memory · {fmtTime(m.at)}</span>
              </div>
              <div className="text-sm text-fg-soft">{m.text}</div>
            </div>
          ))}
          {(q.documents || []).map((d) => (
            <div key={d.id} className="px-3.5 py-2.5 space-y-1">
              <div className="flex items-center gap-2">
                <SecChip tone="amber">flagged document</SecChip>
                <span className="text-xs text-fg-subtle">
                  {d.project ? `project “${d.project}” · ` : ""}{fmtTime(d.at)}
                </span>
              </div>
              <div className="text-sm text-fg-soft">{d.name}</div>
              {(d.reasons || []).length > 0 &&
                <div className="text-xs text-fg-subtle">{d.reasons.join(" · ")}</div>}
            </div>
          ))}
          {(q.web || []).map((w, i) => (
            <div key={i} className="px-3.5 py-2.5 space-y-1">
              <div className="flex items-center gap-2">
                <SecChip tone="amber">suspicious web page</SecChip>
                <span className="text-xs text-fg-subtle">{w.tool} · {fmtTime(w.at)}</span>
              </div>
              <div className="text-sm text-fg-soft">{w.summary}</div>
            </div>
          ))}
          {!quarantineCount && <SecEmpty>Nothing in quarantine — no attacks caught yet.</SecEmpty>}
        </SecCard>
      </Section>

      <CollapsibleSection
        title={`Recent tool activity (audit trail)${data.audit?.length ? ` — ${data.audit.length}` : ""}`}
        hint="The newest 50 tool runs, including destructive actions you approved or declined.">
        <UndoList />
        <SecCard>
          {(data.audit || []).slice(0, 50).map((a) => <AuditRow key={a.id} a={a} fmtTime={fmtTime} />)}
          {!(data.audit || []).length && <SecEmpty>No tool activity recorded yet.</SecEmpty>}
        </SecCard>
      </CollapsibleSection>
    </>
  );
}

// Phase 23.6: actions in the audit trail whose undo window is still open.
// 26.10: what Doom sends and keeps, and the providers allowed to get pictures of the screen.
export function DoomPrivacy() {
  const [st, setSt] = useState(null);
  const [dest, setDest] = useState(null);
  useEffect(() => {
    fetchDoomSettings().then(setSt).catch(() => {});
    fetchDoomDestination().then(setDest).catch(() => {});
  }, []);
  const allowed = Object.entries(st?.consent || {});
  async function forget(key) {
    const r = await saveDoomConsent(key, false).catch(() => null);
    if (r?.ok) setSt((cur) => ({ ...cur, consent: r.consent || {} }));
  }
  return (
    <Section title="Doom and your screen" hint="What Doom sends and what it keeps.">
      <ul className="list-disc pl-5 space-y-1 text-sm text-fg-soft">
        <li>While a Doom run is going, pictures of your screen go to one place only: the model you chose
          {dest ? <> (now <span className="font-medium text-fg">{destinationLabel(dest)}</span>)</> : null}.
          {" "}Never to a fallback provider. A model on this PC (Ollama, LM Studio) keeps them here.</li>
        <li>Each provider is asked about once, the first time Doom would send it a picture.</li>
        <li>Pictures and your voice stay in memory and are dropped when each run ends. Nothing is written to
          disk: not the pictures, not the recordings (Windows dictation reads them from memory).</li>
        <li>What is kept is text: the chat, and an audit row per action (the app, the control, the action and a
          fingerprint of the picture, never the picture). What was on the screen isn't saved for later chats.</li>
        <li>Private mode (Settings → Behavior → Doom) sends only the window Doom works in.</li>
        <li>With a hosted agent, the desktop app's hands act on your PC and send a picture only when the agent
          asks to look. It passes through your server's memory on its way to the model, and is never saved there.</li>
      </ul>
      <div className="text-xs text-fg-subtle">Allowed to get pictures of your screen:</div>
      {allowed.length ? (
        <ul className="space-y-1">
          {allowed.map(([key, when]) => (
            <li key={key} className="flex items-center gap-2 text-sm">
              <span className="font-mono text-xs">{key}</span>
              <span className="text-fg-subtle text-xs">since {String(when)}</span>
              <button type="button" className="ml-auto text-xs underline" onClick={() => forget(key)}>Forget</button>
            </li>
          ))}
        </ul>
      ) : <div className="text-sm text-fg-soft">None yet.</div>}
    </Section>
  );
}

function UndoList() {
  const [items, setItems] = useState([]);
  const [msg, setMsg] = useState("");
  const load = () => fetchUndo().then((r) => setItems(r?.actions || [])).catch(() => null);
  useEffect(() => { load(); }, []);
  if (!items.length && !msg) return null;
  return (
    <div className="mb-2 space-y-1.5" aria-label="Actions you can undo">
      {items.map((u) => (
        <div key={u.id} className="flex items-center justify-between gap-3 rounded-lg border border-border px-3 py-1.5 text-sm">
          <span className="min-w-0 truncate">{u.label}</span>
          <button type="button" className="shrink-0 rounded-md border border-border px-2 py-0.5 text-xs hover:bg-surface-hover"
                  onClick={async () => { const r = await runUndo(u.id).catch(() => null); setMsg(r?.message || r?.error || ""); load(); }}>
            Undo
          </button>
        </div>
      ))}
      {msg && <div className="text-xs text-fg-subtle">{msg}</div>}
    </div>
  );
}

// One audit row; with a gate decision (Phase 17.7) it opens to the "why".
function AuditRow({ a, fmtTime }) {
  const [open, setOpen] = useState(false);
  const d = a.decision;
  const tone = !d ? (a.ok ? "amber" : "red")
    : d.outcome === "block" ? "red" : d.outcome === "ask" ? (a.ok ? "amber" : "red") : "green";
  return (
    <div className="px-3.5 py-2">
      <div className="flex items-center gap-2.5">
        <span className={`h-2 w-2 rounded-full shrink-0 ${a.ok ? "bg-emerald-500" : "bg-red-400"}`} />
        <span className="text-sm font-mono text-fg">{a.tool}</span>
        {d ? <SecChip tone={tone}>{decisionHeadline(d)}</SecChip>
          : a.destructive && <SecChip tone={a.ok ? "amber" : "red"}>{a.ok ? "approved" : "declined"}</SecChip>}
        {d && (
          <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
                  className="text-xs text-fg-subtle hover:text-fg underline">{open ? "Hide" : "Why?"}</button>
        )}
        <span className="ml-auto text-xs text-fg-subtle shrink-0">{fmtTime(a.at)}</span>
      </div>
      {open && d && <div className="mt-1.5 ml-4"><DecisionWhy decision={d} /></div>}
    </div>
  );
}

// Add any secret by name (owner request 2026-11-27): an MCP server's token, an
// API key the setup flow doesn't know yet. The value goes straight to the
// vault and the live environment; it's never shown again.
export function AddSecret({ onSaved }) {
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState(null);
  const clean = name.trim().toUpperCase().replace(/[\s-]+/g, "_");
  async function save(e) {
    e.preventDefault();
    setBusy(true); setNote(null);
    const r = await setVaultSecret(clean, value);
    setBusy(false);
    if (r?.ok) { setNote({ ok: true, text: `Saved ${r.saved} to the vault.` }); setName(""); setValue(""); onSaved?.(); }
    else setNote({ ok: false, text: r?.error || "Couldn't save the secret." });
  }
  return (
    <form onSubmit={save} className="rounded-xl border border-border p-3 space-y-2" aria-label="Add a secret">
      <div className="text-sm font-medium text-fg">Add a secret</div>
      <div className="flex flex-wrap gap-2">
        <input aria-label="Secret name" value={name} onChange={(e) => setName(e.target.value)} placeholder="NAME, e.g. CONTEXT7_API_KEY"
               autoComplete="off" spellCheck={false}
               className="flex-1 min-w-[12rem] rounded-lg border border-border bg-bg px-3 py-1.5 text-sm font-mono outline-none focus:border-brand" />
        <input aria-label="Secret value" type={show ? "text" : "password"} value={value} onChange={(e) => setValue(e.target.value)}
               placeholder="value (never shown again)" autoComplete="new-password" spellCheck={false}
               className="flex-[2] min-w-[14rem] rounded-lg border border-border bg-bg px-3 py-1.5 text-sm font-mono outline-none focus:border-brand" />
        <button type="button" onClick={() => setShow((v) => !v)} className="px-3 py-1.5 rounded-lg border border-border text-sm hover:bg-surface-hover">{show ? "Hide" : "Show"}</button>
        <button type="submit" disabled={busy || !clean || !value.trim()}
                className="px-3 py-1.5 rounded-lg bg-brand text-white text-sm hover:bg-brand-deep disabled:opacity-40">{busy ? "Saving…" : "Save"}</button>
      </div>
      {clean && clean !== name.trim() && <div className="text-xs text-fg-subtle">Saved as <code>{clean}</code></div>}
      <div className="text-xs text-fg-subtle">Use the variable name the integration expects. An MCP server can then refer to it as <code>{"${NAME}"}</code>.</div>
      {note && <div role="status" className={`text-xs ${note.ok ? "text-success" : "text-danger"}`}>{note.text}</div>}
    </form>
  );
}

// One vault entry: replace its value, or delete it (asks first).
export function SecretRow({ name, onChanged }) {
  const [mode, setMode] = useState("idle");      // idle | replace | confirm
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  async function replace(e) {
    e.preventDefault();
    setBusy(true);
    const r = await setVaultSecret(name, value);
    setBusy(false);
    if (r?.ok) { setMode("idle"); setValue(""); onChanged?.(); }
  }
  async function remove() {
    setBusy(true);
    await deleteVaultSecret(name);
    setBusy(false); setMode("idle"); onChanged?.();
  }
  return (
    <div className="px-3.5 py-2 text-sm" data-secret={name}>
      <div className="flex items-center gap-2">
        <span className="font-mono text-fg-soft truncate flex-1">{name}</span>
        {mode === "idle" && (
          <>
            <button type="button" onClick={() => setMode("replace")} className="text-xs text-fg-subtle hover:text-fg underline">Replace</button>
            <button type="button" onClick={() => setMode("confirm")} className="text-xs text-fg-subtle hover:text-danger underline">Delete</button>
          </>
        )}
        {mode === "confirm" && (
          <>
            <span className="text-xs text-danger">Delete {name}? This can't be undone.</span>
            <button type="button" onClick={() => setMode("idle")} className="text-xs px-2 py-0.5 rounded border border-border">Cancel</button>
            <button type="button" onClick={remove} disabled={busy} className="text-xs px-2 py-0.5 rounded bg-danger text-white disabled:opacity-50">Delete</button>
          </>
        )}
      </div>
      {mode === "replace" && (
        <form onSubmit={replace} className="mt-1.5 flex gap-2">
          <input aria-label={`New value for ${name}`} type="password" value={value} onChange={(e) => setValue(e.target.value)}
                 autoFocus autoComplete="new-password" placeholder="new value"
                 className="flex-1 rounded-lg border border-border bg-bg px-3 py-1 text-sm font-mono outline-none focus:border-brand" />
          <button type="button" onClick={() => { setMode("idle"); setValue(""); }} className="px-2.5 py-1 rounded-lg border border-border text-xs">Cancel</button>
          <button type="submit" disabled={busy || !value.trim()} className="px-2.5 py-1 rounded-lg bg-brand text-white text-xs disabled:opacity-40">Save</button>
        </form>
      )}
    </div>
  );
}
