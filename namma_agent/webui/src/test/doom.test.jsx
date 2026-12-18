// Phase 26.2: Doom's panel — the run reducer and the /doom component (fake socket, fake shell).
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  approvalDetail, argHint, coinState, costLine, doomStep, elapsed, initialRun, isCarryOn, phaseLabel, providerLabel, reduceRun, runMessage,
  screenLine, shellPhase, startRun, stepLine, undoHint,
} from "../doom.js";
import { saveDoomSettings } from "../api.js";

vi.mock("../api.js", async (orig) => ({ ...(await orig()), fetchConfig: vi.fn(async () => ({ assistant_name: "Juno" })),
  fetchProviders: vi.fn(async () => ({ active: { type: "anthropic" }, providers: [{ id: "anthropic", label: "Anthropic" }] })),
  fetchDoomSettings: vi.fn(async () => ({ mode: "background", allow_drive: false })),
  saveDoomSettings: vi.fn(async () => ({ ok: true })) }));
const { default: DoomPanel } = await import("../components/DoomPanel.jsx");

const started = () => {
  const r = startRun("save this as list.txt", 1000);
  return reduceRun(r, { type: "session_started", client_ref: r.ref, session_id: "s1" });
};

describe("the run reducer", () => {
  it("starts a fresh chat for each ask and follows only its own events", () => {
    const r = startRun("  turn on dark mode ", 1000);
    expect(r.phase).toBe("thinking");
    expect(r.ask).toBe("turn on dark mode");
    expect(runMessage(r)).toEqual({ type: "user_input", text: "turn on dark mode", session_id: null, client_ref: r.ref, mode: "agent",
                                    origin: "doom", doom_mode: "background" });
    const s = reduceRun(r, { type: "session_started", client_ref: r.ref, session_id: "s9" });
    expect(s.sessionId).toBe("s9");
    expect(reduceRun(s, { type: "token", session_id: "other", text: "x" })).toBe(s);
    expect(reduceRun(initialRun, { type: "token", session_id: "s9", text: "x" })).toBe(initialRun);
  });

  it("one line per step, finished by call id", () => {
    let r = started();
    r = reduceRun(r, { type: "tool_started", session_id: "s1", tool: "desktop_click", call_id: "c1", args: { name: "Save" } });
    expect(r.phase).toBe("acting");
    expect(r.steps[0]).toMatchObject({ state: "running", line: "Desktop click: Save" });
    r = reduceRun(r, { type: "tool_finished", session_id: "s1", tool: "desktop_click", call_id: "c1", ok: true,
      summary: "Clicked Save in Notepad\nmore detail" });
    expect(r.steps[0]).toMatchObject({ state: "ok", line: "Clicked Save in Notepad" });
    r = reduceRun(r, { type: "tool_started", session_id: "s1", tool: "shell", call_id: "c2" });
    r = reduceRun(r, { type: "tool_finished", session_id: "s1", tool: "shell", call_id: "c2", ok: false });
    expect(r.steps[1]).toMatchObject({ state: "fail", line: "Shell — failed" });
  });

  it("needs you on an approval, back to thinking once answered", () => {
    let r = reduceRun(started(), { type: "approval_request", session_id: "s1", id: "a1", tool: "desktop_type", reason: "types into Notepad" });
    expect(r.phase).toBe("needs-you");
    expect(r.approval).toMatchObject({ id: "a1", tool: "desktop_type" });
    expect(coinState(r.phase)).toBe("waiting");
    r = reduceRun(r, { type: "approval_resolved", session_id: "s1", id: "a1" });
    expect(r.phase).toBe("thinking");
    expect(r.approval).toBeNull();
  });

  it("done: the summary, the cost, the elapsed time and an undo hint", () => {
    let r = reduceRun(started(), { type: "tool_started", session_id: "s1", tool: "write_file", call_id: "c1" });
    r = reduceRun(r, { type: "tool_finished", session_id: "s1", tool: "write_file", call_id: "c1", ok: true, undo: { hint: "delete list.txt" } });
    r = reduceRun(r, { type: "turn_result", session_id: "s1", content: "Saved list.txt.", cost_inr: 0.4231, __now: 8200 });
    expect(r.phase).toBe("done");
    expect(r.text).toBe("Saved list.txt.");
    expect(costLine(r)).toBe("₹0.42");
    expect(elapsed(r)).toBe("0:07");
    expect(undoHint(r)).toBe("delete list.txt");
    expect(shellPhase(r.phase)).toBe("closed");
    expect(costLine(reduceRun(started(), { type: "turn_usage", session_id: "s1", stats: { cost_inr: 1.5 } }))).toBe("₹1.50");
  });

  it("stop marks running steps stopped; errors say what happened", () => {
    let r = reduceRun(started(), { type: "tool_started", session_id: "s1", tool: "x", call_id: "c1" });
    r = reduceRun(r, { type: "stopped", session_id: "s1" });
    expect(r.phase).toBe("done");
    expect(phaseLabel(r)).toBe("Stopped.");
    expect(r.steps[0].state).toBe("stopped");
    // Late events after Stop don't bring the run back (seen live).
    const late = reduceRun(reduceRun(r, { type: "token", session_id: "s1", text: "Once" }), { type: "tool_started", session_id: "s1", tool: "y" });
    expect(late.phase).toBe("done");
    expect(late.steps).toHaveLength(1);
    expect(reduceRun(r, { type: "turn_result", session_id: "s1", content: "Partial." }).text).toBe("Partial.");
    const e = reduceRun(started(), { type: "error", session_id: "s1", message: "No model" });
    expect(e.phase).toBe("error");
    expect(e.error).toBe("No model");
  });

  it("the shell's view of each phase, and plain step words", () => {
    expect(["idle", "listening", "typing", "thinking", "acting", "paused", "needs-you", "done", "error"].map(shellPhase))
      .toEqual(["closed", "listening", "typing", "running", "running", "running", "running", "closed", "closed"]);
    expect(stepLine("open_app", { app: "notepad" }, "")).toBe("Open app: notepad");
    // Raw output never becomes a step line (seen live: a tool listing, a fetched page, an error dump).
    expect(stepLine("tool_search", { query: "time" }, 'Matching tools (run one with tool_call {"name": ...}):', "ok")).toBe("Tool search: time");
    expect(stepLine("read_url", { url: "https://timeapi.io/x" }, "[page: https://timeapi.io/x]", "ok")).toBe("Read url: https://timeapi.io/x");
    expect(stepLine("x", {}, "a".repeat(200), "ok")).toBe("X");
    expect(stepLine("get_weather", { city: "Mumbai" }, "Weather in Mumbai, India: overcast, 23.6°C", "ok")).toBe("Weather in Mumbai, India: overcast, 23.6°C");
    expect(stepLine("run_shell", { command: "date" }, "declined", "fail")).toBe("Run shell: date — you declined");
    expect(stepLine("fetch", {}, "ERROR: couldn't fetch", "fail")).toBe("Fetch — failed");
    expect(approvalDetail({ command: "Get-Date" })).toBe("Get-Date");
    expect(approvalDetail({ a: 1 })).toBe('{"a":1}');
    expect(approvalDetail(undefined)).toBe("");
  });
});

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
  const doomPanel = { hide: vi.fn(async () => {}), typing: vi.fn(async () => {}), state: vi.fn(async () => {}),
    resize: vi.fn(async () => {}), openFull: vi.fn(async () => true) };
  window.nammaDesktop = { doomPanel, onEvent: (cb) => { listener = cb; return () => { listener = null; }; } };
  return { doomPanel, fire: (ev) => act(() => listener?.(ev)) };
}

