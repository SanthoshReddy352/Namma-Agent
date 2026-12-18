// namma:// deep links → an in-app action. Pure functions (unit-tested).
//
//   namma://                      → just show the window
//   namma://new  | namma://chat/new → start a new chat
//   namma://settings/notifications → /settings/notifications
//   namma://projects/<id>, namma://learning/<id>, namma://memory, namma://projects
//   namma://pair?url=<agent>&code=<code> → the connect page, pre-filled (Phase 8)
//   namma://doom                  → open Doom's panel (Phase 26.1); it never starts acting by itself
//
// Anything else is ignored: a link from a web page must never be able to steer
// the app somewhere unexpected, so only these routes and a strict charset pass.
"use strict";

const PROTOCOL = "namma";
const ROUTES = /^\/(?:$|projects(?:\/[\w.-]+)?$|learning(?:\/[\w.-]+)?$|memory$|tasks$|settings(?:\/[a-z-]+)?$)/;

function parseDeepLink(raw) {
  if (typeof raw !== "string" || !raw.toLowerCase().startsWith(`${PROTOCOL}:`)) return null;
  if (raw.includes("..") || raw.length > 512) return null;
  let url;
  try { url = new URL(raw); } catch { return null; }
  // namma://settings/x parses with host "settings" and path "/x".
  const route = `/${[url.hostname, url.pathname.replace(/^\/+/, "")].filter(Boolean).join("/")}`
    .replace(/\/+$/, "") || "/";
  if (route.includes("..")) return null;
  if (route === "/pair") {
    // Only http(s) agent addresses and a code-shaped value are passed on.
    const target = url.searchParams.get("url") || "";
    const code = (url.searchParams.get("code") || "").replace(/[^A-Za-z0-9-]/g, "").slice(0, 12);
    if (!/^https?:\/\/[^\s"'<>]+$/i.test(target) || !code) return null;
    return { type: "pair", url: target, code };
  }
  if (route === "/") return { type: "show" };
  if (route === "/new" || route === "/chat/new") return { type: "new-chat" };
  if (route === "/doom") return url.search || url.hash ? null : { type: "doom" };
  if (ROUTES.test(route)) return { type: "navigate", route };
  return null;
}

// The deep link inside a process argv (Windows passes it as an argument to the
// second instance / a cold start), if any.
function findDeepLink(argv) {
  return (argv || []).find((a) => typeof a === "string" && a.toLowerCase().startsWith(`${PROTOCOL}://`)) || null;
}

// Notification actions use the same allowlist; only in-app routes.
function safeRoute(route) {
  if (typeof route !== "string" || !route.startsWith("/") || route.includes("..")) return null;
  const clean = route.split(/[?#]/)[0].replace(/\/+$/, "") || "/";
  return clean === "/" || ROUTES.test(clean) ? clean : null;
}

module.exports = { PROTOCOL, parseDeepLink, findDeepLink, safeRoute };
