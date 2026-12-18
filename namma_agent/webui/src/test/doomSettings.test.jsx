// Phase 26.1: Settings → Behavior → Doom (the shortcut, press or hold, the AltGr note).
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const { DoomShortcutSettings } = await import("../components/settings/BehaviorTab.jsx");

const base = {
  enabled: true, shortcut: "CommandOrControl+Alt+Space", trigger: "toggle", defaultShortcut: "CommandOrControl+Alt+Space",
  registered: { ok: true, accelerator: "CommandOrControl+Alt+Space" }, current: { ok: true, accelerator: "CommandOrControl+Alt+Space" },
  suggestions: ["CommandOrControl+Shift+Alt+Space", "Alt+Shift+D"], moved: null, altgr: null,
  hold: { available: true, why: "" },
};

function desk(settings, set) {
  window.nammaDesktop = { doom: { settings: vi.fn(async () => settings), set: vi.fn(set || (async () => settings)) } };
  return window.nammaDesktop.doom;
}

afterEach(() => { delete window.nammaDesktop; });

describe("Doom shortcut settings", () => {
  it("is hidden outside the desktop app", () => {
    const { container } = render(<DoomShortcutSettings />);
    expect(container.textContent).toBe("");
  });

  it("off: only the switch shows, and turning it on calls the shell", async () => {
    const api = desk({ ...base, enabled: false, current: { ok: false, accelerator: "CommandOrControl+Alt+Space", error: "off" } });
    render(<DoomShortcutSettings />);
    const label = await screen.findByText("Turn on Doom's shortcut");
    expect(screen.queryByText("How the shortcut works")).toBeNull();
    fireEvent.click(label.parentElement.querySelector("button"));
    await waitFor(() => expect(api.set).toHaveBeenCalledWith({ enabled: true }));
  });

  it("explains a chord Quick Ask holds and offers a free one", async () => {
    const api = desk(base, async ({ shortcut }) => ({ ...base,
      registered: { ok: false, accelerator: shortcut, error: "used-by-quick-ask" } }));
    render(<DoomShortcutSettings />);
    expect(await screen.findByText("CommandOrControl+Alt+Space starts Doom.")).toBeTruthy();
    fireEvent.change(screen.getByDisplayValue("CommandOrControl+Alt+Space"), { target: { value: "Alt+Space" } });
    fireEvent.click(screen.getByRole("button", { name: "Use it" }));
    expect(await screen.findByText(/Alt\+Space can't be used: Quick Ask uses it\. Try CommandOrControl\+Shift\+Alt\+Space or Alt\+Shift\+D\./)).toBeTruthy();
    expect(api.set).toHaveBeenCalledWith({ shortcut: "Alt+Space" });
  });

  it("switches to hold to talk, and greys it out with the reason when it isn't available", async () => {
    const api = desk(base);
    const { unmount } = render(<DoomShortcutSettings />);
    fireEvent.click(await screen.findByLabelText("Hold to talk, release to send"));
    await waitFor(() => expect(api.set).toHaveBeenCalledWith({ trigger: "hold" }));
    unmount();
    desk({ ...base, hold: { available: false, why: "Hold to talk needs the agent on this computer." } });
    render(<DoomShortcutSettings />);
    expect((await screen.findByLabelText("Hold to talk, release to send")).disabled).toBe(true);
    expect(screen.getByText("Hold to talk needs the agent on this computer.")).toBeTruthy();
  });

  it("warns about AltGr and switches to a layout-safe chord in one click", async () => {
    const api = desk({ ...base, altgr: { layout: "40094009" } });
    render(<DoomShortcutSettings />);
    expect(await screen.findByText(/AltGr with this key types a character/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Use CommandOrControl+Shift+Alt+Space instead" }));
    await waitFor(() => expect(api.set).toHaveBeenCalledWith({ shortcut: "CommandOrControl+Shift+Alt+Space" }));
  });

  it("says why Doom moved when Quick Ask already had its chord", async () => {
    desk({ ...base, moved: { from: "CommandOrControl+Alt+Space", reason: "quick-ask-had-it" },
      current: { ok: true, accelerator: "CommandOrControl+Alt+D" } });
    render(<DoomShortcutSettings />);
    expect(await screen.findByText(/Quick Ask already uses CommandOrControl\+Alt\+Space, so Doom moved to CommandOrControl\+Alt\+D\./)).toBeTruthy();
  });
});
