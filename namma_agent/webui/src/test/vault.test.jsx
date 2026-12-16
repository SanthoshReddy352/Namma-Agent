// Phase 17.5: Settings → Vault — entries by handle, fill history with refusals,
// no CVC field, values never shown back.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const NOW = Date.now() / 1000;
const ENTRIES = [
  { handle: "vault://amazon.in/login", type: "login", domains: ["amazon.in"], username: "s•••@example.com",
    created: NOW, fills: [
      { at: NOW - 60, domain: "amazon.in.evil.com", field: "password", ok: false, reason: "the page is on evil.com, the entry is for amazon.in" },
      { at: NOW - 120, domain: "www.amazon.in", field: "password", ok: true, reason: "" }] },
  { handle: "vault://card/4242", type: "card", domains: ["amazon.in"], last4: "4242", expiry: "12/29", fills: [] },
];
const addVaultEntry = vi.fn(async (body) => (
  body.type === "card" && !body.domains ? { ok: false, error: "say which sites may use this card (e.g. amazon.in)", entries: ENTRIES }
    : { ok: true, added: "vault://github.com/login", entries: ENTRIES }));
const updateVaultEntry = vi.fn(async () => ({ ok: true, updated: "vault://amazon.in/login", entries: ENTRIES }));
const removeVaultEntry = vi.fn(async () => ({ ok: true, entries: [ENTRIES[1]] }));

vi.mock("../api.js", async (orig) => ({
  ...(await orig()),
  fetchVaultEntries: vi.fn(async () => ({ ok: true, backend: "file", entries: ENTRIES })),
  addVaultEntry, removeVaultEntry, updateVaultEntry,
}));

const { VaultTab } = await import("../components/settings/VaultTab.jsx");

describe("Settings → Vault", () => {
  it("lists entries by handle and opens the fill history with refusals", async () => {
    render(<VaultTab />);
    expect(await screen.findByText("vault://amazon.in/login")).toBeTruthy();
    expect(screen.getByText("•••• 4242 · expires 12/29")).toBeTruthy();
    fireEvent.click(screen.getByText("Fill history (2, 1 refused)"));
    expect(screen.getByText(/refused: the page is on evil.com/)).toBeTruthy();
  });

  it("the card form has no security-code field and explains why", async () => {
    render(<VaultTab />);
    await screen.findByText("vault://amazon.in/login");
    fireEvent.click(screen.getByRole("radio", { name: "Card" }));
    expect(screen.queryByLabelText(/cvc|cvv|security code/i)).toBeNull();
    expect(screen.getByText(/security code \(CVC\) is never stored/)).toBeTruthy();
    expect(screen.getByLabelText("Card number").getAttribute("type")).toBe("password");
    expect(screen.getByText("Save to vault").closest("button").disabled).toBe(true);
  });

  it("the card form groups the number, checks it, writes MM/YY and takes shops as chips", async () => {
    render(<VaultTab />);
    await screen.findByText("vault://amazon.in/login");
    fireEvent.click(screen.getByRole("radio", { name: "Card" }));
    const num = screen.getByLabelText("Card number");
    fireEvent.change(num, { target: { value: "4386 2894 0766 0154" } });
    expect(screen.getByText(/doesn't check out/)).toBeTruthy();
    fireEvent.change(num, { target: { value: "4386289407660153" } });
    expect(num.value).toBe("4386 2894 0766 0153");
    expect(screen.getByText(/Looks right · Visa ending 0153/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Expiry"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("Expiry"), { target: { value: "12" } });
    expect(screen.getByLabelText("Expiry").value).toBe("12/");
    fireEvent.change(screen.getByLabelText("Expiry"), { target: { value: "12/30" } });
    const save = screen.getByText("Save to vault").closest("button");
    expect(save.disabled).toBe(true);                                   // no shop yet
    const site = screen.getByLabelText("Sites that may use it");
    fireEvent.change(site, { target: { value: "https://www.Amazon.in/cart" } });
    fireEvent.keyDown(site, { key: "Enter" });
    expect(screen.getByLabelText("Remove amazon.in")).toBeTruthy();
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    await waitFor(() => expect(addVaultEntry).toHaveBeenLastCalledWith(
      { type: "card", number: "4386289407660153", expiry: "12/30", domains: "amazon.in" }));
  });

  it("saves a login and clears the form", async () => {
    render(<VaultTab />);
    await screen.findByText("vault://amazon.in/login");
    fireEvent.change(screen.getByLabelText("Site"), { target: { value: "github.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "s3cret" } });
    fireEvent.click(screen.getByText("Save to vault"));
    expect(await screen.findByText("Saved as vault://github.com/login")).toBeTruthy();
    expect(addVaultEntry).toHaveBeenCalledWith({ type: "login", domain: "github.com", password: "s3cret" });
    expect(screen.getByLabelText("Password").value).toBe("");
  });

  it("delete asks first", async () => {
    render(<VaultTab />);
    await screen.findByText("vault://amazon.in/login");
    fireEvent.click(screen.getAllByText("Delete")[0]);
    expect(screen.getByText(/can't be undone/)).toBeTruthy();
    fireEvent.click(screen.getAllByText("Delete")[0]);   // the first row's confirm button
    await waitFor(() => expect(removeVaultEntry).toHaveBeenCalledWith("vault://amazon.in/login"));
  });

  it("edit sends only what was typed — blank keeps the stored secret", async () => {
    render(<VaultTab />);
    await screen.findByText("vault://amazon.in/login");
    fireEvent.click(screen.getAllByText("Edit")[0]);
    const form = screen.getByRole("form", { name: "Edit vault://amazon.in/login" });
    const pw = form.querySelector('input[aria-label="Password"]');
    expect(pw.value).toBe("");
    expect(pw.getAttribute("placeholder")).toMatch(/unchanged/);
    fireEvent.change(form.querySelector('input[aria-label="Username or email"]'), { target: { value: "sam2" } });
    fireEvent.click(screen.getByText("Save changes"));
    await waitFor(() => expect(updateVaultEntry).toHaveBeenCalledWith("vault://amazon.in/login", { username: "sam2" }));
  });
});
