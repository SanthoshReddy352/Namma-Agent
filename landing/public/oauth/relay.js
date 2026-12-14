// OAuth redirect relay for self-hosted Namma Agent installs (Phase 18.4b).
//
// Providers like Google can't pre-register every user's own server address, so a
// self-hosted agent asks them to redirect here instead. The agent puts its own
// callback URL inside the signed `state` (<nonce>.<base64url callback>.<mac>); this
// page reads it and forwards `code` + `state` there. It runs entirely in the
// browser: nothing is sent to or stored by the relay's host.
//
// The code is useless on its own: redeeming it needs the PKCE verifier, which never
// leaves the user's agent, and the agent checks the state's signature (a changed
// address is refused there).

const CALLBACK_PATH = /^\/api\/oauth\/[a-z0-9_-]+\/callback$/;
// Phase 25.5: the Android app in on-device mode takes the code itself at namma://oauth/<connector>.
const APP_PATH = /^\/[a-z0-9_-]+$/;

function b64urlDecode(s) {
  const pad = "=".repeat((4 - (s.length % 4)) % 4);
  const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/") + pad);
  return decodeURIComponent(Array.from(bin, (c) => "%" + c.charCodeAt(0).toString(16).padStart(2, "0")).join(""));
}

// `search` is location.search. Returns { url } to forward to, or { error } to show.
export function relayTarget(search) {
  const q = new URLSearchParams(search || "");
  const state = q.get("state") || "";
  const parts = state.split(".");
  if (parts.length !== 3 || !parts[0] || !parts[2]) {
    return { error: "This sign-in link is incomplete. Start the sign-in again from your assistant." };
  }
  let target;
  try {
    target = new URL(b64urlDecode(parts[1]));
  } catch {
    return { error: "This sign-in link was altered. Start the sign-in again from your assistant." };
  }
  const loopback = ["127.0.0.1", "localhost", "[::1]"].includes(target.hostname);
  const app = target.protocol === "namma:" && target.host === "oauth" && APP_PATH.test(target.pathname);
  if (!app && (!(target.protocol === "https:" || (target.protocol === "http:" && loopback))
      || target.username || target.password || target.search || target.hash
      || !CALLBACK_PATH.test(target.pathname)) || (app && (target.username || target.password || target.search || target.hash))) {
    return { error: "This sign-in link doesn't point to an assistant. Start the sign-in again from your assistant." };
  }
  const out = new URLSearchParams();
  for (const k of ["code", "state", "error", "error_description"]) {
    if (q.get(k)) out.set(k, q.get(k));
  }
  if (!out.get("code") && !out.get("error")) {
    return { error: "The service didn't send a sign-in code. Start the sign-in again from your assistant." };
  }
  if (app) return { url: `namma://oauth${target.pathname}?${out.toString()}`, host: "the app on this phone" };
  return { url: `${target.origin}${target.pathname}?${out.toString()}`, host: target.host };
}
