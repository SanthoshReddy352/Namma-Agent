// Phase 26.10: the once-per-provider card, "Screen → this PC", and the Privacy section.
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { destinationLabel, initialRun, reduceRun, screenLine, startRun } from "../doom.js";

const consent = vi.fn(async (provider, allow) => ({ ok: true, consent: allow ? { [provider]: "2026-12-18" } : {} }));
let destination = { key: "anthropic", label: "Anthropic (Claude)", local: false, consent: false };
vi.mock("../api.js", async (orig) => ({ ...(await orig()), fetchConfig: vi.fn(async () => ({ assistant_name: "Juno" })),
  fetchProviders: vi.fn(async () => ({ providers: [] })),
  fetchDoomSettings: vi.fn(async () => ({ mode: "background", consent: { "openai_compat@llm.example.org": "2026-12-01" } })),
  fetchDoomDestination: vi.fn(async () => destination),
  saveDoomConsent: (...a) => consent(...a),
  saveDoomSettings: vi.fn(async () => ({ ok: true })) }));
const { default: DoomPanel } = await import("../components/DoomPanel.jsx");
const { DoomPrivacy } = await import("../components/settings/SecurityTab.jsx");

describe("where the pictures go", () => {
  it("labels a model on this PC and a cloud provider", () => {
    expect(destinationLabel({ key: "local", label: "this PC", local: true })).toBe("this PC");
    expect(destinationLabel({ key: "anthropic", label: "Anthropic (Claude)", local: false })).toBe("Anthropic (Claude)");
    expect(destinationLabel(null)).toBe("");
    // 26.11: a hosted brain — the pictures pass through the user's server.
    expect(destinationLabel({ label: "NVIDIA NIM", local: false, via_server: true })).toBe("your server → NVIDIA NIM");
    expect(destinationLabel({ label: "this PC", local: true, via_server: true })).toBe("your server");
    const sent = { ...startRun("x"), screenSent: true };
    expect(screenLine(sent, "this PC")).toBe("Screen → this PC");
    expect(screenLine(sent, "Anthropic (Claude)")).toBe("Screen → Anthropic (Claude)");
  });

  it("keeps the consent ask in the run's state", () => {
    let r = { ...startRun("dark mode", 1000), sessionId: "s1" };
    r = reduceRun(r, { type: "doom_consent", session_id: "s1", provider: "anthropic", label: "Anthropic", text: "Juno will send…" });
    expect(r.consent).toEqual({ provider: "anthropic", label: "Anthropic", text: "Juno will send…" });
    expect(reduceRun(r, { type: "doom_consent", session_id: "s2", provider: "x" })).toBe(r);    // another chat
    expect(initialRun.consent).toBeNull();
  });
});

class FakeSocket {
  static last = null;
  constructor() { this.sent = []; this.readyState = 0; FakeSocket.last = this; setTimeout(() => { this.readyState = 1; this.onopen?.(); }, 0); }
  send(s) { this.sent.push(JSON.parse(s)); }
  close() { this.readyState = 3; }
  emit(msg) { act(() => { this.onmessage?.({ data: JSON.stringify(msg) }); }); }
}

describe("the panel", () => {
  let listener = null;
  beforeEach(() => {
    consent.mockClear();
    globalThis.WebSocket = FakeSocket;
    const doomPanel = { hide: vi.fn(async () => {}), typing: vi.fn(async () => {}), state: vi.fn(async () => {}),
      resize: vi.fn(async () => {}), openFull: vi.fn(async () => true) };
    window.nammaDesktop = { doomPanel, onEvent: (cb) => { listener = cb; return () => { listener = null; }; } };
  });
  afterEach(() => { delete window.nammaDesktop; });

  it("asks once, saves the OK for that provider, and sends the ask again", async () => {
    render(<DoomPanel />);
    await waitFor(() => expect(FakeSocket.last?.readyState).toBe(1));
    act(() => listener({ type: "doom-open" }));
    fireEvent.change(screen.getByLabelText("What should I do?"), { target: { value: "turn on dark mode" } });
    fireEvent.submit(screen.getByLabelText("What should I do?").closest("form"));
    const ask = FakeSocket.last.sent.find((m) => m.type === "user_input");
    FakeSocket.last.emit({ type: "session_started", client_ref: ask.client_ref, session_id: "s1" });
    FakeSocket.last.emit({ type: "doom_consent", session_id: "s1", provider: "anthropic", label: "Anthropic",
                           text: "Juno will send pictures of your screen to Anthropic while Doom works." });
    FakeSocket.last.emit({ type: "turn_result", session_id: "s1", content: "Juno will send pictures of your screen to Anthropic while Doom works." });
    const card = await screen.findByRole("alert", { name: "Screen pictures" });
    expect(card.textContent).toContain("pictures of your screen to Anthropic");
    fireEvent.click(screen.getByText("Allow for Anthropic"));
    await waitFor(() => expect(consent).toHaveBeenCalledWith("anthropic", true));
    await waitFor(() => expect(FakeSocket.last.sent.filter((m) => m.type === "user_input")).toHaveLength(2));
    expect(FakeSocket.last.sent.filter((m) => m.type === "user_input")[1].text).toBe("turn on dark mode");
    expect(screen.queryByRole("alert", { name: "Screen pictures" })).toBeNull();
  });

  it("'Not now' sends nothing and saves nothing", async () => {
    render(<DoomPanel />);
    await waitFor(() => expect(FakeSocket.last?.readyState).toBe(1));
    act(() => listener({ type: "doom-open" }));
    fireEvent.change(screen.getByLabelText("What should I do?"), { target: { value: "scroll the page" } });
    fireEvent.submit(screen.getByLabelText("What should I do?").closest("form"));
    const ask = FakeSocket.last.sent.find((m) => m.type === "user_input");
    FakeSocket.last.emit({ type: "session_started", client_ref: ask.client_ref, session_id: "s9" });
    FakeSocket.last.emit({ type: "doom_consent", session_id: "s9", provider: "openai", label: "OpenAI", text: "…to OpenAI…" });
    fireEvent.click(await screen.findByText("Not now"));
    expect(consent).not.toHaveBeenCalled();
    expect(FakeSocket.last.sent.filter((m) => m.type === "user_input")).toHaveLength(1);
  });
});

describe("Settings → Security: Doom and your screen", () => {
  it("says what's sent and kept, names the destination, and forgets a provider", async () => {
    destination = { key: "local", label: "this PC", local: true, consent: true };
    render(<DoomPrivacy />);
    expect(await screen.findByText("this PC")).toBeTruthy();
    expect(screen.getByText(/dropped when each run ends/)).toBeTruthy();
    expect(screen.getByText(/Never to a fallback provider/)).toBeTruthy();
    expect(await screen.findByText("openai_compat@llm.example.org")).toBeTruthy();
    fireEvent.click(screen.getByText("Forget"));
    await waitFor(() => expect(consent).toHaveBeenCalledWith("openai_compat@llm.example.org", false));
    await waitFor(() => expect(screen.getByText("None yet.")).toBeTruthy());
  });
});
