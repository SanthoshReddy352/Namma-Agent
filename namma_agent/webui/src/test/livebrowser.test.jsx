// Phase 24.4: the live browser panel — watch, take over, input only while you have control.
import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent, act } from "@testing-library/react";
import LiveBrowser, { clampPos } from "../components/LiveBrowser.jsx";

const emit = (detail) => act(() => { window.dispatchEvent(new CustomEvent("namma-browser", { detail })); });

describe("LiveBrowser", () => {
  it("watches while open, takes over, sends clicks and text, and hands back", () => {
    const send = vi.fn(() => true);
    const { unmount } = render(<LiveBrowser open onClose={() => {}} sendSocket={send} />);
    expect(send).toHaveBeenCalledWith({ type: "browser_watch", on: true });
    emit({ type: "browser_handoff", reason: "Sign in to your bank" });
    expect(screen.getByText("The agent asks: Sign in to your bank")).toBeTruthy();
    emit({ type: "browser_frame", data: "AAAA", width: 1000, height: 500, control: "agent" });
    const img = screen.getByAltText("The agent's browser page");
    img.getBoundingClientRect = () => ({ left: 0, top: 0, width: 200, height: 100 });
    fireEvent.click(img, { clientX: 50, clientY: 50 });
    expect(send).not.toHaveBeenCalledWith(expect.objectContaining({ type: "browser_input" }));
    fireEvent.click(screen.getByText("Take over"));
    expect(send).toHaveBeenCalledWith({ type: "browser_takeover", on: true });
    emit({ type: "browser_control", control: "user", request: { reason: "Sign in to your bank" } });
    expect(screen.getByText("You have control")).toBeTruthy();
    fireEvent.click(img, { clientX: 50, clientY: 50 });
    expect(send).toHaveBeenCalledWith({ type: "browser_input", event: { kind: "click", x: 0.25, y: 0.5 } });
    const box = screen.getByLabelText("Type into the page");
    fireEvent.change(box, { target: { value: "Santhosh" } });
    fireEvent.submit(box.closest("form"));
    expect(send).toHaveBeenCalledWith({ type: "browser_input", event: { kind: "text", text: "Santhosh" } });
    fireEvent.keyDown(box, { key: "Tab" });
    expect(send).toHaveBeenCalledWith({ type: "browser_input", event: { kind: "key", key: "Tab" } });
    fireEvent.click(screen.getByText("Hand back"));
    expect(send).toHaveBeenCalledWith({ type: "browser_takeover", on: false });
    unmount();
    expect(send).toHaveBeenLastCalledWith({ type: "browser_watch", on: false });
  });

  it("says when the agent's browser isn't open", () => {
    render(<LiveBrowser open onClose={() => {}} sendSocket={() => true} />);
    emit({ type: "browser_state", running: false, control: "agent" });
    expect(screen.getByText("The agent's browser isn't open yet.")).toBeTruthy();
  });

  it("is dragged by its header anywhere in the window, stays on screen, and remembers the spot", () => {
    // jsdom has no PointerEvent; a MouseEvent carries the same clientX/button.
    if (typeof window.PointerEvent === "undefined") {
      window.PointerEvent = class extends MouseEvent {
        constructor(type, init = {}) { super(type, init); this.pointerId = init.pointerId ?? 1; }
      };
    }
    localStorage.removeItem("namma.liveBrowser.pos");
    const view = { width: 1200, height: 800 };
    expect(clampPos({ x: -50, y: -10 }, { width: 600 }, view)).toEqual({ x: 0, y: 0 });
    expect(clampPos({ x: 1100, y: 900 }, { width: 600 }, view)).toEqual({ x: 600, y: 760 });
    const { unmount } = render(<LiveBrowser open onClose={() => {}} sendSocket={() => true} />);
    const panel = screen.getByRole("dialog");
    expect(panel.className).toContain("bottom-4");
    panel.getBoundingClientRect = () => ({ left: 500, top: 400, width: 600, height: 300 });
    const header = panel.querySelector("header");
    fireEvent.pointerDown(header, { button: 0, clientX: 520, clientY: 410, pointerId: 1 });
    fireEvent.pointerMove(header, { clientX: 140, clientY: 70, pointerId: 1 });
    fireEvent.pointerUp(header, { pointerId: 1 });
    expect(panel.style.left).toBe("120px");
    expect(panel.style.top).toBe("60px");
    expect(panel.className).not.toContain("bottom-4");
    expect(JSON.parse(localStorage.getItem("namma.liveBrowser.pos"))).toEqual({ x: 120, y: 60 });
    // pressing a header button doesn't start a drag
    fireEvent.pointerDown(screen.getByText("Take over"), { button: 0, clientX: 0, clientY: 0, pointerId: 2 });
    fireEvent.pointerMove(header, { clientX: 900, clientY: 700, pointerId: 2 });
    expect(panel.style.left).toBe("120px");
    unmount();
    render(<LiveBrowser open onClose={() => {}} sendSocket={() => true} />);
    expect(screen.getByRole("dialog").style.left).toBe("120px");
    localStorage.removeItem("namma.liveBrowser.pos");
  });
});
