// Every Settings section must render (a missing import once blanked the whole
// window on Appearance). Each section is mounted with empty server replies;
// none may throw or trip the error boundary.
import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import Settings from "../components/Settings.jsx";
import { SETTINGS_TABS, sectionSlug } from "../settingsSections.js";

const reply = (url) => {
  const u = String(url);
  if (u.startsWith("/api/settings")) return { config: {}, env_set: {} };
  return {};
};

afterEach(() => vi.restoreAllMocks());

describe("Settings sections", () => {
  it.each(SETTINGS_TABS)("%s renders without crashing", async (tab) => {
    vi.spyOn(globalThis, "fetch").mockImplementation((url) => Promise.resolve({
      ok: true, status: 200, headers: { get: () => "application/json" }, json: async () => reply(url), text: async () => "",
    }));
    const err = vi.spyOn(console, "error").mockImplementation(() => {});
    await act(async () => {
      render(<Settings section={sectionSlug(tab)} onClose={() => {}} theme="light" themeName="default"
                       onThemeToggle={() => {}} onThemeNameChange={() => {}} />);
    });
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(err.mock.calls.filter((c) => String(c[0]).includes("render failed"))).toEqual([]);
  });
});

// The assistant's display name is configurable (`assistant.name` in
// config.yaml); user-facing copy must use it, never the hard-coded default.
describe("Settings hints use the configured assistant name", () => {
  const namedReply = (url) => {
    const u = String(url);
    if (u.startsWith("/api/settings")) {
      return { config: { assistant: { name: "Aria" } }, env_set: {} };
    }
    return {};
  };
  const mount = async (tab) => {
    vi.spyOn(globalThis, "fetch").mockImplementation((url) => Promise.resolve({
      ok: true, status: 200, headers: { get: () => "application/json" }, json: async () => namedReply(url), text: async () => "",
    }));
    await act(async () => {
      render(<Settings section={sectionSlug(tab)} onClose={() => {}} theme="light" themeName="default"
                       onThemeToggle={() => {}} onThemeNameChange={() => {}} />);
    });
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  };

  it("Messaging: Telegram hint names the configured assistant", async () => {
    await mount("Messaging");
    expect(screen.getByText("Chat with Aria from your phone (outbound + inbound). Stored in .env.")).toBeTruthy();
  });

  it("Learning: weekly self-review hint names the configured assistant", async () => {
    await mount("Learning");
    expect(screen.getByText(/Once a week Aria mines its own sessions/)).toBeTruthy();
  });
});

describe("narrow windows", () => {
  it("useNarrow follows the media query", async () => {
    const { renderHook } = await import("@testing-library/react");
    const { useNarrow } = await import("../useNarrow.js");
    const orig = window.matchMedia;
    window.matchMedia = (q) => ({ matches: q === "(max-width: 639px)", media: q, addEventListener() {}, removeEventListener() {} });
    try {
      expect(renderHook(() => useNarrow()).result.current).toBe(true);
      expect(renderHook(() => useNarrow(400)).result.current).toBe(false);
    } finally { window.matchMedia = orig; }
  });
});

describe("Settings on a narrow window", () => {
  it("swaps the section list for a picker that changes the section", async () => {
    const orig = window.matchMedia;
    window.matchMedia = (q) => ({ matches: q.includes("max-width"), media: q, addEventListener() {}, removeEventListener() {} });
    vi.spyOn(globalThis, "fetch").mockImplementation((url) => Promise.resolve({
      ok: true, status: 200, headers: { get: () => "application/json" }, json: async () => reply(url), text: async () => "",
    }));
    const onSectionChange = vi.fn();
    try {
      await act(async () => {
        render(<Settings section="connectors" onSectionChange={onSectionChange} onClose={() => {}} theme="light"
                         themeName="default" onThemeToggle={() => {}} onThemeNameChange={() => {}} />);
      });
      expect(screen.queryByRole("navigation", { name: "Settings sections" })).toBeNull();
      const picker = screen.getByLabelText("Settings section");
      expect(picker.value).toBe("Connectors");
      const { fireEvent } = await import("@testing-library/react");
      fireEvent.change(picker, { target: { value: "Vault" } });
      expect(onSectionChange).toHaveBeenCalledWith(sectionSlug("Vault"));
    } finally { window.matchMedia = orig; }
  });
});

describe("Sidebar on a narrow window", () => {
  it("starts collapsed below 768px without changing the saved pin, and still opens", async () => {
    const orig = window.matchMedia;
    window.matchMedia = (q) => ({ matches: q.includes("max-width: 767px"), media: q, addEventListener() {}, removeEventListener() {} });
    localStorage.setItem("namma-sidebar-pinned", "true");
    const { MemoryRouter } = await import("react-router-dom");
    const Sidebar = (await import("../components/Sidebar.jsx")).default;
    const onCollapsedChange = vi.fn();
    try {
      const { container } = render(<MemoryRouter><Sidebar sessions={[]} onCollapsedChange={onCollapsedChange} /></MemoryRouter>);
      const aside = container.querySelector("aside");
      expect(aside.dataset.expanded).toBe("false");
      expect(onCollapsedChange).toHaveBeenLastCalledWith(true);
      await act(async () => { window.dispatchEvent(new Event("namma-toggle-sidebar")); });
      expect(aside.dataset.expanded).toBe("true");
      expect(localStorage.getItem("namma-sidebar-pinned")).toBe("true");
    } finally { window.matchMedia = orig; }
  });
});
