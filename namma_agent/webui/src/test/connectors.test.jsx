// Phase 18: Settings → Connectors and the chat's ```signin card.
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const BASE = { kind: "oauth", custom: false, mcp: false, read: true, write: false, needs_client: false,
  has_device_flow: false, docs_url: "", client_auth: "client_secret_post", accounts: [], connected: false,
  description: "", redirect_uri: "" };
const LIST = [
  { ...BASE, id: "github", title: "GitHub", connected: true, has_device_flow: true, accounts: [
    { id: "work", label: "Work", identity: "octo", default: true, health: { ok: true } },
    { id: "personal", label: "Personal", identity: "octo2", default: false, health: { ok: false, detail: "HTTP 401" } }] },
  { ...BASE, id: "notion", title: "Notion", needs_client: true, docs_url: "https://www.notion.so/profile/integrations",
    client_secret_env: "NOTION_OAUTH_CLIENT_SECRET", client_auth: "client_secret_basic",
    redirect_uri: "http://127.0.0.1:8000/api/oauth/notion/callback" },
  { ...BASE, id: "strava", title: "Strava", custom: true },
];
const updateConnector = vi.fn(async () => ({ ok: true }));
const connectConnector = vi.fn(async () => ({ ok: true, mode: "redirect", authorize_url: "https://github.com/login/oauth/authorize?x=1" }));
const disconnectConnector = vi.fn(async () => ({ ok: true }));
const testConnector = vi.fn(async () => ({ ok: true, identity: "octo" }));
const saveCustomConnector = vi.fn(async ({ confirmed }) => (confirmed ? { ok: true }
  : { ok: false, needs_confirmation: true, show: { token_url: "https://www.strava.com/oauth/token" } }));
const pollConnectorDevice = vi.fn(async () => ({ ok: true, status: "ok", account: { identity: "me@acme" } }));
const exportConnector = vi.fn(async (id, asPlugin) => ({ ok: true, bundle: asPlugin ? { format: "namma-plugin/1" }
  : { format: "namma-connector/1", connector: { id: "strava", title: "Strava", api_base: "https://www.strava.com/api/v3" } } }));
const ADDONS = [{ id: "nango", title: "Nango", key_env: "NANGO_SECRET_KEY", docs_url: "https://app.nango.dev", key_set: false,
  needs_project: false, enabled: true, write: false, verified_live: false,
  warning: "The sign-ins for apps reached through Nango are stored by Nango, not in this app's vault." },
  { id: "composio", title: "Composio", key_env: "COMPOSIO_API_KEY", docs_url: "", key_set: false, enabled: false, verified_live: false, warning: "" }];
const updateAddon = vi.fn(async () => ({ ok: true }));
const PREVIEW = { ok: true, name: "run-coach", version: "1.0.0", digest: "d1", signature: { status: "unsigned" },
  permissions: ["Runs Python code inside the assistant with its full access (unsigned): tools/pace.py. Read it before approving.",
    "Adds the skill 'run-coach' (off until you turn it on)."],
  warnings: ["contains code from an unverified author"], errors: [], code: { tools: [{ file: "pace.py", code: "def register(r): pass" }], hooks: [] } };
const previewPlugin = vi.fn(async () => PREVIEW);
const installPlugin = vi.fn(async () => ({ ok: true, name: "run-coach", restart_needed: false }));

vi.mock("../api.js", async (orig) => ({
  ...(await orig()),
  fetchConnectors: vi.fn(async () => ({ ok: true, connectors: LIST })),
  updateConnector, connectConnector, disconnectConnector, testConnector, saveCustomConnector, pollConnectorDevice,
  deleteCustomConnector: vi.fn(async () => ({ ok: true })),
  exportConnector,
  discoverConnector: vi.fn(async () => ({ ok: false })),
  fetchAddons: vi.fn(async () => ({ addons: ADDONS })),
  updateAddon,
  fetchPlugins: vi.fn(async () => ({ plugins: [] })),
  previewPlugin, installPlugin,
}));

const { ConnectorsTab } = await import("../components/settings/ConnectorsTab.jsx");
const SigninCard = (await import("../components/SigninCard.jsx")).default;

