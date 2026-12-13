import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthGate } from "../App.jsx";
import { AccessKey } from "../components/settings/DevicesTab.jsx";
import { looksLikePairingCode } from "../api.js";

afterEach(() => { vi.restoreAllMocks(); localStorage.clear(); });

describe("signing in without the master key", () => {
  it("tells codes from keys", () => {
    expect(looksLikePairingCode("K7QM-3XPD")).toBe(true);
    expect(looksLikePairingCode("k7qm3xpd")).toBe(true);
    expect(looksLikePairingCode("nmd_abcdefghijklmnop")).toBe(false);
    expect(looksLikePairingCode("a-long-master-token-value")).toBe(false);
  });

  it("a sign-in code links this browser and keeps its own key", async () => {
    const reload = vi.fn();
    Object.defineProperty(window, "location", { value: { ...window.location, reload }, writable: true });
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ ok: true, token: "nmd_browserkey" }), { status: 200 }));
    render(<AuthGate />);
    act(() => { window.dispatchEvent(new Event("namma-auth-required")); });
    fireEvent.change(screen.getByLabelText("Sign-in code or access key"), { target: { value: "K7QM-3XPD" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/devices/pair");
    expect(JSON.parse(init.body)).toMatchObject({ code: "K7QM-3XPD", platform: "web" });
    expect(localStorage.getItem("namma_auth_token")).toBe("nmd_browserkey");
  });

  it("a wrong code says so", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ ok: false, error: "That code expired or was already used." }), { status: 400 }));
    render(<AuthGate />);
    act(() => { window.dispatchEvent(new Event("namma-auth-required")); });
    fireEvent.change(screen.getByLabelText("Sign-in code or access key"), { target: { value: "AAAA-BBBB" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/expired/);
  });
});

describe("Access key panel", () => {
  it("shows the key masked, reveals it on request", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(
      { kind: "device", key: "nmd_thisdevicekey", device: { name: "Desktop" } }), { status: 200 }));
    render(<AccessKey />);
    const box = await screen.findByTestId("access-key");
    expect(box.textContent).not.toMatch(/nmd_/);
    expect(screen.getByText(/This app's own key \(Desktop\)/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show" }));
    expect(box.textContent).toBe("nmd_thisdevicekey");
  });

  it("is hidden when this app needs no key", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ kind: "local", key: "" }), { status: 200 }));
    const { container } = render(<AccessKey />);
    await new Promise((r) => setTimeout(r, 20));
    expect(container.textContent).toBe("");
  });
});

describe("hosted agent update", async () => {
  const { describeUpdate, isFollowable } = await import("../updateProgress.js");
  it("describes a server updating itself", () => {
    expect(isFollowable({ managed_by: "server", status: "running" })).toBe(true);
    expect(describeUpdate({ managed_by: "server", status: "running", latest: "2.6.0" }).label)
      .toMatch(/Updating the agent on your server to 2\.6\.0/);
    expect(describeUpdate({ managed_by: "server", status: "done", current: "2.6.0" }).done).toBe(true);
    expect(describeUpdate({ managed_by: "server", status: "error", error: "stopped at 'install packages'" }).failed).toBe(true);
  });
});
