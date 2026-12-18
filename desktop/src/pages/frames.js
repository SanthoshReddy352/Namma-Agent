// Doom (26.4): capture each display and send the frames the change gate lets through.
"use strict";
(() => {
  const G = window.FrameGate;
  const bridge = window.nammaFrames;
  const streams = new Map();          // display id → state
  const opts = { hideOnCapture: false };  // 26.13: Windows before 10 2004
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function thumbOf(s) {
    s.tctx.drawImage(s.video, 0, 0, G.THUMB_W, G.THUMB_H);
    return G.greyThumb(s.tctx.getImageData(0, 0, G.THUMB_W, G.THUMB_H).data);
  }

  async function send(s, decision) {
    const vw = s.video.videoWidth;
    const vh = s.video.videoHeight;
    const size = G.fitSize(vw, vh);
    if (s.big.width !== size.width || s.big.height !== size.height) {
      s.big.width = size.width;
      s.big.height = size.height;
    }
    const t0 = performance.now();
    if (opts.hideOnCapture) {
      // Doom's windows would show as black boxes: hide them, let the stream catch up, draw, show.
      await bridge.hide(true);
      try {
        await sleep(G.HIDE_MS);
        s.bctx.drawImage(s.video, 0, 0, size.width, size.height);
      } finally {
        bridge.hide(false);
      }
    } else {
      s.bctx.drawImage(s.video, 0, 0, size.width, size.height);
    }
    const blob = await s.big.convertToBlob({ type: "image/jpeg", quality: G.JPEG_QUALITY });
    const bytes = new Uint8Array(await blob.arrayBuffer());
    const meta = G.frameMeta({ display: s.id, origin: s.origin, videoWidth: vw, videoHeight: vh,
      width: size.width, height: size.height, seq: 0, ts: Date.now(), settled: decision.settled,
      reason: decision.reason });
    meta.encode_ms = +(performance.now() - t0).toFixed(1);
    bridge.frame(meta, bytes);
  }

  async function tick(s) {
    if (s.busy || !s.video.videoWidth) return;
    s.busy = true;
    try {
      const first = thumbOf(s);
      if (s.gate.tick(first, Date.now()) === "skip") return;
      await sleep(G.SETTLE_MS);
      if (s.closed) return;
      const second = thumbOf(s);
      const decision = s.gate.settle(first, second, Date.now());
      if (decision.decision !== "send") return;
      await send(s, decision);
      s.gate.sent(second, Date.now());
    } catch (e) {
      bridge.log(`frame ${s.id}: ${e && e.message}`);
    } finally {
      s.busy = false;
    }
  }

  async function open(d) {
    if (streams.has(d.id)) return;
    await bridge.pick(d.id);
    let stream;
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: 15 }, audio: false });
    } catch (e) {
      bridge.log(`display ${d.id}: ${e && e.message}`);
      return;
    }
    const video = document.createElement("video");
    video.muted = true;
    video.srcObject = stream;
    await video.play();
    const thumb = new OffscreenCanvas(G.THUMB_W, G.THUMB_H);
    const tctx = thumb.getContext("2d", { willReadFrequently: true });
    tctx.imageSmoothingQuality = "high";
    const big = new OffscreenCanvas(1, 1);
    const bctx = big.getContext("2d");
    bctx.imageSmoothingQuality = "high";
    const s = { id: d.id, origin: d.origin, stream, video, tctx, big, bctx, gate: new G.Gate(), busy: false, closed: false };
    s.timer = setInterval(() => tick(s), G.TICK_MS);
    stream.getVideoTracks().forEach((t) => t.addEventListener("ended", () => close(d.id)));
    streams.set(d.id, s);
  }

  function close(id) {
    const s = streams.get(id);
    if (!s) return;
    s.closed = true;
    clearInterval(s.timer);
    s.stream.getTracks().forEach((t) => t.stop());
    s.video.srcObject = null;
    streams.delete(id);
  }

  bridge.onStart(async (displays, o) => {
    opts.hideOnCapture = !!(o && o.hideOnCapture);
    for (const d of displays || []) await open(d);    // one at a time: each asks the shell for its source
  });
  bridge.onNudge((reason) => { for (const s of streams.values()) s.gate.nudge(reason || "action"); });
  bridge.onStop(() => { for (const id of [...streams.keys()]) close(id); });
})();
