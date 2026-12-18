// Phase 26.9: the countdown pill (Cancel / Now) and the app lists in Settings.
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { countdownLeft, initialRun, reduceRun, startRun } from "../doom.js";

vi.mock("../api.js", async (orig) => ({ ...(await orig()), fetchConfig: vi.fn(async () => ({ assistant_name: "Juno" })),
  fetchProviders: vi.fn(async () => ({ providers: [] })),
  fetchDoomSettings: vi.fn(async () => ({ mode: "background", allow_drive: false, listen: false, speak: false })),
  saveDoomSettings: vi.fn(async () => ({ ok: true })) }));
const { default: DoomPanel } = await import("../components/DoomPanel.jsx");
const { parseAppList } = await import("../components/settings/BehaviorTab.jsx");

describe("the countdown in the run's state", () => {
  it("shows while it runs and goes when it's done or the run ends", () => {
    let r = { ...startRun("close this tab", 1000), sessionId: "s1" };
    r = reduceRun(r, { type: "doom_countdown", session_id: "s1", id: "cd1", text: "press ctrl+w in 3 s", seconds: 3, __now: 2000 });
    expect(r.countdown).toEqual({ id: "cd1", text: "press ctrl+w in 3 s", seconds: 3, at: 2000 });
    expect(countdownLeft(r.countdown, 2000)).toBe(3);
    expect(countdownLeft(r.countdown, 3100)).toBe(2);
    expect(countdownLeft(r.countdown, 9000)).toBe(0);
    expect(reduceRun(r, { type: "doom_countdown_done", session_id: "s1", id: "other" }).countdown).not.toBeNull();
    expect(reduceRun(r, { type: "doom_countdown_done", session_id: "s1", id: "cd1" }).countdown).toBeNull();
    expect(reduceRun(r, { type: "turn_result", session_id: "s1", content: "Closed." }).countdown).toBeNull();
    expect(reduceRun(r, { type: "doom_countdown", session_id: "s2", id: "x", text: "y" })).toBe(r);   // another chat
    expect(initialRun.countdown).toBeNull();
  });

  it("reads app lists like the server", () => {
    expect(parseAppList("Excel.exe, outlook,\nexcel ,, ")).toEqual(["excel", "outlook"]);
    expect(parseAppList("")).toEqual([]);
  });
});

class FakeSocket {
  static last = null;
  constructor() { this.sent = []; this.readyState = 0; FakeSocket.last = this; setTimeout(() => { this.readyState = 1; this.onopen?.(); }, 0); }
  send(s) { this.sent.push(JSON.parse(s)); }
  close() { this.readyState = 3; }
  emit(msg) { act(() => { this.onmessage?.({ data: JSON.stringify(msg) }); }); }
}

describe("the pill in the panel", () => {
  let listener = null;
  beforeEach(() => {
    globalThis.WebSocket = FakeSocket;
    const doomPanel = { hide: vi.fn(async () => {}), typing: vi.fn(async () => {}), state: vi.fn(async () => {}),
      resize: vi.fn(async () => {}), openFull: vi.fn(async () => true) };
    window.nammaDesktop = { doomPanel, onEvent: (cb) => { listener = cb; return () => { listener = null; }; } };
  });
  afterEach(() => { delete window.nammaDesktop; });

  async function running() {
    render(<DoomPanel />);
    await waitFor(() => expect(FakeSocket.last?.readyState).toBe(1));
    act(() => listener({ type: "doom-open" }));
    fireEvent.change(screen.getByLabelText("What should I do?"), { target: { value: "close this tab" } });
    fireEvent.submit(screen.getByLabelText("What should I do?").closest("form"));
    const ask = FakeSocket.last.sent.find((m) => m.type === "user_input");
    FakeSocket.last.emit({ type: "session_started", client_ref: ask.client_ref, session_id: "s1" });
    FakeSocket.last.emit({ type: "doom_countdown", session_id: "s1", id: "cd7", text: "press ctrl+w in 3 s", seconds: 3 });
  }

  it("Cancel stops the step; Now runs it at once", async () => {
    await running();
    const pill = screen.getByRole("alert", { name: "Countdown" });
    expect(pill.textContent).toMatch(/press ctrl\+w in 3 s/);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(FakeSocket.last.sent.at(-1)).toEqual({ type: "doom_countdown_answer", id: "cd7", answer: "cancel" });
    expect(screen.queryByRole("alert", { name: "Countdown" })).toBeNull();
    FakeSocket.last.emit({ type: "doom_countdown", session_id: "s1", id: "cd8", text: "press alt+f4 in 3 s", seconds: 3 });
    fireEvent.click(screen.getByRole("button", { name: "Now" }));
    expect(FakeSocket.last.sent.at(-1)).toEqual({ type: "doom_countdown_answer", id: "cd8", answer: "now" });
  });

  it("a risky step's card has Allow once / Deny and no countdown", async () => {
    await running();
    FakeSocket.last.emit({ type: "doom_countdown_done", session_id: "s1", id: "cd7" });
    FakeSocket.last.emit({ type: "approval_request", session_id: "s1", id: "a1", tool: "doom_do",
      args: { steps: [{ do: "click", mark: 3 }] }, reason: "Send asks every time." });
    expect(screen.queryByRole("alert", { name: "Countdown" })).toBeNull();
    expect(screen.getByRole("button", { name: "Allow once" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /for this chat/i })).toBeNull();
  });
});
