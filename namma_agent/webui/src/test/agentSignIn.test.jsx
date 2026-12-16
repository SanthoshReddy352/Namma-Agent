// BUG-38/39: Settings → Browser opens a site in the agent's own browser and the live
// view, so you can sign in there even while it runs hidden.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

const openAgentBrowser = vi.fn();
vi.mock("../api.js", () => ({
  openAgentBrowser: (...a) => openAgentBrowser(...a),
  fetchAutostart: vi.fn(() => Promise.resolve(null)),
  setAutostart: vi.fn(),
}));

import { AgentSignIn } from "../components/settings/BehaviorTab.jsx";

describe("AgentSignIn", () => {
  beforeEach(() => openAgentBrowser.mockReset());

  it("opens the site in the agent's browser and shows the live view", async () => {
    openAgentBrowser.mockResolvedValue({ ok: true, url: "https://swiggy.com", note: "" });
    const opened = vi.fn();
    window.addEventListener("namma-open-live-browser", opened);
    render(<AgentSignIn />);
    fireEvent.change(screen.getByLabelText("Site to sign in to"), { target: { value: " swiggy.com " } });
    fireEvent.click(screen.getByText("Open"));
    expect(openAgentBrowser).toHaveBeenCalledWith("swiggy.com");
    await waitFor(() => expect(opened).toHaveBeenCalled());
    expect(screen.getByRole("status").textContent).toMatch(/Take over, sign in, then Hand back/);
    window.removeEventListener("namma-open-live-browser", opened);
  });

  it("says why when it is the blank fallback or fails", async () => {
    openAgentBrowser.mockResolvedValueOnce({ ok: true, note: "The agent's chrome profile is already open in another program" });
    render(<AgentSignIn />);
    fireEvent.click(screen.getByText("Open"));
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/already open in another program/));
    openAgentBrowser.mockResolvedValueOnce({ detail: "The agent's browser needs Playwright" });
    fireEvent.click(screen.getByText("Open"));
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/needs Playwright/));
  });
});
