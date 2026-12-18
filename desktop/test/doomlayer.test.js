// Phase 26.3: Doom's on-screen layer — windows per display, physical → DIP conversion, routing.
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const L = require("../src/doomlayer");
const { FORWARDED } = require("../src/bus");

// A fake Windows `screen`: each display has a physical origin and a scale; DIP bounds are what
// Electron reports. screenToDipPoint maps a physical point on a display into its DIP bounds.
function fakeScreen(displays) {
  const toDip = (p) => {
    const d = displays.find((x) => p.x >= x.phys.x && p.x < x.phys.x + x.bounds.width * x.scaleFactor
      && p.y >= x.phys.y && p.y < x.phys.y + x.bounds.height * x.scaleFactor) || displays[0];
    return { x: d.bounds.x + (p.x - d.phys.x) / d.scaleFactor, y: d.bounds.y + (p.y - d.phys.y) / d.scaleFactor };
  };
  return { displays, toDip };
}
const disp = (id, phys, bounds, scaleFactor) => ({ id, phys, bounds, scaleFactor });

test("layer window: click-through-ready, never focusable, no taskbar, transparent, sandboxed", () => {
  const o = L.layerWindowOptions({ preload: "p.js", title: "Juno — on-screen layer", bounds: { x: -1536, y: 0, width: 1536, height: 864 } });
  assert.equal(o.focusable, false);
  assert.equal(o.skipTaskbar, true);
  assert.equal(o.transparent, true);
  assert.equal(o.frame, false);
  assert.equal(o.hasShadow, false);
  assert.equal(o.show, false);
  assert.equal(o.alwaysOnTop, true);
  assert.equal(o.enableLargerThanScreen, true);
  assert.deepEqual([o.x, o.y, o.width, o.height], [-1536, 0, 1536, 864]);
  assert.equal(o.webPreferences.sandbox, true);
  assert.equal(o.webPreferences.nodeIntegration, false);
});

for (const scale of [1, 1.25, 1.5, 1.75]) {
  test(`physical → layer point at ${scale * 100} %`, () => {
    const w = 1920 / scale, h = 1080 / scale;
    const ctx = fakeScreen([disp(1, { x: 0, y: 0 }, { x: 0, y: 0, width: w, height: h }, scale)]);
    assert.deepEqual(L.toLayerPoint({ x: 960, y: 540 }, ctx), { id: "1", x: 960 / scale, y: 540 / scale });
    const r = L.toLayerRect([100, 200, 300, 40], ctx);
    assert.equal(r.id, "1");
    assert.ok(Math.abs(r.x - 100 / scale) < 1e-9 && Math.abs(r.width - 300 / scale) < 1e-9);
  });
}

test("a monitor left of the primary (negative x) and one at another scale", () => {
  // Primary 1920×1080 @125 % at (0,0); a 1920×1080 @100 % monitor to its left at physical x -1920.
  const ctx = fakeScreen([
    disp(1, { x: 0, y: 0 }, { x: 0, y: 0, width: 1536, height: 864 }, 1.25),
    disp(2, { x: -1920, y: 0 }, { x: -1920, y: 0, width: 1920, height: 1080 }, 1),
  ]);
  assert.deepEqual(L.toLayerPoint({ x: -1900, y: 20 }, ctx), { id: "2", x: 20, y: 20 });
  assert.deepEqual(L.toLayerPoint({ x: 1250, y: 625 }, ctx), { id: "1", x: 1000, y: 500 });
  // Off every display: the nearest one, clamped into its layer's space by the page.
  assert.equal(L.toLayerPoint({ x: 99999, y: 10 }, ctx).id, "1");
  assert.equal(L.toLayerPoint({ x: NaN, y: 1 }, ctx), null);
  assert.equal(L.toLayerRect([0, 0, 0, 10], ctx), null);
});

test("layers follow the displays: added, removed, rescaled", () => {
  const a = disp(1, null, { x: 0, y: 0, width: 1536, height: 864 }, 1.25);
  const b = disp(2, null, { x: 1536, y: 0, width: 1920, height: 1080 }, 1);
  let plan = L.planLayers(new Map(), [a, b]);
  assert.deepEqual(plan.create.map((d) => d.id), [1, 2]);
  assert.deepEqual(plan.close, []);
  const have = new Map([["1", L.displayKey(a)], ["2", L.displayKey(b)]]);
  assert.deepEqual(L.planLayers(have, [a, b]), { create: [], close: [] });
  plan = L.planLayers(have, [a]);                                   // display 2 unplugged
  assert.deepEqual(plan, { create: [], close: ["2"] });
  const a150 = { ...a, scaleFactor: 1.5, bounds: { x: 0, y: 0, width: 1280, height: 720 } };
  plan = L.planLayers(have, [a150, b]);                             // scale changed on display 1
  assert.deepEqual(plan.close, ["1"]);
  assert.deepEqual(plan.create.map((d) => d.id), [1]);
});

