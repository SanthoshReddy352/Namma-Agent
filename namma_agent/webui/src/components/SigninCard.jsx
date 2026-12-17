// The ```signin card the Setup agent places in chat (Phase 18.12, connector_connect):
// "Sign in to <service>", the scopes in plain words, read/write toggles, and a live
// status that flips to Connected when the callback lands (a /ws connector event).

import { useContext, useEffect, useMemo, useRef, useState } from "react";
import { pollConnectorDevice, setConnectorCredential, updateConnector } from "../api.js";
import { ChatSendContext } from "../chatContexts.js";

const card = "rounded-xl border border-border bg-surface-raised";

export default function SigninCard({ source }) {
  const send = useContext(ChatSendContext);
  const spec = useMemo(() => { try { return JSON.parse(source); } catch { return null; } }, [source]);
  const [status, setStatus] = useState("waiting");     // waiting | connected | failed
  const [detail, setDetail] = useState("");
  const [toggles, setToggles] = useState({ read: spec?.read ?? true, write: spec?.write ?? false });
  const [key, setKey] = useState("");
  const timer = useRef(null);
  const told = useRef(false);

  useEffect(() => {
    if (!spec?.connector) return undefined;
    const on = (e) => {
      const d = e.detail || {};
      if (d.connector !== spec.connector) return;
      if (d.type === "connector_connected") { setStatus("connected"); setDetail(d.identity || d.account || ""); }
      if (d.type === "connector_failed") { setStatus("failed"); setDetail(d.error || ""); }
    };
    window.addEventListener("namma-connector", on);
    return () => window.removeEventListener("namma-connector", on);
  }, [spec?.connector]);

  useEffect(() => {
    if (spec?.mode !== "device" || !spec.flow_id) return undefined;
    let interval = spec.interval || 5;
    const tick = async () => {
      const r = await pollConnectorDevice(spec.connector, spec.flow_id);
      if (r?.status === "ok") { setStatus("connected"); setDetail(r.account?.identity || ""); return; }
      if (!r?.ok) { setStatus("failed"); setDetail(r?.error || ""); return; }
      if (r.status === "slow_down") interval += 5;
      timer.current = setTimeout(tick, interval * 1000);
    };
    timer.current = setTimeout(tick, interval * 1000);
    return () => clearTimeout(timer.current);
  }, [spec?.mode, spec?.flow_id, spec?.connector, spec?.interval]);

  // Tell the agent once, so it runs connector_test and reports the real result.
  useEffect(() => {
    if (told.current || status === "waiting") return;
    told.current = true;
    send?.(status === "connected"
      ? `[setup] signed in to ${spec.title}${detail ? ` as ${detail}` : ""}.`
      : `[setup] ${spec.title} sign-in failed: ${detail}`);
  }, [status]);  // eslint-disable-line react-hooks/exhaustive-deps

  if (!spec?.connector) return <div className="my-2 text-sm text-fg-subtle">(a sign-in card couldn't be shown)</div>;
  const flip = async (k, v) => { setToggles((t) => ({ ...t, [k]: v })); await updateConnector(spec.connector, { [k]: v }); };
  return (
    <div className={`${card} my-3 p-4 not-prose space-y-2`} role="group" aria-label={`Sign in to ${spec.title}`}>
      <div className="text-xs uppercase tracking-wide text-brand font-semibold">Connect {spec.title}</div>
      {spec.scopes?.length > 0 && (
        <div className="text-sm text-fg-soft">It will be able to: {spec.scopes.join(", ")}.</div>
      )}
      {status === "connected" ? (
        <div role="status" className="text-sm text-success font-medium">✓ Connected{detail ? ` as ${detail}` : ""}</div>
      ) : status === "failed" ? (
        <div role="alert" className="text-sm text-danger">Sign-in failed{detail ? `: ${detail}` : ""}</div>
      ) : spec.mode === "redirect" ? (
        <a href={spec.authorize_url} target="_blank" rel="noreferrer noopener"
           className="inline-block px-3 py-1.5 rounded-lg bg-brand text-white text-sm font-medium no-underline hover:bg-brand-deep">
          Sign in to {spec.title}</a>
      ) : spec.mode === "device" ? (
        <p className="text-sm">Open <a className="text-brand hover:underline" target="_blank" rel="noreferrer noopener"
             href={spec.verification_uri_complete || spec.verification_uri}>{spec.verification_uri}</a> and enter{" "}
          <code className="text-base font-semibold tracking-widest">{spec.user_code}</code>. This card updates when you approve.</p>
      ) : spec.mode === "secret" ? (
        <form className="flex gap-2" onSubmit={async (e) => {
          e.preventDefault();
          const r = await setConnectorCredential(spec.connector, key, spec.label || "");
          setKey("");
          if (r?.ok) { setStatus("connected"); setDetail(r.account?.identity || ""); }
          else { setStatus("failed"); setDetail(r?.error || ""); }
        }}>
          <input type="password" aria-label={`${spec.title} key`} autoComplete="new-password" value={key}
                 onChange={(e) => setKey(e.target.value)}
                 className="flex-1 rounded-lg border border-border bg-bg px-3 py-1.5 text-sm" />
          <button type="submit" disabled={!key} className="px-3 py-1.5 rounded-lg bg-brand text-white text-sm disabled:opacity-40">Save</button>
        </form>
      ) : null}
      <div className="flex gap-4 text-xs text-fg-soft">
        <label className="inline-flex items-center gap-1.5"><input type="checkbox" role="switch" aria-label="Read"
          checked={toggles.read} onChange={(e) => flip("read", e.target.checked)} /> Read</label>
        <label className="inline-flex items-center gap-1.5"><input type="checkbox" role="switch" aria-label="Write"
          checked={toggles.write} onChange={(e) => flip("write", e.target.checked)} /> Write (each change still asks)</label>
      </div>
      <div className="text-xs text-fg-subtle">The sign-in is stored in the encrypted vault; the assistant never sees it.</div>
    </div>
  );
}
