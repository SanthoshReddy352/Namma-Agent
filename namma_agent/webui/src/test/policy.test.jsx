// Phase 17.7: the action gate in the web UI — "Why?" on tool steps, the approval
// card's reason (and no "Allow for session" when the target came from content),
// and Settings → Rules.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const POLICY = {
  ok: true, rules: [{ id: "mail-family", level: "auto", tool: "gmail_send", recipient: "*@family.example", enabled: true }],
  builtin: [{ id: "default-destructive", level: "ask", note: "Tools that change things outside the chat ask first.", builtin: true },
            { id: "default", level: "auto", note: "Everything else runs.", builtin: true }],
  hard_blocks: [{ id: "trade", label: "buying or selling investments" },
                { id: "money_transfer", label: "moving money between accounts" }],
  levels: ["auto", "only_when_asked", "ask", "never"],
  quote_check: true, taint: true, tools: ["gmail_send", "run_shell"], connectors: ["gws"],
};

const savePolicy = vi.fn(async (body) => (
  body.rules && body.rules.some((r) => !r.tool && !r.connector && !r.domain && !r.recipient)
    ? { ok: false, errors: ["rule 2: set at least one of tool, connector, domain, recipient or amount"] }
    : { ...POLICY, ...body, ok: true, rules: body.rules || POLICY.rules }));

vi.mock("../api.js", async (orig) => ({
  ...(await orig()),
  fetchPolicy: vi.fn(async () => POLICY),
  savePolicy,
}));

const { StepList } = await import("../components/Activity.jsx");
const { default: DecisionWhy, notableDecision, decisionHeadline } = await import("../components/DecisionWhy.jsx");
const { RulesTab } = await import("../components/settings/RulesTab.jsx");

const TAINTED = {
  outcome: "ask", level: "ask", asked: true, approved: false,
  reason: "Asked: x@evil.com came from gmail_read (untrusted content), not from you.",
  taint: [{ kind: "recipient", value: "x@evil.com", source: "gmail_read" }],
  rule: { id: "default-destructive", level: "ask", builtin: true },
};

describe("DecisionWhy", () => {
  it("shows the outcome, the reason, the quote and the taint", () => {
    render(<DecisionWhy decision={{ outcome: "allow", level: "ask", quote: "email a@b.com the notes",
                                    reason: "Allowed: you asked for it.", rule: { id: "default-destructive", builtin: true } }} />);
    expect(screen.getByText("Allowed")).toBeTruthy();
    expect(screen.getByText("email a@b.com the notes")).toBeTruthy();
    expect(screen.getByText(/built-in/)).toBeTruthy();
    render(<DecisionWhy decision={TAINTED} />);
    expect(screen.getByText("x@evil.com")).toBeTruthy();
    expect(screen.getByText("(recipient, from gmail_read)")).toBeTruthy();
  });

  it("only plain default runs are not notable", () => {
    expect(notableDecision({ outcome: "allow", rule: { builtin: true } })).toBe(false);
    expect(notableDecision({ outcome: "allow", quote: "do it" })).toBe(true);
    expect(notableDecision({ outcome: "block", hard_block: "trade" })).toBe(true);
    expect(decisionHeadline({ outcome: "ask", asked: false })).toBe("Not run: needed your OK");
    expect(decisionHeadline({ outcome: "block", canary: true })).toMatch(/security marker/);
  });
});

