// Phase 26.8: Doom's voice — partial words, the silence end, an ask started early (confirmed or
// restarted), mute, spoken phrases, and the wake word's hand-off to Doom.
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { earlyAsk, earlyOutcome, isScreenTask, sameAsk, spokenPhrase } from "../doomVoice.js";

describe("the pure parts", () => {
  it("compares asks without case, punctuation or spacing", () => {
    expect(sameAsk("Turn on dark mode.", "turn on  dark mode")).toBe(true);
    expect(sameAsk("turn on dark mode", "turn off dark mode")).toBe(false);
    expect(sameAsk("", "")).toBe(false);
  });

  it("starts early only on stable partials after 2 s of talking", () => {
    const p = [{ text: "open notepad and", at: 1500 }, { text: "open notepad and type", at: 2100 }];
    expect(earlyAsk(p, 2600)).toBe("");                              // still changing
    const q = [...p, { text: "Open notepad and type", at: 2700 }];
    expect(earlyAsk(q, 2800)).toBe("Open notepad and type");
    expect(earlyAsk(q, 1500)).toBe("");                              // too soon
    expect(earlyAsk([{ text: "next", at: 1 }, { text: "next", at: 2 }], 5000)).toBe("");   // too short
    expect(earlyOutcome("open notepad and type", "Open notepad and type.")).toBe("confirm");
    expect(earlyOutcome("open notepad and type", "open notepad and type hello")).toBe("restart");
  });

  it("says short phrases when the run changes", () => {
    const base = { phase: "listening", approval: null, text: "", notice: "" };
    expect(spokenPhrase(base, { ...base, phase: "thinking" })).toBe("On it.");
    expect(spokenPhrase({ ...base, phase: "acting" }, { ...base, phase: "needs-you", approval: { id: 1 } })).toBe("Need you for this one.");
    expect(spokenPhrase({ ...base, phase: "acting" }, { ...base, phase: "done", text: "Dark mode is on. It looks better." })).toBe("Dark mode is on.");
    expect(spokenPhrase({ ...base, phase: "acting" }, { ...base, phase: "done", text: "x".repeat(200) })).toBe("Done.");
    expect(spokenPhrase({ ...base, phase: "acting" }, { ...base, phase: "acting" })).toBe("");
  });

  it("tells a task on the screen from anything else", () => {
    for (const t of ["click the blue button", "scroll down a bit", "type hello into the search box",
      "open settings and turn on dark mode", "close this tab", "show me how to change my wallpaper"]) {
      expect(isScreenTask(t), t).toBe(true);
    }
    for (const t of ["what's the weather today", "remind me at 5 to call mom", "tell me a joke", "send an email to Ravi"]) {
      expect(isScreenTask(t), t).toBe(false);
    }
  });
});

// ── the panel ────────────────────────────────────────────────────────────
const mic = { opts: null, finish: vi.fn(), cancel: vi.fn(), available: true };
vi.mock("../doomVoice.js", async (orig) => ({
  ...(await orig()),
  listen: vi.fn(async (opts) => { if (!mic.available) return null; mic.opts = opts; return { finish: mic.finish, cancel: mic.cancel }; }),
}));
vi.mock("../voice.js", async (orig) => ({ ...(await orig()), speak: vi.fn(async () => {}), stopSpeaking: vi.fn() }));
vi.mock("../api.js", async (orig) => ({ ...(await orig()), fetchConfig: vi.fn(async () => ({ assistant_name: "Juno" })),
  fetchProviders: vi.fn(async () => ({ providers: [] })),
  fetchDoomSettings: vi.fn(async () => ({ mode: "background", allow_drive: false, listen: true, speak: true })),
  saveDoomSettings: vi.fn(async () => ({ ok: true })) }));
const { default: DoomPanel } = await import("../components/DoomPanel.jsx");
const { speak } = await import("../voice.js");
const { saveDoomSettings } = await import("../api.js");

class FakeSocket {
  static last = null;
  constructor() { this.sent = []; this.readyState = 0; FakeSocket.last = this; setTimeout(() => { this.readyState = 1; this.onopen?.(); }, 0); }
  send(s) { this.sent.push(JSON.parse(s)); }
  close() { this.readyState = 3; }
  emit(msg) { act(() => { this.onmessage?.({ data: JSON.stringify(msg) }); }); }
}

function fakeDesktop() {
  let listener = null;
  const doomPanel = { hide: vi.fn(async () => {}), typing: vi.fn(async () => {}), state: vi.fn(async () => {}),
    resize: vi.fn(async () => {}), openFull: vi.fn(async () => true) };
  window.nammaDesktop = { doomPanel, onEvent: (cb) => { listener = cb; return () => { listener = null; }; } };
  return { doomPanel, fire: (ev) => act(() => listener?.(ev)) };
}

