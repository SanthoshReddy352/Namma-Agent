// Phase 26.3: Doom's on-screen layer — the state, and the page with a fake shell.
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { HIGHLIGHT_MS, MAX_INK, arrowHead, initialLayer, landingEffect, reduceLayer } from "../doomlayer.js";

vi.mock("../api.js", async (orig) => ({ ...(await orig()), fetchConfig: vi.fn(async () => ({ assistant_name: "Juno" })) }));
const { default: DoomLayer } = await import("../components/DoomLayer.jsx");

describe("the layer's state", () => {
  it("the cursor appears in place first, then glides", () => {
    let s = reduceLayer(initialLayer, { op: "cursor", x: 100, y: 200, action: "click", ms: 280 });
    expect(s.cursor).toMatchObject({ x: 100, y: 200, glide: 0, action: "click", visible: true });
    s = reduceLayer(s, { op: "cursor", x: 300, y: 50, action: "type", ms: 280 });
    expect(s.cursor).toMatchObject({ x: 300, y: 50, glide: 280, action: "type" });
    s = reduceLayer(s, { op: "cursor-hide" });
    expect(s.cursor.visible).toBe(false);
    expect(reduceLayer(s, { op: "cursor", x: 1, y: 1, ms: 280 }).cursor.glide).toBe(0);
  });

  it("a target outline lasts the glide plus 600 ms", () => {
    let s = reduceLayer(initialLayer, { op: "cursor", x: 0, y: 0, ms: 280 });
    s = reduceLayer(s, { op: "cursor", x: 10, y: 10, ms: 280, rect: { x: 5, y: 5, width: 40, height: 20 } });
    expect(s.highlight).toMatchObject({ x: 5, width: 40, until: 280 + HIGHLIGHT_MS });
    expect(reduceLayer(s, { op: "cursor", x: 1, y: 1 }).highlight).toBeNull();
  });

  it("border on and off; ink added, replaced, removed, capped, cleared", () => {
    let s = reduceLayer(initialLayer, { op: "border", on: true, label: "Juno is using your computer" });
    expect(s.border).toEqual({ on: true, label: "Juno is using your computer" });
    s = reduceLayer(s, { op: "ink", id: "a", kind: "note", x: 1, y: 2, text: "Click here" });
    s = reduceLayer(s, { op: "ink", id: "a", kind: "note", x: 3, y: 4, text: "No, here" });
    expect(s.ink).toHaveLength(1);
    expect(s.ink[0]).toMatchObject({ x: 3, text: "No, here" });
    expect(reduceLayer(s, { op: "ink", kind: "scribble", x: 1, y: 1 })).toBe(s);
    for (let i = 0; i < MAX_INK + 5; i++) s = reduceLayer(s, { op: "ink", id: `p${i}`, kind: "pointer", x: i, y: i });
    expect(s.ink).toHaveLength(MAX_INK);
    s = reduceLayer(s, { op: "remove-ink", id: `p${MAX_INK + 4}` });
    expect(s.ink).toHaveLength(MAX_INK - 1);
    s = reduceLayer(reduceLayer(s, { op: "cursor", x: 1, y: 1 }), { op: "clear", what: "ink" });
    expect(s.ink).toEqual([]);
    expect(s.cursor.visible).toBe(true);
    s = reduceLayer(s, { op: "clear" });
    expect(s.cursor.visible).toBe(false);
    expect(s.border.on).toBe(true);           // the border is the backend's to turn off
  });

  it("landing effects and the arrow head", () => {
    expect(landingEffect("click")).toEqual({ kind: "ripple", count: 1 });
    expect(landingEffect("double_click")).toEqual({ kind: "ripple", count: 2 });
    expect(landingEffect("type")).toEqual({ kind: "caret" });
    expect(landingEffect("set_value")).toEqual({ kind: "caret" });
    expect(landingEffect("scroll", -3)).toEqual({ kind: "scroll", dir: "up" });
    expect(landingEffect("scroll", 3)).toEqual({ kind: "scroll", dir: "down" });
    expect(landingEffect("move")).toBeNull();
    expect(arrowHead(0, 0, 100, 0, 10).startsWith("100,0 ")).toBe(true);
  });
});