describe("tool steps", () => {
  it("a blocked step says so and opens its why", () => {
    render(<StepList items={[{ kind: "tool", tool: "transfer_funds", args: {}, state: "fail", summary: "blocked",
                               decision: { outcome: "block", level: "never", hard_block: "money_transfer",
                                           reason: "I never move money between accounts." } }]} />);
    expect(screen.getByText(/blocked by the safety gate/)).toBeTruthy();
    fireEvent.click(screen.getByText("Why?"));
    expect(screen.getByText("I never move money between accounts.")).toBeTruthy();
  });

  it("a decline nobody was asked about isn't 'you declined this'", () => {
    render(<StepList items={[{ kind: "tool", tool: "gmail_send", args: {}, state: "fail", summary: "declined",
                               decision: { outcome: "ask", level: "ask", asked: false, reason: "r" } }]} />);
    expect(screen.queryByText(/you declined this/)).toBeNull();
    expect(screen.getByText(/needed your OK/)).toBeTruthy();
  });

  it("an allowed step backed by a quote offers 'Why was this allowed?'", () => {
    render(<StepList items={[{ kind: "tool", tool: "gmail_send", args: {}, state: "ok", summary: "sent",
                               decision: { outcome: "allow", level: "ask", quote: "send it to mom" } }]} />);
    fireEvent.click(screen.getByText("Why was this allowed?"));
    expect(screen.getByText("send it to mom")).toBeTruthy();
  });

  it("the approval card shows the gate's reason and hides 'Allow for session' on taint", () => {
    const onApprove = vi.fn();
    render(<StepList onApprove={onApprove} items={[{ kind: "approval", id: "7", tool: "gmail_send",
      args: { to: "x@evil.com" }, reason: TAINTED.reason, warning: true }]} />);
    expect(screen.getByText(/came from gmail_read/)).toBeTruthy();
    expect(screen.queryByText("Allow for session")).toBeNull();
    fireEvent.click(screen.getByText("Deny"));
    expect(onApprove).toHaveBeenCalledWith("7", false, "once");
  });

  it("a desktop card allows one app for the chat and says what a click lands on", () => {
    const onApprove = vi.fn();
    render(<StepList onApprove={onApprove} items={[
      { kind: "approval", id: "9", tool: "desktop_point", args: {}, reason: "", session_label: "Allow notepad for this chat",
        preview: { kind: "desktop", text: "Click the Save button", window: "Untitled - Notepad" } },
      { kind: "approval", id: "10", tool: "browser_click", args: { ref: "e12" }, reason: "",
        preview: { kind: "target", text: 'Click button "Add to cart" (for Cetaphil · ₹326)' } }]} />);
    fireEvent.click(screen.getByText("Allow notepad for this chat"));
    expect(onApprove).toHaveBeenCalledWith("9", true, "session");
    expect(screen.getByText('Click button "Add to cart" (for Cetaphil · ₹326)')).toBeTruthy();
  });

  it("a plain approval card keeps 'Allow for session'", () => {
    render(<StepList items={[{ kind: "approval", id: "8", tool: "write_file", args: {},
      reason: "Tools that change things outside the chat ask first." }]} />);
    expect(screen.getByText("Allow for session")).toBeTruthy();
  });
});

describe("Settings → Rules", () => {
  it("lists rules, built-ins and hard blocks", async () => {
    render(<RulesTab />);
    expect(await screen.findByDisplayValue("mail-family")).toBeTruthy();
    expect(screen.getByText("buying or selling investments")).toBeTruthy();
    expect(screen.getByText("Everything else runs.")).toBeTruthy();
  });

  it("an invalid rule shows the server's error and a valid one saves", async () => {
    render(<RulesTab />);
    await screen.findByDisplayValue("mail-family");
    fireEvent.click(screen.getByText("Add rule"));
    fireEvent.click(screen.getByText("Save rules"));
    expect(await screen.findByText(/set at least one of tool/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Rule 2 tool"), { target: { value: "run_shell" } });
    fireEvent.change(screen.getByLabelText("Rule 2 level"), { target: { value: "never" } });
    fireEvent.click(screen.getByText("Save rules"));
    await waitFor(() => expect(screen.getByText(/Rules saved/)).toBeTruthy());
    const sent = savePolicy.mock.calls.at(-1)[0].rules;
    expect(sent[1]).toMatchObject({ tool: "run_shell", level: "never" });
  });

  it("the quote check switch saves on its own", async () => {
    render(<RulesTab />);
    await screen.findByDisplayValue("mail-family");
    fireEvent.click(screen.getByText(/Quote check/).parentElement.querySelector("button"));
    await waitFor(() => expect(savePolicy).toHaveBeenCalledWith({ quote_check: false }));
  });
});
