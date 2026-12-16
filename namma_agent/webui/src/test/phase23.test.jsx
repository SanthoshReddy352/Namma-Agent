// Phase 23 in the web UI: approve-on-phone cards, the dry-run preview, Undo on a
// step, the UPI payment card, and Settings → Spending.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const NOW = Date.now() / 1000;
const runUndo = vi.fn(async () => ({ ok: true, message: "Deleted the event." }));
const paymentResult = vi.fn(async () => ({ ok: true }));
const saveSpending = vi.fn(async (caps) => ({ ok: true, ...SPENDING, caps: { ...SPENDING.caps, ...caps } }));
const SPENDING = {
  ok: true, month_spent: 250, left: 4750, currency: "INR",
  caps: { monthly: 5000, per_payment: 10000, ask_above: 2000, payments_on: true, card_checkout_on: false,
          cards: [], card_merchants: ["amazon.in"], otp_senders: [], per_merchant: {} },
  cards: [{ handle: "vault://card/4242", last4: "4242", expiry: "12/29", domains: ["amazon.in"] }],
  approvals: { mode: "risky", has_key: true, keys: [{ device_id: "p1", label: "Redmi", created: NOW, revoked: false }] },
  ledger: [{ id: "a", kind: "upi", payee: "testshop@ybl", payee_name: "Testshop", amount: 1, currency: "INR",
             status: "pending", created: NOW, note: "Test payment" }],
};

vi.mock("../api.js", async (orig) => ({
  ...(await orig()),
  runUndo, paymentResult, saveSpending,
  fetchSpending: vi.fn(async () => SPENDING),
  fetchUndo: vi.fn(async () => ({ ok: true, actions: [{ id: "u1", label: "Delete event 'Dentist'", expires: NOW + 3600 }] })),
  setApprovalMode: vi.fn(async () => ({ ok: true })),
  revokeApprovalKey: vi.fn(async () => ({ ok: true })),
}));

const { StepList } = await import("../components/Activity.jsx");
const { default: PaymentCard } = await import("../components/PaymentCard.jsx");
const { SpendingTab } = await import("../components/settings/SpendingTab.jsx");