describe("Settings → Connectors", () => {
  it("shows accounts with health, default and per-connector toggles", async () => {
    render(<ConnectorsTab />);
    expect(await screen.findByText("Work")).toBeTruthy();
    expect(screen.getByText("default")).toBeTruthy();
    expect(screen.getByText("failing: HTTP 401")).toBeTruthy();
    const gh = screen.getByRole("listitem", { name: "GitHub" });
    const write = gh.querySelector('input[aria-label="Write"]');
    expect(write.checked).toBe(false);
    fireEvent.click(write);
    await waitFor(() => expect(updateConnector).toHaveBeenCalledWith("github", { write: true }));
    fireEvent.click(screen.getByText("Make default"));
    await waitFor(() => expect(updateConnector).toHaveBeenCalledWith("github", { default_account: "personal" }));
  });

  it("a connector without a client shows the redirect URI to paste and a client ID field", async () => {
    render(<ConnectorsTab />);
    await screen.findByText("Work");
    expect(screen.getByLabelText("Redirect URI").textContent).toBe("http://127.0.0.1:8000/api/oauth/notion/callback");
    fireEvent.change(screen.getByLabelText("Client ID"), { target: { value: "abc-123" } });
    fireEvent.click(screen.getAllByText("Save")[0]);
    await waitFor(() => expect(updateConnector).toHaveBeenCalledWith("notion", { client_id: "abc-123" }));
  });

  it("adding a second account reserves the sign-in window during the click, then points it at the provider", async () => {
    const fake = { closed: false, opener: window, location: { href: "" } };
    const open = vi.spyOn(window, "open").mockImplementation(() => fake);
    render(<ConnectorsTab />);
    await screen.findByText("Work");
    fireEvent.click(screen.getByText("Add another account"));
    fireEvent.change(screen.getByLabelText("Account name"), { target: { value: "Side" } });
    fireEvent.click(screen.getByText("Sign in to GitHub"));
    // Opened synchronously inside the click — before the sign-in request returned.
    expect(open).toHaveBeenCalledWith("", "_blank");
    await waitFor(() => expect(connectConnector).toHaveBeenCalledWith("github", { label: "Side", device: false }));
    expect(await screen.findByText(/A sign-in window opened/)).toBeTruthy();
    expect(fake.location.href).toBe("https://github.com/login/oauth/authorize?x=1");
    expect(fake.opener).toBe(null);
    open.mockRestore();
  });

  it("when the browser blocks the window, a Continue button links to the provider", async () => {
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    render(<ConnectorsTab />);
    await screen.findByText("Work");
    fireEvent.click(screen.getByText("Add another account"));
    fireEvent.click(screen.getByText("Sign in to GitHub"));
    const link = await screen.findByText("Continue to GitHub ↗");
    expect(link.getAttribute("href")).toBe("https://github.com/login/oauth/authorize?x=1");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(screen.getByText(/blocked the sign-in window/)).toBeTruthy();
    open.mockRestore();
  });

  it("the desktop app opens the sign-in in the system browser through its bridge", async () => {
    const openExternal = vi.fn();
    window.nammaDesktop = { openExternal };
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    try {
      render(<ConnectorsTab />);
      await screen.findByText("Work");
      fireEvent.click(screen.getByText("Add another account"));
      fireEvent.click(screen.getByText("Sign in to GitHub"));
      await waitFor(() => expect(openExternal).toHaveBeenCalledWith("https://github.com/login/oauth/authorize?x=1"));
      expect(open).not.toHaveBeenCalled();
      expect(await screen.findByText(/A sign-in window opened/)).toBeTruthy();
    } finally {
      delete window.nammaDesktop;
      open.mockRestore();
    }
  });

  it("endpoints from a page need confirmation before a custom connector is saved", async () => {
    render(<ConnectorsTab />);
    await screen.findByText("Work");
    expect(screen.getByText("custom")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Connector definition"), { target: { value: '{"id":"strava","title":"Strava"}' } });
    fireEvent.click(screen.getByText("Save connector"));
    expect(await screen.findByText(/weren't published by the service itself/)).toBeTruthy();
    expect(screen.getByText("token_url: https://www.strava.com/oauth/token")).toBeTruthy();
    fireEvent.click(screen.getByText("They're right, save"));
    await waitFor(() => expect(saveCustomConnector).toHaveBeenLastCalledWith(expect.objectContaining({ confirmed: true })));
  });
});

describe("the chat sign-in card", () => {
  it("links to the provider and flips to Connected on the connector event", async () => {
    const src = JSON.stringify({ connector: "github", title: "GitHub", mode: "redirect",
      authorize_url: "https://github.com/login/oauth/authorize?s=1", scopes: ["your repositories"], read: true, write: false });
    render(<SigninCard source={src} />);
    expect(screen.getByText("Sign in to GitHub").getAttribute("href")).toBe("https://github.com/login/oauth/authorize?s=1");
    expect(screen.getByText(/It will be able to: your repositories/)).toBeTruthy();
    act(() => { window.dispatchEvent(new CustomEvent("namma-connector", { detail: { type: "connector_connected", connector: "github", identity: "octo" } })); });
    expect(await screen.findByText("✓ Connected as octo")).toBeTruthy();
  });

  it("a device-code card polls until approved", async () => {
    vi.useFakeTimers();
    const src = JSON.stringify({ connector: "acme", title: "Acme", mode: "device", user_code: "ABCD-EFGH",
      verification_uri: "https://acme.test/device", flow_id: "f1", interval: 2 });
    render(<SigninCard source={src} />);
    expect(screen.getByText("ABCD-EFGH")).toBeTruthy();
    await act(async () => { await vi.advanceTimersByTimeAsync(2100); });
    vi.useRealTimers();
    expect(pollConnectorDevice).toHaveBeenCalledWith("acme", "f1");
    expect(await screen.findByText("✓ Connected as me@acme")).toBeTruthy();
  });
});

describe("MCP sign-in", () => {
  it("a server that needs sign-in opens the provider's page", async () => {
    const api = await import("../api.js");
    vi.spyOn(api, "signInMcpServer");
    const fake = { closed: false, opener: window, location: { href: "" } };
    const open = vi.spyOn(window, "open").mockImplementation(() => fake);
    const { McpSignIn } = await import("../components/settings/McpTab.jsx");
    global.fetch = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ ok: true, mode: "redirect", authorize_url: "https://mcp.linear.app/authorize?x" }) }));
    render(<McpSignIn name="linear" />);
    fireEvent.click(screen.getByText("Sign in"));
    expect(open).toHaveBeenCalledWith("", "_blank");
    await waitFor(() => expect(fake.location.href).toBe("https://mcp.linear.app/authorize?x"));
    expect(global.fetch.mock.calls[0][0]).toBe("/api/mcp/servers/linear/sign-in");
  });
});