test("routing: the cursor goes to its display and leaves the old one; the border goes everywhere", () => {
  const ctx = fakeScreen([
    disp(1, { x: 0, y: 0 }, { x: 0, y: 0, width: 1536, height: 864 }, 1.25),
    disp(2, { x: -1920, y: 0 }, { x: -1920, y: 0, width: 1920, height: 1080 }, 1),
  ]);
  const st = {};
  let out = L.routeLayerEvent({ op: "cursor", x: 1250, y: 625, action: "click", ms: 280, rect: [1200, 600, 100, 50], label: "Save" }, ctx, st);
  assert.deepEqual(out, [["1", { op: "cursor", x: 1000, y: 500, action: "click", ms: 280,
    rect: { x: 960, y: 480, width: 80, height: 40 }, label: "Save" }]]);
  out = L.routeLayerEvent({ op: "cursor", x: -1000, y: 100, action: "scroll", amount: -3 }, ctx, st);
  assert.deepEqual(out[0], ["1", { op: "cursor-hide" }]);
  assert.deepEqual(out[1][1], { op: "cursor", x: 920, y: 100, action: "scroll", ms: 0, amount: -3 });
  assert.equal(st.cursorOn, "2");
  out = L.routeLayerEvent({ op: "border", on: true, label: "Juno is using your computer · Esc Esc to stop" }, ctx, st);
  assert.deepEqual(out.map(([id]) => id), ["1", "2"]);
  assert.deepEqual(L.routeLayerEvent({ op: "clear", what: "ink" }, ctx, st).map(([, p]) => p.what), ["ink", "ink"]);
});

test("routing: stale replays and junk are dropped; drag ends on the same display", () => {
  const ctx = fakeScreen([disp(1, { x: 0, y: 0 }, { x: 0, y: 0, width: 1920, height: 1080 }, 1)]);
  const now = 1_000_000_000_000;
  assert.deepEqual(L.routeLayerEvent({ op: "cursor", x: 1, y: 1, ts: now / 1000 - 10 }, ctx, {}, now), []);
  assert.equal(L.routeLayerEvent({ op: "cursor", x: 1, y: 1, ts: now / 1000 - 1 }, ctx, {}, now).length, 1);
  assert.deepEqual(L.routeLayerEvent({ op: "explode" }, ctx), []);
  assert.deepEqual(L.routeLayerEvent(null, ctx), []);
  const [[, c]] = L.routeLayerEvent({ op: "cursor", x: 10, y: 10, action: "drag", to: [500, 400], text: "secret" }, ctx, {});
  assert.deepEqual(c.to, { x: 500, y: 400 });
  assert.equal(c.action, "drag");
  const [[, odd]] = L.routeLayerEvent({ op: "cursor", x: 10, y: 10, action: "format_disk" }, ctx, {});
  assert.equal(odd.action, "move");
});

test("ink: kinds, arrows on one display, circle radius in DIPs", () => {
  const ctx = fakeScreen([
    disp(1, { x: 0, y: 0 }, { x: 0, y: 0, width: 1536, height: 864 }, 1.25),
    disp(2, { x: 1920, y: 0 }, { x: 1536, y: 0, width: 1920, height: 1080 }, 1),
  ]);
  const [[id, c]] = L.routeLayerEvent({ op: "ink", id: "ink-1", kind: "circle", x: 500, y: 500, r: 100 }, ctx);
  assert.equal(id, "1");
  assert.equal(c.r, 80);                                  // 100 physical px at 125 %
  const [[, a]] = L.routeLayerEvent({ op: "ink", id: "ink-2", kind: "arrow", x: 100, y: 100, to: [400, 300], text: "here" }, ctx);
  assert.deepEqual(a.to, { x: 320, y: 240 });
  assert.deepEqual(L.routeLayerEvent({ op: "ink", kind: "arrow", x: 100, y: 100, to: [2500, 300] }, ctx), []);
  assert.deepEqual(L.routeLayerEvent({ op: "ink", kind: "scribble", x: 1, y: 1 }, ctx), []);
  const [[, n]] = L.routeLayerEvent({ op: "ink", kind: "note", x: 2000, y: 50, text: "x".repeat(500) }, ctx);
  assert.equal(n.text.length, 200);
  assert.equal(n.x, 1536 + 80 - 1536);
});

test("the bus forwards desktop_layer to the shell", () => {
  assert.ok(FORWARDED.has("desktop_layer"));
});