describe("the panel listens", () => {
  beforeEach(() => { globalThis.WebSocket = FakeSocket; mic.opts = null; mic.available = true; mic.finish.mockReset(); mic.cancel.mockReset(); });
  afterEach(() => { delete window.nammaDesktop; });

  async function ready() {
    const desk = fakeDesktop();
    render(<DoomPanel />);
    await waitFor(() => expect(FakeSocket.last?.readyState).toBe(1));
    await waitFor(() => expect(screen.getByRole("button", { name: "Mute the microphone" })).toBeTruthy());
    return desk;
  }
  const inputs = () => FakeSocket.last.sent.filter((m) => m.type === "user_input");

  it("shows the words as you speak and sends when you stop", async () => {
    const desk = await ready();
    desk.fire({ type: "doom-listen", source: "shortcut" });
    await waitFor(() => expect(mic.opts).toBeTruthy());
    expect(screen.getByRole("status").textContent).toBe("Listening");
    await waitFor(() => expect(desk.doomPanel.state).toHaveBeenLastCalledWith("listening"));
    act(() => mic.opts.onPartial("turn on"));
    expect(screen.getByText("turn on")).toBeTruthy();
    act(() => mic.opts.onDone("turn on dark mode"));
    expect(inputs()).toHaveLength(1);
    expect(inputs()[0]).toMatchObject({ text: "turn on dark mode", origin: "doom" });
    expect(inputs()[0].doom_provisional).toBeUndefined();
    await waitFor(() => expect(speak).toHaveBeenCalledWith("On it."));        // spoken replies are on here
  });

  it("starts early on stable words and confirms when the final words match", async () => {
    const now = vi.spyOn(performance, "now");
    const desk = await ready();
    now.mockReturnValue(0);
    desk.fire({ type: "doom-listen", source: "shortcut" });
    await waitFor(() => expect(mic.opts).toBeTruthy());
    now.mockReturnValue(2100); act(() => mic.opts.onPartial("open notepad and type hi"));
    now.mockReturnValue(2600); act(() => mic.opts.onPartial("open notepad and type hi"));
    expect(inputs()).toHaveLength(1);
    expect(inputs()[0]).toMatchObject({ text: "open notepad and type hi", doom_provisional: true });
    const ref = inputs()[0].client_ref;
    act(() => mic.opts.onDone("Open notepad and type hi."));
    expect(FakeSocket.last.sent.some((m) => m.type === "doom_confirm")).toBe(false);   // session not known yet
    FakeSocket.last.emit({ type: "session_started", client_ref: ref, session_id: "e1" });
    expect(FakeSocket.last.sent.at(-1)).toEqual({ type: "doom_confirm", session_id: "e1" });
    expect(inputs()).toHaveLength(1);                                // no second run
    now.mockRestore();
  });

  it("restarts with the final words when they differ, and stops the early run", async () => {
    const now = vi.spyOn(performance, "now");
    const desk = await ready();
    now.mockReturnValue(0);
    desk.fire({ type: "doom-listen", source: "shortcut" });
    await waitFor(() => expect(mic.opts).toBeTruthy());
    now.mockReturnValue(2100); act(() => mic.opts.onPartial("delete the first three rows"));
    now.mockReturnValue(2600); act(() => mic.opts.onPartial("delete the first three rows"));
    const early = inputs()[0];
    FakeSocket.last.emit({ type: "session_started", client_ref: early.client_ref, session_id: "e2" });
    act(() => mic.opts.onDone("delete the first three rows no wait just select them"));
    expect(FakeSocket.last.sent).toContainEqual({ type: "stop", session_id: "e2" });
    expect(inputs().at(-1)).toMatchObject({ text: "delete the first three rows no wait just select them" });
    expect(inputs().at(-1).doom_provisional).toBeUndefined();
    expect(FakeSocket.last.sent.some((m) => m.type === "doom_confirm")).toBe(false);
    now.mockRestore();
  });

  it("the shortcut again sends; nothing heard says so; a tap of a hold types", async () => {
    const desk = await ready();
    desk.fire({ type: "doom-listen", source: "shortcut" });
    await waitFor(() => expect(mic.opts).toBeTruthy());
    desk.fire({ type: "doom-send" });
    expect(mic.finish).toHaveBeenCalled();
    act(() => mic.opts.onDone(""));
    expect(screen.getByLabelText("What should I do?").placeholder).toMatch(/Didn't catch that/);
    mic.opts = null;
    desk.fire({ type: "doom-listen", source: "hold" });
    await waitFor(() => expect(mic.opts).toBeTruthy());
    desk.fire({ type: "doom-release", tap: true });
    expect(mic.cancel).toHaveBeenCalled();
    expect(desk.doomPanel.typing).toHaveBeenCalledWith(true);
  });

  it("muted, the shortcut opens typing; with no microphone it types too", async () => {
    const desk = await ready();
    fireEvent.click(screen.getByRole("button", { name: "Mute the microphone" }));
    expect(saveDoomSettings).toHaveBeenCalledWith({ listen: false });
    desk.fire({ type: "doom-listen", source: "shortcut" });
    expect(mic.opts).toBeNull();
    expect(desk.doomPanel.typing).toHaveBeenCalledWith(true);
    fireEvent.click(screen.getByRole("button", { name: "Unmute the microphone" }));
    mic.available = false;
    desk.fire({ type: "doom-listen", source: "shortcut" });
    await waitFor(() => expect(screen.getByLabelText("What should I do?").placeholder).toMatch(/microphone isn't available/));
  });

  it("takes an ask handed over by the wake word", async () => {
    const desk = await ready();
    desk.fire({ type: "doom-ask", text: "close this tab" });
    expect(inputs().at(-1)).toMatchObject({ text: "close this tab", origin: "doom" });
  });
});