describe("connector add-ons, editing and plugins", () => {
  it("an add-on that's on shows the third-party warning and asks for its key", async () => {
    render(<ConnectorsTab />);
    const nango = await screen.findByRole("listitem", { name: "Nango" });
    expect(nango.textContent).toContain("not in this app's vault");
    expect(nango.textContent).toContain("not live-tested");
    const composio = screen.getByRole("listitem", { name: "Composio" });
    expect(composio.textContent).not.toContain("vault");
    fireEvent.click(composio.querySelector('input[aria-label="On"]'));
    await waitFor(() => expect(updateAddon).toHaveBeenCalledWith("composio", { enabled: true }));
  });

  it("a custom connector is edited in place and keeps its id", async () => {
    render(<ConnectorsTab />);
    const row = await screen.findByRole("listitem", { name: "Strava" });
    fireEvent.click([...row.querySelectorAll("button")].find((b) => b.textContent === "Edit"));
    const editor = await waitFor(() => {
      const el = row.querySelector('textarea[aria-label="Connector definition"]');
      if (!el || !el.value.includes("strava")) throw new Error("editor not open yet");
      return el;
    });
    expect(row.querySelector('input[aria-label="Service domain"]')).toBeNull();
    fireEvent.change(editor, { target: { value: JSON.stringify({ id: "other", title: "X" }) } });
    fireEvent.click([...row.querySelectorAll("button")].find((b) => b.textContent === "Save connector"));
    expect(await screen.findByText(/Keep the id "strava"/)).toBeTruthy();
    fireEvent.change(editor, { target: { value: JSON.stringify({ id: "strava", title: "Strava 2" }) } });
    fireEvent.click([...row.querySelectorAll("button")].find((b) => b.textContent === "Save connector"));
    await waitFor(() => expect(saveCustomConnector).toHaveBeenCalledWith(expect.objectContaining({
      definition: { id: "strava", title: "Strava 2" } })));
  });

  it("exports a custom connector as a plugin bundle", async () => {
    globalThis.URL.createObjectURL = vi.fn(() => "blob:x");
    render(<ConnectorsTab />);
    const row = await screen.findByRole("listitem", { name: "Strava" });
    fireEvent.click([...row.querySelectorAll("button")].find((b) => b.textContent === "Export as plugin"));
    await waitFor(() => expect(exportConnector).toHaveBeenCalledWith("strava", true));
  });

  it("a plugin installs only after its permissions are shown, with the approved digest", async () => {
    const { PluginsPanel } = await import("../components/settings/PluginsPanel.jsx");
    render(<PluginsPanel />);
    fireEvent.change(screen.getByLabelText("Plugin bundle"), { target: { value: '{"format":"namma-plugin/1","name":"run-coach"}' } });
    fireEvent.click(screen.getByText("Preview"));
    expect(await screen.findByText(/Runs Python code inside the assistant/)).toBeTruthy();
    expect(screen.getByText("Unsigned: the author can't be checked")).toBeTruthy();
    expect(installPlugin).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("Read the code (1 file)"));
    expect(screen.getByText("def register(r): pass")).toBeTruthy();
    fireEvent.click(screen.getByText("Approve and install"));
    await waitFor(() => expect(installPlugin).toHaveBeenCalledWith(
      { bundle: { format: "namma-plugin/1", name: "run-coach" } }, "d1"));
    expect(await screen.findByText(/Installed run-coach/)).toBeTruthy();
  });
});