function fakeShell() {
  let listener = null;
  const doomLayer = { mouse: vi.fn(async () => {}) };
  window.nammaDesktop = { doomLayer, onEvent: (cb) => { listener = cb; return () => { listener = null; }; } };
  return { doomLayer, fire: (ev) => act(() => listener?.({ type: "layer", ...ev })) };
}

describe("the layer page", () => {
  afterEach(() => { delete window.nammaDesktop; vi.useRealTimers(); document.documentElement.className = ""; });

  it("is transparent, draws the cursor with the assistant's name, and a ripple on click", async () => {
    const shell = fakeShell();
    render(<DoomLayer />);
    expect(document.documentElement.classList.contains("quick-ask")).toBe(true);
    shell.fire({ op: "cursor", x: 120, y: 80, action: "click", ms: 280, label: "Save" });
    const c = screen.getByTestId("agent-cursor");
    expect(c.style.transform).toBe("translate(120px, 80px)");
    expect(await screen.findByText("Juno · Save")).toBeTruthy();
    expect(screen.getAllByTestId("ripple")).toHaveLength(1);
    shell.fire({ op: "cursor", x: 300, y: 300, action: "type", ms: 280 });
    expect(c.style.transition).toMatch(/transform 280ms/);
    expect(screen.getByTestId("caret")).toBeTruthy();
  });

  it("outlines the target, then lets it go", () => {
    const shell = fakeShell();
    vi.useFakeTimers();
    render(<DoomLayer />);
    shell.fire({ op: "cursor", x: 10, y: 10, ms: 0, rect: { x: 0, y: 0, width: 50, height: 20 } });
    expect(screen.getByTestId("target-highlight")).toBeTruthy();
    act(() => { vi.advanceTimersByTime(HIGHLIGHT_MS + 50); });
    expect(screen.queryByTestId("target-highlight")).toBeNull();
  });

  it("the border with its label", () => {
    const shell = fakeShell();
    render(<DoomLayer />);
    shell.fire({ op: "border", on: true, label: "Juno is using your computer · Esc Esc to stop" });
    expect(screen.getByText("Juno is using your computer · Esc Esc to stop")).toBeTruthy();
    shell.fire({ op: "border", on: false });
    expect(screen.queryByTestId("driving-border")).toBeNull();
  });

  it("ink: each kind draws; its × takes the click only while hovered, and removes it", () => {
    const shell = fakeShell();
    render(<DoomLayer />);
    shell.fire({ op: "ink", id: "1", kind: "pointer", x: 10, y: 10, text: "here" });
    shell.fire({ op: "ink", id: "2", kind: "circle", x: 100, y: 100, r: 30 });
    shell.fire({ op: "ink", id: "3", kind: "arrow", x: 10, y: 10, to: { x: 200, y: 200 } });
    shell.fire({ op: "ink", id: "4", kind: "note", x: 50, y: 50, text: "Then press Save" });
    shell.fire({ op: "ink", id: "5", kind: "text", x: 60, y: 60, text: "Step 2" });
    for (const id of ["ink-pointer", "ink-circle", "ink-arrow", "ink-note", "ink-text"]) expect(screen.getByTestId(id)).toBeTruthy();
    const xs = screen.getAllByRole("button", { name: "Remove" });
    expect(xs).toHaveLength(5);
    fireEvent.mouseEnter(xs[3]);
    expect(shell.doomLayer.mouse).toHaveBeenLastCalledWith(true);
    fireEvent.click(xs[3]);
    expect(shell.doomLayer.mouse).toHaveBeenLastCalledWith(false);
    expect(screen.queryByTestId("ink-note")).toBeNull();
    shell.fire({ op: "clear", what: "ink" });
    expect(screen.queryAllByRole("button", { name: "Remove" })).toHaveLength(0);
  });
});
