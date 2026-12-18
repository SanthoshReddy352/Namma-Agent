// Phase 19.1/19.2: the desktop Quick Ask overlay page (/quick), its context chips,
// the hand-off to the full chat, and its Settings section.
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { composeAsk, cropRect, initialAsk, reduceAsk } from "../quickAsk.js";

vi.mock("../api.js", async (orig) => ({
  ...(await orig()),
  fetchConfig: vi.fn(async () => ({ assistant_name: "Juno" })),
  uploadFile: vi.fn(async () => ({ path: "C:/uploads/screenshot.png" })),
}));
vi.mock("../components/MarkdownRenderer.jsx", () => ({ default: ({ children }) => <div>{children}</div> }));

const { default: QuickAsk } = await import("../components/QuickAsk.jsx");
const { QuickAskSettings } = await import("../components/settings/BehaviorTab.jsx");

class FakeSocket {
  static last = null;
  constructor(url) { this.url = url; this.sent = []; this.readyState = 0; FakeSocket.last = this;
    setTimeout(() => { this.readyState = 1; this.onopen?.(); }, 0); }
  send(s) { this.sent.push(JSON.parse(s)); }
  close() { this.readyState = 3; }
  emit(msg) { act(() => { this.onmessage?.({ data: JSON.stringify(msg) }); }); }
}

function fakeDesktop() {
  let listener = null;
  const quick = {
    hide: vi.fn(async () => {}), resize: vi.fn(async () => {}),
    compose: vi.fn(async (t) => (t.window ? "[Context from my screen, shared for this question]\nActive window: Inbox — OUTLOOK" : "")),
    screenshot: vi.fn(async () => null), openFull: vi.fn(async () => true),
    settings: vi.fn(), set: vi.fn(),
  };
  window.nammaDesktop = { quick, onEvent: (cb) => { listener = cb; return () => { listener = null; }; } };
  return { quick, emit: (ev) => act(() => listener?.(ev)) };
}

describe("the ask's turn state", () => {
  it("follows its own chat only, from the first token to the result", () => {
    let s = { ...initialAsk, status: "thinking", ref: "q1" };
    s = reduceAsk(s, { type: "token", client_ref: "other", text: "nope" });
    expect(s.text).toBe("");
    s = reduceAsk(s, { type: "session_started", client_ref: "q1", session_id: "s9" });
    expect(s.sessionId).toBe("s9");
    s = reduceAsk(s, { type: "tool_started", session_id: "s9", name: "web_search" });
    s = reduceAsk(s, { type: "token", session_id: "s9", text: "Hel" });
    s = reduceAsk(s, { type: "token", session_id: "s8", text: "XX" });
    s = reduceAsk(s, { type: "token", session_id: "s9", text: "lo" });
    expect(s).toMatchObject({ status: "streaming", text: "Hello", tools: ["web_search"] });
    s = reduceAsk(s, { type: "approval_request", session_id: "s9" });
    expect(s.approval).toBe(true);
    s = reduceAsk(s, { type: "turn_result", session_id: "s9", content: "Hello there." });
    expect(s).toMatchObject({ status: "done", text: "Hello there.", approval: false });
    expect(reduceAsk(s, { type: "error", session_id: "s9", message: "boom" })).toMatchObject({ status: "error", error: "boom" });
  });

  it("puts ticked context first and lists a screenshot for read_document", () => {
    expect(composeAsk({ question: " why? " })).toBe("why?");
    const t = composeAsk({ context: "[ctx]", question: "why?", attachments: [{ path: "C:/u/s.png" }] });
    expect(t).toBe("[ctx]\n\nwhy?\n\n[Attached image(s) — shown to you with this message; look at them directly]:\n- C:/u/s.png");
  });

  it("maps a drag on the preview to image pixels and ignores a click", () => {
    const shown = { width: 400, height: 225 }, natural = { width: 1600, height: 900 };
    expect(cropRect({ x0: 100, y0: 50, x1: 20, y1: 10 }, shown, natural)).toEqual({ x: 80, y: 40, width: 320, height: 160 });
    expect(cropRect({ x0: 10, y0: 10, x1: 12, y1: 13 }, shown, natural)).toBeNull();
    expect(cropRect({ x0: 300, y0: 200, x1: 999, y1: 999 }, shown, natural).width).toBeLessThanOrEqual(1600 - 1200);
  });
});

