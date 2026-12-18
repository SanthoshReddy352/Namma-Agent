// Doom (26.4): when a screen frame is worth sending. Pure, so it is tested in Node and also runs
// in the hidden capture page (frames.html, next to it, loads it with a <script> tag: no require there).
//
// Each display is sampled at most MAX_FPS times a second as a 64×36 greyscale thumbnail. A frame
// is a *candidate* when the picture changed (mean absolute difference ≥ CHANGE_MAD, or one area
// moved ≥ CHANGE_PIXEL), when an action just ran or the backend asked (always send the next
// settled frame), or every HEARTBEAT_MS. A candidate is sent once it has *settled*: a second
// thumbnail SETTLE_MS later matches (a menu still opening isn't what the model should see). A
// screen that never settles (a video) is sent anyway after MAX_UNSETTLED_MS, marked unsettled.
// The backend's screen_feed.py has the same rules for its fallback grab.
(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.FrameGate = api;
}(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const THUMB_W = 64;
  const THUMB_H = 36;
  const MAX_FPS = 4;
  const TICK_MS = Math.round(1000 / MAX_FPS);
  const HEARTBEAT_MS = 3000;
  const SETTLE_MS = 120;
  const MAX_UNSETTLED_MS = 1500;
  const CHANGE_MAD = 1.5;
  const CHANGE_PIXEL = 40;
  const SETTLE_MAD = 1.0;
  const MAX_EDGE = 1366;
  const JPEG_QUALITY = 0.7;
  // 26.13: Windows before 10 2004 — Doom's windows hide this long before a picture is drawn (two
  // frames of the 15 fps stream), so the picture shows what is under them.
  const HIDE_MS = 140;

  /** Greyscale bytes from RGBA pixels (a 64×36 canvas's getImageData().data). */
  function greyThumb(rgba) {
    const n = Math.floor(rgba.length / 4);
    const out = new Uint8Array(n);
    for (let i = 0; i < n; i++) {
      const j = i * 4;
      out[i] = Math.round(0.299 * rgba[j] + 0.587 * rgba[j + 1] + 0.114 * rgba[j + 2]);
    }
    return out;
  }

  function diff(a, b) {
    if (!a || !b || a.length !== b.length || !a.length) return { mad: 255, max: 255 };
    let sum = 0;
    let max = 0;
    for (let i = 0; i < a.length; i++) {
      const d = Math.abs(a[i] - b[i]);
      sum += d;
      if (d > max) max = d;
    }
    return { mad: sum / a.length, max };
  }

  const changed = (a, b) => { const d = diff(a, b); return d.mad >= CHANGE_MAD || d.max >= CHANGE_PIXEL; };
  const settled = (a, b) => { const d = diff(a, b); return d.mad <= SETTLE_MAD && d.max < CHANGE_PIXEL; };

  /** The picture size for a frame: long edge at most maxEdge, never enlarged. */
  function fitSize(w, h, maxEdge = MAX_EDGE) {
    const scale = Math.min(1, maxEdge / Math.max(w, h));
    return { width: Math.max(1, Math.round(w * scale)), height: Math.max(1, Math.round(h * scale)), scale };
  }

  /**
   * One display's gate. tick() each TICK_MS with a fresh thumbnail: "skip" or "check" (take
   * another thumbnail SETTLE_MS later and call settle()). settle() says "send" or "wait".
   * Call sent() once the frame went out.
   */
  class Gate {
    constructor() {
      this.lastSent = null;        // thumbnail of the last frame sent
      this.lastSentAt = 0;
      this.pending = "";           // why the next settled frame must go: "first" | "action" | "want"
      this.candidateSince = 0;
      this.reason = "";
    }

    /** An action just ran, or the backend asked for a frame: send the next settled one. */
    nudge(reason = "action") { this.pending = reason; }

    tick(thumb, now) {
      if (!this.lastSent && !this.pending) this.pending = "first";
      let reason = this.pending;
      if (!reason && changed(this.lastSent, thumb)) reason = "change";
      if (!reason && now - this.lastSentAt >= HEARTBEAT_MS) reason = "heartbeat";
      if (!reason) { this.candidateSince = 0; return "skip"; }
      if (!this.candidateSince) this.candidateSince = now;
      this.reason = reason;
      return "check";
    }

    settle(first, second, now) {
      if (settled(first, second)) return { decision: "send", settled: true, reason: this.reason };
      if (this.candidateSince && now - this.candidateSince >= MAX_UNSETTLED_MS) {
        return { decision: "send", settled: false, reason: this.reason };
      }
      return { decision: "wait", settled: false, reason: this.reason };
    }

    sent(thumb, now) {
      this.lastSent = thumb;
      this.lastSentAt = now;
      this.pending = "";
      this.candidateSince = 0;
      this.reason = "";
    }
  }

  /**
   * What the backend needs to map a picture point back to the screen. origin_* = the display's
   * top-left in physical virtual-desktop pixels; scale = picture px per physical px.
   */
  function frameMeta({ display, origin, videoWidth, videoHeight, width, height, seq, ts, settled: ok, reason }) {
    return {
      display_id: String(display), origin_x: Math.round(origin.x), origin_y: Math.round(origin.y),
      scale: +(width / Math.max(1, videoWidth)).toFixed(6), width, height,
      physical_width: videoWidth, physical_height: videoHeight,
      seq, ts, settled: !!ok, reason: String(reason || ""),
    };
  }

  return {
    THUMB_W, THUMB_H, MAX_FPS, TICK_MS, HIDE_MS, HEARTBEAT_MS, SETTLE_MS, MAX_UNSETTLED_MS, CHANGE_MAD,
    CHANGE_PIXEL, SETTLE_MAD, MAX_EDGE, JPEG_QUALITY, greyThumb, diff, changed, settled, fitSize,
    Gate, frameMeta,
  };
}));