describe("what the panel says about the screen (26.4)", () => {
  it("Screen → provider once a picture of the screen went to the model", () => {
    let r = started();
    expect(screenLine(r, "Anthropic")).toBe("");
    r = reduceRun(r, { type: "tool_started", session_id: "s1", tool: "screen_look", call_id: "c1" });
    r = reduceRun(r, { type: "tool_finished", session_id: "s1", tool: "screen_look", call_id: "c1", ok: false });
    expect(r.screenSent).toBe(false);                     // a failed look sent nothing
    r = reduceRun(r, { type: "tool_started", session_id: "s1", tool: "screen_look", call_id: "c2" });
    r = reduceRun(r, { type: "tool_finished", session_id: "s1", tool: "screen_look", call_id: "c2", ok: true });
    expect(screenLine(r, "Anthropic")).toBe("Screen → Anthropic");
    expect(screenLine(r, "")).toBe("Screen → the model");
    expect(startRun("next").screenSent).toBe(false);      // each ask starts fresh
  });

  it("the provider's name from /api/providers", () => {
    expect(providerLabel({ active: { type: "nvidia" }, providers: [{ id: "nvidia", label: "NVIDIA" }] })).toBe("NVIDIA");
    expect(providerLabel({ active: { type: "custom" }, providers: [] })).toBe("custom");
    expect(providerLabel(null)).toBe("");
  });
});

