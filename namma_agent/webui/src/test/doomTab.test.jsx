// Phase 26.12: Settings → Doom (runs, model, limits), "Check my setup" and the panel's first-run card.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchDoomSettings: vi.fn(),
  saveDoomSettings: vi.fn(async (c) => ({ ok: true, ...c })),
  runDoomCheck: vi.fn(),
  fetchDoomCheckCost: vi.fn(),
}));
vi.mock("../api.js", async (orig) => ({ ...(await orig()), ...api }));

const { DoomTab, doomModelOptions, micResult } = await import("../components/settings/DoomTab.jsx");
const { introSeen, markIntroSeen } = await import("../components/DoomPanel.jsx");

const SETTINGS = {
  mode: "background", allow_drive: false, action_speed: "balanced", model: "", max_steps: 60, max_minutes: 15,
  max_cost_inr: 25, listen: true, speak: false, private: false, blocked_apps: [], only_apps: [],
  models: [{ id: "a", label: "Seer", vision: "yes", why: "" }, { id: "b", label: "Blind", vision: "no", why: "can't see pictures" },
           { id: "c", label: "New", vision: "unknown", why: "" }],
};

beforeEach(() => {
  api.fetchDoomSettings.mockResolvedValue({ ...SETTINGS });
  api.saveDoomSettings.mockClear();
  api.runDoomCheck.mockReset();
  api.fetchDoomCheckCost.mockReset();
});
afterEach(() => { delete window.nammaDesktop; });

describe("Settings → Doom", () => {
  it("offers only models that can see pictures, and says why the others aren't", () => {
    expect(doomModelOptions(SETTINGS.models).map((o) => o.label))
      .toEqual(["Same as the chat", "Seer", "New (checked on first use)"]);
  });

  it("shows the run settings and saves each change", async () => {
    render(<DoomTab />);
    const model = await screen.findByLabelText("Model for Doom");
    expect(within(model).queryByText("Blind")).toBeNull();
    expect(screen.getByText(/Not offered: Blind \(can't see pictures\)/)).toBeTruthy();
    fireEvent.change(model, { target: { value: "a" } });
    expect(api.saveDoomSettings).toHaveBeenLastCalledWith({ model: "a" });
    fireEvent.change(screen.getByLabelText("Action speed"), { target: { value: "fast" } });
    expect(api.saveDoomSettings).toHaveBeenLastCalledWith({ action_speed: "fast" });
    fireEvent.change(screen.getByLabelText("Default mode"), { target: { value: "guide" } });
    expect(api.saveDoomSettings).toHaveBeenLastCalledWith({ mode: "guide" });
    const steps = screen.getByLabelText("Most actions in a run");
    fireEvent.change(steps, { target: { value: "9000" } });
    fireEvent.blur(steps);
    expect(api.saveDoomSettings).toHaveBeenLastCalledWith({ max_steps: 500 });     // kept within 1–500
    // Outside the desktop app it says where Doom works.
    expect(screen.getByText(/Doom works in the desktop app on Windows/)).toBeTruthy();
  });

  it("shows a save that the server refused", async () => {
    api.saveDoomSettings.mockResolvedValueOnce({ ok: false, error: "action_speed must be one of …" });
    render(<DoomTab />);
    fireEvent.change(await screen.findByLabelText("Action speed"), { target: { value: "fast" } });
    expect(await screen.findByText("action_speed must be one of …")).toBeTruthy();
  });
});

describe("Check my setup", () => {
  it("runs the PC's parts through the desktop app and lists each with its fix", async () => {
    const check = vi.fn(async () => ({ ok: false, results: [
      { id: "displays", status: "ok", title: "Screen capture", detail: "The display captured." },
      { id: "input", status: "fail", title: "Typing (real keyboard input)", detail: "Stopped: you moved the mouse.", fix: "Leave the mouse alone." },
    ] }));
    window.nammaDesktop = { doom: { check, settings: vi.fn(async () => null) } };
    render(<DoomTab />);
    fireEvent.click(await screen.findByText("Check my setup", { selector: "button" }));
    const list = await screen.findByLabelText("Setup check results");
    expect(check).toHaveBeenCalledWith(null);
    expect(api.runDoomCheck).not.toHaveBeenCalled();                  // the PC's parts ran on the PC
    expect(within(list).getByText("Screen capture")).toBeTruthy();
    expect(within(list).getByText("Leave the mouse alone.")).toBeTruthy();
    await waitFor(() => expect(within(list).getByText("Microphone")).toBeTruthy());   // the browser's part
  });

  it("asks before the paid model test, with its price, and runs it only on Send", async () => {
    api.fetchDoomCheckCost.mockResolvedValue({ label: "NVIDIA NIM", model: "seer", inr: 0.42, local: false });
    api.runDoomCheck.mockResolvedValue({ ok: true, results: [
      { id: "model", status: "ok", title: "Doom's model sees pictures", detail: "seer clicked the right place." }] });
    render(<DoomTab />);
    fireEvent.click(await screen.findByText("Test Doom's model"));
    const ask = await screen.findByRole("alert", { name: "Model test cost" });
    expect(ask.textContent).toMatch(/one test picture \(not your screen\) to NVIDIA NIM \(seer\): about ₹0.42/);
    expect(api.runDoomCheck).not.toHaveBeenCalled();
    fireEvent.click(within(ask).getByText("Cancel"));
    expect(screen.queryByRole("alert", { name: "Model test cost" })).toBeNull();
    fireEvent.click(screen.getByText("Test Doom's model"));
    fireEvent.click(within(await screen.findByRole("alert", { name: "Model test cost" })).getByText("Send it"));
    expect(await screen.findByText("Doom's model sees pictures")).toBeTruthy();
    expect(api.runDoomCheck).toHaveBeenCalledWith(["model"]);
  });

  it("26.13: a caveat shows as a note with its fix, and the admin limit is stated", async () => {
    window.nammaDesktop = { doom: { settings: vi.fn(async () => null), check: vi.fn(async () => ({ ok: true, results: [
      { id: "platform", status: "warn", title: "Windows version", detail: "Windows build 18363.", fix: "Update to Windows 10 2004 or later." },
    ] })) } };
    render(<DoomTab />);
    expect(await screen.findByText(/running as administrator/)).toBeTruthy();
    fireEvent.click(screen.getByText("Check my setup", { selector: "button" }));
    const list = await screen.findByLabelText("Setup check results");
    expect(within(list).getByLabelText("warn").textContent).toBe("!");
    expect(within(list).getByText("Update to Windows 10 2004 or later.")).toBeTruthy();
  });

  it("reads the mic level", () => {
    expect(micResult(null).status).toBe("skip");
    expect(micResult(0.001).status).toBe("fail");
    expect(micResult(0.2)).toMatchObject({ status: "ok", detail: "Heard you (level 20 %)." });
  });
});

describe("the panel's first-run card", () => {
  it("shows until Got it", () => {
    window.localStorage.removeItem("doom.intro.seen");
    expect(introSeen()).toBe(false);
    markIntroSeen();
    expect(introSeen()).toBe(true);
  });
});
