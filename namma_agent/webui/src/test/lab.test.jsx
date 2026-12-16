// Phase 24: Settings → Lab — the master switch, per-feature switches, and the mesh's devices.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

const api = vi.hoisted(() => ({ fetchLab: vi.fn(), saveLab: vi.fn(), fetchMesh: vi.fn(), fetchCloudBrowser: vi.fn(), saveCloudBrowser: vi.fn(),
  fetchMailbox: vi.fn(), saveMailboxSenders: vi.fn(), newMailboxSecret: vi.fn(), deleteMail: vi.fn(),
  fetchOpenCommerce: vi.fn(), saveOpenCommerce: vi.fn(), newCommerceKeys: vi.fn() }));
vi.mock("../api.js", () => api);

import { LabTab } from "../components/settings/LabTab.jsx";

const feats = (on = {}) => [
  { id: "mesh", label: "Device mesh", description: "Pick the device.", where: "server", on: !!on.mesh, active: !!on.mesh && !!on.enabled },
  { id: "situation", label: "Situation summary", description: "One line.", where: "phone", on: false, active: false },
];

describe("LabTab", () => {
  beforeEach(() => { Object.values(api).forEach((f) => f.mockReset()); });

  it("starts off, turns on, and shows the devices once the mesh is on", async () => {
    api.fetchLab.mockResolvedValue({ enabled: false, features: feats() });
    api.saveLab.mockImplementation(async (body) => ({ enabled: true, features: feats({ enabled: true, mesh: !!body.features?.mesh }) }));
    api.fetchMesh.mockResolvedValue({ on: true, devices: [
      { id: "self", label: "This computer", kind: "desktop", caps: ["web", "files"], local: true, online: true, apps: [] },
      { id: "p", label: "Redmi", kind: "phone", caps: ["upi", "sms"], online: true, battery: 60, network: "wifi", apps: ["PhonePe"], situation: "At home" },
    ] });
    render(<LabTab />);
    expect(await screen.findByText("Turn on Lab features")).toBeTruthy();
    expect(screen.getByText("Runs on your phone")).toBeTruthy();
    expect(screen.queryByText("Devices right now")).toBeNull();
    fireEvent.click(screen.getByText("Turn on Lab features").parentElement.querySelector("button"));
    await waitFor(() => expect(api.saveLab).toHaveBeenCalledWith({ enabled: true }));
    fireEvent.click(screen.getByText("Device mesh").parentElement.querySelector("button"));
    await waitFor(() => expect(api.saveLab).toHaveBeenLastCalledWith({ features: { mesh: true } }));
    expect(await screen.findByText("Devices right now")).toBeTruthy();
    expect(screen.getByText(/UPI: PhonePe/)).toBeTruthy();
    expect(screen.getByText(/“At home”/)).toBeTruthy();
  });

  it("says so when the server can't be reached", async () => {
    api.fetchLab.mockResolvedValue(null);
    render(<LabTab />);
    expect(await screen.findByText("Couldn't load the Lab settings.")).toBeTruthy();
  });
});

describe("ApprovalPreview for desktop control (24.6)", () => {
  it("says which window and exactly what will happen", async () => {
    const { ApprovalPreview } = await import("../components/Activity.jsx");
    render(<ApprovalPreview preview={{ kind: "desktop", window: "Untitled - Notepad", text: 'Type into Document "Text editor" at [0] in window 42: "hi"' }} />);
    expect(screen.getByLabelText("What I'm about to do on this computer")).toBeTruthy();
    expect(screen.getByText("On this computer, in “Untitled - Notepad”:")).toBeTruthy();
    expect(screen.getByText(/Type into Document/)).toBeTruthy();
  });
  it("sets up the mailbox: senders, a one-time secret, and what arrived", async () => {
    const mb = { id: "mailbox", label: "Mailbox", description: "Forward mail.", where: "server", on: true, active: true };
    api.fetchLab.mockResolvedValue({ enabled: true, features: [mb] });
    const items = [{ id: 3, kind: "receipt", subject: "Your order", sender: "orders@shop.in", facts: { amount: "499" }, flagged: false }];
    api.fetchMailbox.mockResolvedValue({ on: true, allowed_senders: [], has_secret: false, items });
    api.saveMailboxSenders.mockImplementation(async (s) => ({ on: true, allowed_senders: s, has_secret: false, items }));
    api.newMailboxSecret.mockResolvedValue({ secret: "nmb_abc" });
    api.deleteMail.mockResolvedValue({ ok: true });
    render(<LabTab />);
    expect(await screen.findByText("No secret yet: mail can't arrive.")).toBeTruthy();
    expect(screen.getByText("Your order")).toBeTruthy();
    expect(screen.getByText(/orders@shop.in · amount 499/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/Your addresses/), { target: { value: "me@gmail.com, @me.dev" } });
    fireEvent.click(screen.getAllByText("Save").at(-1));
    await waitFor(() => expect(api.saveMailboxSenders).toHaveBeenCalledWith(["me@gmail.com", "@me.dev"]));
    fireEvent.click(screen.getByText("New secret"));
    expect(await screen.findByText("nmb_abc")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Delete Your order"));
    await waitFor(() => expect(api.deleteMail).toHaveBeenCalledWith(3));
  });
  it("sets up open commerce: network details, a key, and where orders go", async () => {
    const oc = { id: "open_commerce", label: "Open commerce", description: "ONDC.", where: "server", on: true, active: true };
    api.fetchLab.mockResolvedValue({ enabled: true, features: [oc] });
    const base = { on: true, bap_id: "", bap_uri: "", gateway_url: "", registry_url: "", public_key: "", has_key: false,
      delivery: {}, missing: ["bap_id", "signing key"], delivery_missing: ["name"] };
    api.fetchOpenCommerce.mockResolvedValueOnce(base).mockResolvedValue({ ...base, has_key: true, public_key: "PUBKEY" });
    api.newCommerceKeys.mockResolvedValue({ public_key: "PUBKEY" });
    api.saveOpenCommerce.mockImplementation(async (b) => ({ ...base, ...b, has_key: true, public_key: "PUBKEY", missing: [], delivery_missing: [] }));
    render(<LabTab />);
    expect(await screen.findByText("Still needed: bap_id, signing key")).toBeTruthy();
    fireEvent.click(screen.getByText("Make a signing key"));
    expect(await screen.findByText("PUBKEY")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Your buyer-app id (subscriber id)"), { target: { value: "agent.me.dev" } });
    fireEvent.change(screen.getByLabelText("PIN code"), { target: { value: "560038" } });
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Owner" } });
    fireEvent.click(screen.getAllByText("Save").at(-1));
    await waitFor(() => expect(api.saveOpenCommerce).toHaveBeenCalled());
    const body = api.saveOpenCommerce.mock.calls[0][0];
    expect(body.bap_id).toBe("agent.me.dev");
    expect(body.delivery.name).toBe("Owner");
    expect(body.delivery.address.area_code).toBe("560038");
    expect(await screen.findByText("Saved.")).toBeTruthy();
  });
});