describe("the panel", () => {
  beforeEach(() => { globalThis.WebSocket = FakeSocket; });
  afterEach(() => { delete window.nammaDesktop; vi.useRealTimers(); });

  async function ready() {
    const desk = fakeDesktop();
    render(<DoomPanel />);
    await waitFor(() => expect(FakeSocket.last?.readyState).toBe(1));
    return desk;
  }

  it("26.12: the first run shows what Doom does, how to stop and what leaves the PC, until Got it", async () => {
    window.localStorage.removeItem("doom.intro.seen");
    const desk = await ready();
    desk.fire({ type: "doom-open", source: "shortcut" });
    const card = await screen.findByRole("region", { name: "About Doom" });
    expect(card.textContent).toMatch(/Juno does what you ask/);
    expect(card.textContent).toMatch(/Guide points at things.*Background, the default.*Drive uses your real mouse/s);
    expect(card.textContent).toMatch(/press Esc twice/);
    expect(card.textContent).toMatch(/pictures of your screen, only while Juno works,\s+go to Anthropic/);
    fireEvent.click(screen.getByText("Got it"));
    expect(screen.queryByRole("region", { name: "About Doom" })).toBeNull();
    expect(window.localStorage.getItem("doom.intro.seen")).toBe("1");
  });

  it("opens for typing, sends with Enter and hands focus back", async () => {
    const desk = await ready();
    desk.fire({ type: "doom-open", source: "shortcut" });
    expect(desk.doomPanel.typing).toHaveBeenCalledWith(true);
    const box = await screen.findByLabelText("What should I do?");
    expect(box.placeholder).toMatch(/What should Juno do on your screen\?/);
    fireEvent.change(box, { target: { value: "turn on dark mode" } });
    fireEvent.submit(box.closest("form"));
    const sent = FakeSocket.last.sent.find((m) => m.type === "user_input");
    expect(sent).toMatchObject({ text: "turn on dark mode", session_id: null, mode: "agent" });
    expect(desk.doomPanel.typing).toHaveBeenLastCalledWith(false);
    await waitFor(() => expect(desk.doomPanel.state).toHaveBeenLastCalledWith("running"));
  });

  it("shows steps, asks for approval in place, stops, and hands off to the full chat", async () => {
    const desk = await ready();
    desk.fire({ type: "doom-open" });
    fireEvent.change(await screen.findByLabelText("What should I do?"), { target: { value: "save it" } });
    fireEvent.click(screen.getByRole("button", { name: "Go" }));
    const ref = FakeSocket.last.sent.find((m) => m.type === "user_input").client_ref;
    FakeSocket.last.emit({ type: "session_started", client_ref: ref, session_id: "s7" });
    FakeSocket.last.emit({ type: "tool_started", session_id: "s7", tool: "desktop_click", call_id: "c1" });
    FakeSocket.last.emit({ type: "tool_finished", session_id: "s7", tool: "desktop_click", call_id: "c1", ok: true, summary: "Clicked Save in Notepad" });
    expect(screen.getByText("Clicked Save in Notepad")).toBeTruthy();
    expect(screen.queryByText(/Screen →/)).toBeNull();
    FakeSocket.last.emit({ type: "tool_started", session_id: "s7", tool: "screen_look", call_id: "c2" });
    FakeSocket.last.emit({ type: "tool_finished", session_id: "s7", tool: "screen_look", call_id: "c2", ok: true, summary: "Looked" });
    expect(await screen.findByText("Screen → Anthropic")).toBeTruthy();
    FakeSocket.last.emit({ type: "approval_request", session_id: "s7", id: "a1", tool: "run_shell", args: { command: "Get-Date" } });
    expect(screen.getByText("Get-Date")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Allow once" }));
    expect(FakeSocket.last.sent.at(-1)).toEqual({ type: "approval_response", id: "a1", approved: true, scope: "once" });
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(FakeSocket.last.sent.at(-1)).toEqual({ type: "stop", session_id: "s7" });
    FakeSocket.last.emit({ type: "turn_result", session_id: "s7", content: "Saved.", cost_inr: 0.1 });
    expect(screen.getByText("Saved.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open in full chat" }));
    expect(desk.doomPanel.openFull).toHaveBeenCalledWith("s7");
    fireEvent.click(screen.getByRole("button", { name: "Again" }));
    expect(FakeSocket.last.sent.filter((m) => m.type === "user_input")).toHaveLength(2);
  });

  it("the shortcut again sends or stops; Esc clears, then minimises, never stops", async () => {
    const desk = await ready();
    desk.fire({ type: "doom-open" });
    const box = await screen.findByLabelText("What should I do?");
    fireEvent.change(box, { target: { value: "x" } });
    fireEvent.keyDown(box, { key: "Escape" });
    expect(box.value).toBe("");
    fireEvent.keyDown(box, { key: "Escape" });
    expect(desk.doomPanel.hide).toHaveBeenCalled();
    expect(FakeSocket.last.sent.some((m) => m.type === "stop")).toBe(false);
    fireEvent.change(box, { target: { value: "open notepad" } });
    desk.fire({ type: "doom-send" });
    expect(FakeSocket.last.sent.find((m) => m.type === "user_input")?.text).toBe("open notepad");
    const ref = FakeSocket.last.sent.find((m) => m.type === "user_input").client_ref;
    FakeSocket.last.emit({ type: "session_started", client_ref: ref, session_id: "s8" });
    desk.fire({ type: "doom-stop" });
    expect(FakeSocket.last.sent.at(-1)).toEqual({ type: "stop", session_id: "s8" });
  });

  it("a hold with nothing heard says so and closes after 3 s unless you type", async () => {
    const desk = await ready();
    vi.useFakeTimers();
    desk.fire({ type: "doom-nothing" });
    expect(screen.getByLabelText("What should I do?").placeholder).toMatch(/Didn't catch that/);
    act(() => { vi.advanceTimersByTime(3100); });
    expect(desk.doomPanel.hide).toHaveBeenCalled();
  });

  it("the Done card folds back to the bar after 8 s", async () => {
    const desk = await ready();
    desk.fire({ type: "doom-open" });
    fireEvent.change(await screen.findByLabelText("What should I do?"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Go" }));
    const ref = FakeSocket.last.sent.find((m) => m.type === "user_input").client_ref;
    vi.useFakeTimers();
    FakeSocket.last.emit({ type: "session_started", client_ref: ref, session_id: "s3" });
    FakeSocket.last.emit({ type: "turn_result", session_id: "s3", content: "All done." });
    expect(screen.getByText("All done.")).toBeTruthy();
    act(() => { vi.advanceTimersByTime(8100); });
    expect(screen.queryByText("All done.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(screen.getByText("All done.")).toBeTruthy();
  });
});

describe("paused because you took over (26.6)", () => {
  it("pauses a live run, keeps steps coming, and goes back where it was on resume", () => {
    let r = reduceRun(started(), { type: "tool_started", session_id: "s1", tool: "desktop_point", call_id: "c1" });
    r = reduceRun(r, { type: "doom_pause", session_id: null, paused: true, reason: "you clicked" });
    expect(r.phase).toBe("paused");
    expect(phaseLabel(r)).toBe("Paused — you're using the computer");
    expect(shellPhase(r.phase)).toBe("running");          // the shortcut still stops
    r = reduceRun(r, { type: "tool_started", session_id: "s1", tool: "desktop_point", call_id: "c2" });
    r = reduceRun(r, { type: "token", session_id: "s1", text: "Waiting" });
    expect(r.phase).toBe("paused");
    expect(r.steps).toHaveLength(2);
    r = reduceRun(r, { type: "doom_pause", session_id: null, paused: false, reason: "resume" });
    expect(r.phase).toBe("acting");
  });

  it("an idle or finished panel ignores pauses; Stop ends a paused run", () => {
    expect(reduceRun(initialRun, { type: "doom_pause", paused: true }).phase).toBe("idle");
    const done = reduceRun(started(), { type: "turn_result", session_id: "s1", content: "ok" });
    expect(reduceRun(done, { type: "doom_pause", paused: true }).phase).toBe("done");
    const p = reduceRun(started(), { type: "doom_pause", paused: true, reason: "you pressed a key" });
    expect(reduceRun(p, { type: "stopped", session_id: "s1" }).phase).toBe("done");
  });

  it("carry on, go on, continue and resume resume; other asks don't", () => {
    for (const t of ["carry on", "Carry on.", "go on", "ok, continue", "please resume", "keep going!"]) expect(isCarryOn(t)).toBe(true);
    for (const t of ["carry on with the email", "stop", "open notepad", ""]) expect(isCarryOn(t)).toBe(false);
  });
});

describe("the panel while paused (26.6)", () => {
  beforeEach(() => { globalThis.WebSocket = FakeSocket; });
  afterEach(() => { delete window.nammaDesktop; });

  it("shows Resume, which tells the backend; Stop still stops", async () => {
    const desk = fakeDesktop();
    render(<DoomPanel />);
    await waitFor(() => expect(FakeSocket.last?.readyState).toBe(1));
    desk.fire({ type: "doom-open" });
    fireEvent.change(await screen.findByLabelText("What should I do?"), { target: { value: "fill the form" } });
    fireEvent.click(screen.getByRole("button", { name: "Go" }));
    const ref = FakeSocket.last.sent.find((m) => m.type === "user_input").client_ref;
    FakeSocket.last.emit({ type: "session_started", client_ref: ref, session_id: "s9" });
    FakeSocket.last.emit({ type: "doom_pause", session_id: null, paused: true, reason: "you clicked" });
    expect(await screen.findByText("Paused — you're using the computer")).toBeTruthy();
    expect(screen.getByText(/Resume when you're done/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Resume" }));
    expect(FakeSocket.last.sent.at(-1)).toEqual({ type: "doom_resume" });
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(FakeSocket.last.sent.at(-1)).toEqual({ type: "stop", session_id: "s9" });
    FakeSocket.last.emit({ type: "doom_pause", session_id: null, paused: false, reason: "resume" });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Resume" })).toBeNull());
  });
});

describe("26.7: the Doom loop in the panel", () => {
  beforeEach(() => { globalThis.WebSocket = FakeSocket; });
  afterEach(() => { delete window.nammaDesktop; });

  it("words a doom_do batch as its steps", () => {
    expect(doomStep({ do: "click", mark: 4, label: "Save" })).toBe("click #4 Save");
    expect(doomStep({ do: "type", text: "hello", mark: 2 })).toBe("type “hello” #2");
    expect(doomStep({ do: "press", key: "ctrl+s" })).toBe("press ctrl+s");
    const steps = [{ do: "click", mark: 1 }, { do: "wait", ms: 200 }, { do: "open", app: "notepad" }, { do: "press", key: "enter" }];
    expect(argHint({ steps })).toBe("click #1, wait 200 ms, open notepad +1");
    expect(stepLine("doom_do", { steps: steps.slice(0, 1) }, "", "running")).toBe("Doom do: click #1");
    expect(argHint({ summary: "Dark mode is on." })).toBe("Dark mode is on.");
  });

  it("sends the mode with the ask and shows budget notices", () => {
    const r = startRun("fill the form", 1000, "guide");
    expect(runMessage(r)).toMatchObject({ origin: "doom", doom_mode: "guide" });
    const s = reduceRun({ ...r, sessionId: "s1" }, { type: "doom_notice", session_id: "s1", text: "This run has used half of its time." });
    expect(s.steps.at(-1)).toMatchObject({ line: "This run has used half of its time.", state: "ok" });
    expect(reduceRun({ ...r, sessionId: "s1" }, { type: "doom_notice", session_id: "s2", text: "x" }).steps).toHaveLength(0);
  });

  it("asks once before Drive mode, then sends asks in Drive", async () => {
    const desk = fakeDesktop();
    render(<DoomPanel />);
    await waitFor(() => expect(FakeSocket.last?.readyState).toBe(1));
    desk.fire({ type: "doom-open", source: "shortcut" });
    const drive = await screen.findByRole("radio", { name: /^Drive/ });
    fireEvent.click(drive);
    expect(drive.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: "Allow Drive mode" }));
    expect(saveDoomSettings).toHaveBeenCalledWith({ allow_drive: true, mode: "drive" });
    await waitFor(() => expect(screen.getByRole("radio", { name: /^Drive/ }).getAttribute("aria-checked")).toBe("true"));
    const box = screen.getByLabelText("What should I do?");
    fireEvent.change(box, { target: { value: "fill the form" } });
    fireEvent.submit(box.closest("form"));
    expect(FakeSocket.last.sent.find((m) => m.type === "user_input")).toMatchObject({ origin: "doom", doom_mode: "drive" });
  });
});