describe("Quick Ask overlay", () => {
  beforeEach(() => { vi.stubGlobal("WebSocket", FakeSocket); });
  afterEach(() => { vi.unstubAllGlobals(); delete window.nammaDesktop; document.documentElement.className = ""; });

  it("sends only the ticked chips, streams the answer and hands the chat over", async () => {
    const desk = fakeDesktop();
    render(<QuickAsk />);
    expect(await screen.findByPlaceholderText("Ask Juno…")).toBeTruthy();
    expect(document.documentElement.classList.contains("quick-ask")).toBe(true);
    await waitFor(() => expect(FakeSocket.last?.readyState).toBe(1));
    desk.emit({ type: "quick-open" });
    desk.emit({ type: "quick-context", window: { title: "Inbox", app: "OUTLOOK" }, selection: "secret draft" });
    // Nothing is ticked yet.
    expect(screen.getByLabelText("Window").checked).toBe(false);
    expect(screen.getByLabelText("Selected text").checked).toBe(false);
    fireEvent.click(screen.getByLabelText("Window"));
    fireEvent.change(screen.getByLabelText("Ask"), { target: { value: "what's urgent?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    await waitFor(() => expect(FakeSocket.last.sent.length).toBe(1));
    const sent = FakeSocket.last.sent[0];
    expect(desk.quick.compose).toHaveBeenCalledWith({ window: true, selection: false });
    expect(sent).toMatchObject({ type: "user_input", session_id: null, mode: "agent" });
    expect(sent.text).toMatch(/Active window: Inbox — OUTLOOK\n\nwhat's urgent\?$/);
    expect(sent.text).not.toMatch(/secret draft/);
    // Chips reset after sending.
    expect(screen.getByLabelText("Window").checked).toBe(false);

    FakeSocket.last.emit({ type: "session_started", client_ref: sent.client_ref, session_id: "s42" });
    FakeSocket.last.emit({ type: "token", session_id: "s42", text: "Two things." });
    expect(await screen.findByText("Two things.")).toBeTruthy();
    FakeSocket.last.emit({ type: "turn_result", session_id: "s42", content: "Two things: A and B." });
    expect(await screen.findByText("Two things: A and B.")).toBeTruthy();

    // A follow-up continues the same chat.
    fireEvent.change(screen.getByLabelText("Ask"), { target: { value: "and then?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    await waitFor(() => expect(FakeSocket.last.sent.length).toBe(2));
    expect(FakeSocket.last.sent[1]).toMatchObject({ session_id: "s42", client_ref: null, text: "and then?" });

    fireEvent.click(screen.getByRole("button", { name: "Open in full chat" }));
    expect(desk.quick.openFull).toHaveBeenCalledWith("s42");
  });

  it("Escape hides it; Dismiss clears the last answer; unreadable chips can't be ticked", async () => {
    const desk = fakeDesktop();
    render(<QuickAsk />);
    await waitFor(() => expect(FakeSocket.last?.readyState).toBe(1));
    desk.emit({ type: "quick-context", window: { error: "Wayland doesn't share the active window with other apps" }, selection: "" });
    expect(screen.getByLabelText("Window").disabled).toBe(true);
    expect(screen.getByLabelText("Selected text").disabled).toBe(true);
    expect(screen.getByText(/Wayland doesn't share/)).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(desk.quick.hide).toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Ask"), { target: { value: "hi" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    await waitFor(() => expect(FakeSocket.last.sent.length).toBe(1));
    FakeSocket.last.emit({ type: "turn_result", client_ref: FakeSocket.last.sent[0].client_ref, content: "Hello!" });
    expect(await screen.findByText("Hello!")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("Hello!")).toBeNull();
  });

  it("a ticked screenshot is uploaded and attached", async () => {
    const desk = fakeDesktop();
    desk.quick.screenshot.mockResolvedValue("data:image/png;base64,AAAA");
    const api = await import("../api.js");
    const origImage = window.Image;
    window.Image = class { decode() { return Promise.resolve(); } get naturalWidth() { return 10; } get naturalHeight() { return 10; } };
    HTMLCanvasElement.prototype.getContext = () => ({ drawImage() {} });
    HTMLCanvasElement.prototype.toBlob = function (cb) { cb(new Blob(["png"], { type: "image/png" })); };
    try {
      render(<QuickAsk />);
      await waitFor(() => expect(FakeSocket.last?.readyState).toBe(1));
      fireEvent.click(screen.getByLabelText("Screenshot"));
      expect(await screen.findByAltText("Screenshot to attach")).toBeTruthy();
      fireEvent.change(screen.getByLabelText("Ask"), { target: { value: "what is this error?" } });
      fireEvent.click(screen.getByRole("button", { name: "Ask" }));
      await waitFor(() => expect(FakeSocket.last.sent.length).toBe(1));
      expect(api.uploadFile).toHaveBeenCalled();
      expect(FakeSocket.last.sent[0].text).toMatch(/what is this error\?\n\n\[Attached image\(s\)[^\n]*\n- C:\/uploads\/screenshot.png$/);
    } finally { window.Image = origImage; }
  });

  it("a fast drag crops to that region", async () => {
    const desk = fakeDesktop();
    desk.quick.screenshot.mockResolvedValue("data:image/png;base64,AAAA");
    const origImage = window.Image;
    window.Image = class { decode() { return Promise.resolve(); } get naturalWidth() { return 1000; } get naturalHeight() { return 500; } };
    const draws = [];
    HTMLCanvasElement.prototype.getContext = () => ({ drawImage(...a) { draws.push(a); } });
    HTMLCanvasElement.prototype.toBlob = function (cb) { cb(new Blob(["png"], { type: "image/png" })); };
    try {
      render(<QuickAsk />);
      await waitFor(() => expect(FakeSocket.last?.readyState).toBe(1));
      fireEvent.click(screen.getByLabelText("Screenshot"));
      const img = await screen.findByAltText("Screenshot to attach");
      Object.defineProperty(img, "clientWidth", { value: 200 });
      Object.defineProperty(img, "clientHeight", { value: 100 });
      Object.defineProperty(img, "naturalWidth", { value: 1000 });
      Object.defineProperty(img, "naturalHeight", { value: 500 });
      img.getBoundingClientRect = () => ({ left: 0, top: 0, width: 200, height: 100 });
      // Down, move and up back to back, with no render in between.
      act(() => {
        img.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, clientX: 20, clientY: 10 }));
        img.dispatchEvent(new MouseEvent("pointermove", { bubbles: true, clientX: 120, clientY: 60 }));
        img.dispatchEvent(new MouseEvent("pointerup", { bubbles: true, clientX: 120, clientY: 60 }));
      });
      fireEvent.change(screen.getByLabelText("Ask"), { target: { value: "total?" } });
      fireEvent.click(screen.getByRole("button", { name: "Ask" }));
      await waitFor(() => expect(FakeSocket.last.sent.length).toBe(1));
      expect(draws[0].slice(1, 5)).toEqual([100, 50, 500, 250]);
    } finally { window.Image = origImage; }
  });
});

describe("Quick Ask settings", () => {
  afterEach(() => { delete window.nammaDesktop; });

  it("is hidden outside the desktop app", () => {
    const { container } = render(<QuickAskSettings />);
    expect(container.textContent).toBe("");
  });

  it("rebinds the shortcut and explains a taken one", async () => {
    const desk = fakeDesktop();
    desk.quick.settings.mockResolvedValue({ shortcut: "Alt+Space", selection: true, defaultShortcut: "Alt+Space",
      registered: { ok: true, accelerator: "Alt+Space" } });
    desk.quick.set.mockImplementation(async ({ shortcut, selection }) => (shortcut === "Ctrl+Shift+K"
      ? { shortcut: "Alt+Space", selection: true, registered: { ok: false, accelerator: "Ctrl+Shift+K", error: "taken",
          suggestions: ["Alt+Shift+Space", "CommandOrControl+Shift+Space"] }, current: { ok: true, accelerator: "Alt+Space" } }
      : { shortcut: "Alt+Space", selection: selection ?? true, registered: { ok: true, accelerator: "Alt+Space" },
          current: { ok: true, accelerator: "Alt+Space" } }));
    render(<QuickAskSettings />);
    expect(await screen.findByText("Alt+Space opens Quick Ask.")).toBeTruthy();
    fireEvent.keyDown(screen.getByDisplayValue("Alt+Space"), { key: "K", code: "KeyK", ctrlKey: true, shiftKey: true });   // the box records pressed keys
    fireEvent.click(screen.getByRole("button", { name: "Use it" }));
    expect(await screen.findByText(/Ctrl\+Shift\+K can't be used: another app already uses it\. Try Alt\+Shift\+Space or/)).toBeTruthy();
    fireEvent.click(screen.getByText(/Read the selected text/).parentElement.querySelector("button"));
    await waitFor(() => expect(desk.quick.set).toHaveBeenCalledWith({ selection: false }));
  });
});

describe("open in full chat", () => {
  it("the shell's open-session event opens that chat", async () => {
    let listener;
    window.nammaDesktop = { onEvent: (cb) => { listener = cb; return () => {}; }, setTitleBarOverlay: () => {} };
    document.elementFromPoint = () => null;
    vi.resetModules();
    const got = [];
    const on = (e) => got.push(e.detail.sessionId);
    window.addEventListener("namma-open-session", on);
    await import("../desktop.js");
    listener({ type: "open-session", sessionId: "s42" });
    listener({ type: "open-session", sessionId: 42 });
    window.removeEventListener("namma-open-session", on);
    delete window.nammaDesktop;
    expect(got).toEqual(["s42"]);
  });
});
