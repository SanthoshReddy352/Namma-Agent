// Sign-in pages (Phase 18): the provider URL only exists after a network call,
// and browsers block a window opened after an await — it no longer counts as the
// user's click. So reserve the window during the click, then point it at the URL.
//
//   const win = prepareSignIn();          // inside the click handler, before any await
//   const r = await connectConnector(…);
//   if (r.ok) opened = win.go(r.authorize_url); else win.cancel();
//
// go() returns false when the browser still refused; show a plain link then.
// In the desktop app the main process opens URLs in the system browser (and denies
// blank windows), so the bridge is used instead.
import { desktop } from "./desktop.js";

export function prepareSignIn() {
  const bridge = desktop()?.openExternal;
  if (bridge) {
    return { go: (url) => { bridge(url); return true; }, cancel() {} };
  }
  let reserved = null;
  try { reserved = window.open("", "_blank"); } catch { reserved = null; }
  return {
    go(url) {
      if (reserved && !reserved.closed) {
        try {
          reserved.opener = null;          // the provider page gets no handle on ours
          reserved.location.href = url;
          return true;
        } catch { /* fall through */ }
      }
      const w = window.open(url, "_blank");
      if (w) {
        try { w.opener = null; } catch { /* cross-origin already */ }
        return true;
      }
      return false;
    },
    cancel() {
      try { reserved?.close(); } catch { /* already gone */ }
    },
  };
}