describe("approval cards", () => {
  it("a signed step can only be approved on the phone", () => {
    const onApprove = vi.fn();
    render(<StepList onApprove={onApprove} items={[{ kind: "approval", id: "7", tool: "card_checkout", args: {}, signed: true,
      preview: { kind: "checkout", merchant: "amazon.in", page_site: "amazon.in", page_amount: 499, page_currency: "INR",
                 card_label: "card ••4242", items: ["USB cable"] } }]} />);
    expect(screen.getByText(/Approve on your phone/)).toBeTruthy();
    expect(screen.getByText("INR 499.00")).toBeTruthy();
    expect(screen.queryByText("Allow once")).toBeNull();
    fireEvent.click(screen.getByText("Deny"));
    expect(onApprove).toHaveBeenCalledWith("7", false, "once");
  });

  it("a card checkout card takes the security code next to the amount, then asks for the fingerprint", () => {
    const onApprove = vi.fn();
    render(<StepList onApprove={onApprove} items={[{ kind: "approval", id: "9", tool: "card_checkout", args: {}, signed: true,
      needsCvc: true, preview: { kind: "checkout", merchant: "amazon.in", page_site: "amazon.in", page_amount: 499,
                                 page_currency: "INR", card_label: "card ••0153", items: ["USB cable"] } }]} />);
    expect(screen.getByText("₹499.00")).toBeTruthy();
    expect(screen.getByText(/•••• ••0153/)).toBeTruthy();
    const box = screen.getByLabelText("Card security code");
    expect(box.getAttribute("type")).toBe("password");
    fireEvent.change(box, { target: { value: "12a" } });
    expect(onApprove).not.toHaveBeenCalled();
    fireEvent.change(box, { target: { value: "123" } });
    expect(onApprove).toHaveBeenCalledWith("9", null, "secret", "123");
    expect(screen.getByText(/Now approve with your fingerprint/)).toBeTruthy();
    fireEvent.change(box, { target: { value: "12" } });
    expect(onApprove).toHaveBeenLastCalledWith("9", null, "secret", "");
    fireEvent.click(screen.getByText("Deny"));
    expect(onApprove).toHaveBeenLastCalledWith("9", false, "once");
  });

  it("shows where a card checkout is, and hands the bank's page to the user", () => {
    const { rerender } = render(<StepList items={[{ kind: "checkout", step: "bank", reached: "bank", merchant: "amazon.in",
      text: "You have control: type your bank's code on the bank's page in the agent's browser window." }]} />);
    expect(screen.getByText("Card checkout at amazon.in")).toBeTruthy();
    expect(screen.getByText(/You have control/)).toBeTruthy();
    rerender(<StepList items={[{ kind: "checkout", step: "done", reached: "confirm", merchant: "amazon.in", text: "Paid INR 499.00 · order X1" }]} />);
    expect(screen.getByText("Paid INR 499.00 · order X1")).toBeTruthy();
  });

  it("shows the form a click is about to submit, secrets masked", () => {
    render(<StepList onApprove={() => {}} items={[{ kind: "approval", id: "8", tool: "browser_click", args: { text: "Submit" },
      preview: { kind: "form", button: "Submit", method: "POST", action: "https://x.in/f",
                 fields: [{ label: "Name", value: "Sam" }, { label: "Password", value: "••••••" }] } }]} />);
    expect(screen.getByText(/This is the form I'm about to submit/)).toBeTruthy();
    expect(screen.getByText("Sam")).toBeTruthy();
    expect(screen.getByText("••••••")).toBeTruthy();
    expect(screen.getByText("Allow once")).toBeTruthy();
  });
});

describe("undo on a step", () => {
  it("undoes while the window is open", async () => {
    render(<StepList onApprove={() => {}} items={[{ kind: "tool", tool: "calendar_create_event", args: {}, state: "ok",
      undo: { id: "u1", label: "Delete event 'Dentist'", expires: NOW + 3600 } }]} />);
    fireEvent.click(screen.getByText("Undo"));
    await waitFor(() => expect(runUndo).toHaveBeenCalledWith("u1"));
    expect(await screen.findByText(/Undone — Deleted the event/)).toBeTruthy();
  });

  it("hides the button once the window closed", () => {
    render(<StepList onApprove={() => {}} items={[{ kind: "tool", tool: "x", args: {}, state: "ok",
      undo: { id: "u2", label: "x", expires: NOW - 5 } }]} />);
    expect(screen.queryByText(/^Undo/)).toBeNull();
  });
});

describe("the UPI payment card", () => {
  const card = { id: "p1", payee: "Testshop", vpa: "testshop@ybl", amount: 1, currency: "INR", note: "Test",
                 uri: "upi://pay?pa=testshop@ybl&pn=Testshop&am=1.00&cu=INR&tr=NA1" };
  it("shows a QR and records what the user says happened", async () => {
    render(<PaymentCard source={JSON.stringify(card)} />);
    expect(screen.getByAltText("UPI payment QR code")).toBeTruthy();
    expect(screen.getByText("₹1.00")).toBeTruthy();
    fireEvent.click(screen.getByText("I paid it"));
    await waitFor(() => expect(paymentResult).toHaveBeenCalledWith("p1", { status: "paid" }));
    expect(await screen.findByText("Marked as paid")).toBeTruthy();
  });
  it("refuses anything that isn't a UPI link", () => {
    render(<PaymentCard source={JSON.stringify({ ...card, uri: "javascript:alert(1)" })} />);
    expect(screen.getByText(/couldn't be shown/)).toBeTruthy();
  });
});

describe("Settings → Spending", () => {
  it("shows the month, the phone key, cards and the undo list, and saves caps", async () => {
    render(<SpendingTab />);
    expect(await screen.findByText("₹250.00 this month")).toBeTruthy();
    expect(screen.getByText(/Redmi/)).toBeTruthy();
    expect(screen.getByText(/Card ••4242/)).toBeTruthy();
    expect(screen.getByText(/not paid yet/)).toBeTruthy();
    expect(await screen.findByText(/Delete event 'Dentist'/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Monthly budget"), { target: { value: "8000" } });
    fireEvent.click(screen.getAllByText("Save")[0]);
    await waitFor(() => expect(saveSpending).toHaveBeenCalledWith({ monthly: 8000 }));
  });
});
