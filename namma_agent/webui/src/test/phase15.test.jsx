// Phase 15 (turn quality): the reply footer shows the whole turn's cost with
// sub-agents included, sub-agent runs show rounds against their limit and can be
// resumed, and "set up X" in Agent mode offers a one-tap switch to Setup mode.
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { applyTurnUsage, clientTtftSince, turnMeta, withClientTtft } from "../api.js";
import { ChatModeContext, ChatSendContext } from "../chatContexts.js";
import { fmtCost, turnStatsTip } from "../components/Message.jsx";
import RunsPanel from "../components/RunsPanel.jsx";
import SetupSwitchCard from "../components/SetupSwitchCard.jsx";
import PricingSection, { rowsToTable } from "../components/settings/PricingSection.jsx";
import { waitFor } from "@testing-library/react";

afterEach(() => { vi.restoreAllMocks(); });

describe("turn cost footer", () => {
  it("keeps the ledger fields from turn_result", () => {
    const meta = turnMeta({ ttft: 1.2, tokens: 5200, cached: 9000, cost: 0.0123,
                            by_kind: { turn: { tokens: 2200 }, delegate: { tokens: 3000 } },
                            content: "x" });
    expect(meta.cost).toBe(0.0123);
    expect(meta.by_kind.delegate.tokens).toBe(3000);
    expect(meta.content).toBeUndefined();
  });

  it("formats small and large costs", () => {
    expect(fmtCost(0.000512)).toBe("$0.0005");
    expect(fmtCost(0.0456)).toBe("$0.046");
    expect(fmtCost(2.5)).toBe("$2.50");
    expect(fmtCost(null)).toBe("");
  });

  it("explains where the tokens went and when the cost is unknown", () => {
    const tip = turnStatsTip({ tokens: 100, cost: null, unpriced: ["mystery-1"],
                               by_kind: { turn: { tokens: 60 }, delegate: { tokens: 40 } } });
    expect(tip).toMatch(/sub-agents included/);
    expect(tip).toMatch(/sub-agents: 40 tokens/);
    expect(tip).toMatch(/Cost unknown: no price for mystery-1/);
  });
});

describe("sub-agent runs", () => {
  const run = {
    id: "r9", name: "BGMI research", goal: "Compare BGMI tournaments", status: "partial",
    exit_reason: "step_limit", steps: 34, depth: 1, summary: "Found A. Missing: B.",
    meta: { step_limit: 15, stats: { rounds: 15, tokens: 42000, cost: 0.021 } },
  };

  it("shows rounds against the limit, tool calls apart, and why it stopped", () => {
    render(<RunsPanel runs={[run]} docked={false} />);
    expect(screen.getByText(/15 \/ 15 rounds · 34 tool calls/)).toBeTruthy();
    expect(screen.getByText(/stopped: out of rounds/)).toBeTruthy();
  });

  it("offers Resume on a partial run", () => {
    const onResume = vi.fn();
    render(<RunsPanel runs={[run]} docked={false} onResume={onResume} />);
    fireEvent.click(screen.getByRole("button", { name: /Show details for BGMI research/ }));
    expect(screen.getByText("$0.021", { exact: false })).toBeTruthy();
    fireEvent.click(screen.getByTestId("run-resume"));
    expect(onResume).toHaveBeenCalledWith(run);
  });
});

describe("Switch to Setup mode card", () => {
  it("switches the mode and resends the message in Setup mode", () => {
    const send = vi.fn();
    const setMode = vi.fn();
    render(
      <ChatModeContext.Provider value={setMode}>
        <ChatSendContext.Provider value={send}>
          <SetupSwitchCard source={JSON.stringify({ service: "Telegram", text: "set up Telegram" })} />
        </ChatSendContext.Provider>
      </ChatModeContext.Provider>,
    );
    expect(screen.getByText("Telegram")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Switch to Setup mode" }));
    expect(setMode).toHaveBeenCalledWith("setup");
    expect(send).toHaveBeenCalledWith("set up Telegram", [], { mode: "setup" });
    expect(screen.getByRole("button", { name: "Switched to Setup mode" }).disabled).toBe(true);
  });

  it("renders nothing for a broken card", () => {
    const { container } = render(<SetupSwitchCard source="not json" />);
    expect(container.textContent).toBe("");
  });
});


describe("rupees, timing and the browser's own TTFT", () => {
  it("keeps cost_inr and timing from turn_result", () => {
    const meta = turnMeta({ cost: 0.02, cost_inr: 1.7, timing: { queue: 0, prep: 0.2, model: 1.1 } });
    expect(meta.cost_inr).toBe(1.7);
    expect(meta.timing.model).toBe(1.1);
  });

  it("measures from the send time and adds it to the meta", () => {
    const sent = performance.now() - 1500;
    const t = clientTtftSince(sent);
    expect(t).toBeGreaterThanOrEqual(1.4);
    expect(withClientTtft({ ttft: 1.2 }, t).client_ttft).toBe(t);
    expect(withClientTtft({ ttft: 1.2 }, null)).toEqual({ ttft: 1.2 });
  });

  it("explains where the time went", () => {
    const tip = turnStatsTip({ ttft: 1.5, client_ttft: 1.8,
                               timing: { queue: 0.4, prep: 0.3, model: 0.8, thinking_at: 0.9 } });
    expect(tip).toMatch(/network 0\.3s/);
    expect(tip).toMatch(/waited 0\.4s for the previous reply/);
    expect(tip).toMatch(/preparing 0\.3s, model 0\.8s/);
    expect(tip).toMatch(/started thinking at 0\.9s/);
    expect(tip).not.toMatch(/approval/);
  });

  it("names the approval wait as not counted", () => {
    const tip = turnStatsTip({ ttft: 9.6, timing: { queue: 0, prep: 0.2, model: 9.4, approval: 51 } });
    expect(tip).toMatch(/preparing 0\.2s, model 9\.4s\./);
    expect(tip).toMatch(/Not counted: 51\.0s waiting for your approval/);
  });

  it("leaves the approval wait out of the browser's own measure", () => {
    const sent = performance.now() - 5000;
    const t = clientTtftSince(sent, 3.5);
    expect(t).toBeGreaterThanOrEqual(1.4);
    expect(t).toBeLessThan(2.5);
    expect(clientTtftSince(performance.now(), 10)).toBe(0);
  });
});

describe("Settings → Model → Prices", () => {
  it("turns the rows into a price table", () => {
    expect(rowsToTable([{ model: " gpt-5-mini ", input: "0.25", output: "2", cache_read: "" },
                        { model: "", input: "1", output: "1" }]))
      .toEqual({ "gpt-5-mini": { input: 0.25, output: 2 } });
  });

  it("loads the table, edits it and saves it with the rupee rate", async () => {
    const calls = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((url, opts) => {
      calls.push([url, opts]);
      const body = opts?.method === "PUT"
        ? { ok: true, custom: JSON.parse(opts.body).custom, inr_per_usd: 85 }
        : { builtin: { "claude-opus-5-5": { input: 4, output: 20, cache_read: 0.2 } },
            custom: { "gpt-5": { input: 1.25, output: 10 } }, inr_per_usd: 0 };
      return Promise.resolve({ ok: true, status: 200, headers: { get: () => "application/json" },
                               json: async () => body });
    });
    render(<PricingSection />);
    await waitFor(() => expect(screen.getByDisplayValue("gpt-5")).toBeTruthy());
    fireEvent.change(screen.getByLabelText("Rupees per US dollar"), { target: { value: "85" } });
    fireEvent.click(screen.getByText("+ Add a model price"));
    const models = screen.getAllByLabelText("Model");
    fireEvent.change(models[1], { target: { value: "gemini-2.5-flash" } });
    fireEvent.change(screen.getAllByLabelText("Input price")[1], { target: { value: "0.3" } });
    fireEvent.change(screen.getAllByLabelText("Output price")[1], { target: { value: "2.5" } });
    fireEvent.click(screen.getByText("Save prices"));
    await waitFor(() => expect(screen.getByText("Saved")).toBeTruthy());
    const put = calls.find(([, o]) => o?.method === "PUT");
    expect(JSON.parse(put[1].body)).toEqual({
      custom: { "gpt-5": { input: 1.25, output: 10 }, "gemini-2.5-flash": { input: 0.3, output: 2.5 } },
      inr_per_usd: 85,
    });
  });

  it("shows the server's error", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((url, opts) => Promise.resolve({
      ok: opts?.method !== "PUT", status: opts?.method === "PUT" ? 400 : 200,
      headers: { get: () => "application/json" },
      json: async () => (opts?.method === "PUT" ? { detail: "x: input and output prices are both needed" }
                                                 : { builtin: {}, custom: {}, inr_per_usd: 0 }),
    }));
    render(<PricingSection />);
    await waitFor(() => expect(screen.getByText("Save prices")).toBeTruthy());
    fireEvent.click(screen.getByText("Save prices"));
    await waitFor(() => expect(screen.getByText(/both needed/)).toBeTruthy());
  });
});


describe("calls a reply caused after it was saved (Phase 15.4)", () => {
  const stats = { tokens: 1450, cost: 0.0044, cost_inr: 0.37,
                  by_kind: { turn: { tokens: 1100 }, memory: { tokens: 350, cost: 0.0002 } },
                  background: { calls: 1, tokens: 350, cost: 0.0002 } };

  it("updates the reply with that saved id", () => {
    const cur = { messages: [{ id: "u", role: "user", dbId: 7 },
                             { id: "a", role: "assistant", dbId: 8, meta: { ttft: 1.2, tokens: 1100 } }] };
    const out = applyTurnUsage(cur, 8, stats);
    expect(out.messages[1].meta).toMatchObject({ ttft: 1.2, tokens: 1450, cost_inr: 0.37 });
    expect(out.messages[0]).toBe(cur.messages[0]);
  });

  it("keeps the numbers until the reply has its id", () => {
    const out = applyTurnUsage({ messages: [{ id: "a", role: "assistant" }] }, 8, stats);
    expect(out.pendingUsage[8].tokens).toBe(1450);
    expect(out.messages).toBeUndefined();
  });

  it("keeps the background fields and names them in the tooltip", () => {
    expect(turnMeta({ tokens: 1450, background: stats.background }).background.tokens).toBe(350);
    const tip = turnStatsTip({ tokens: 1450, by_kind: stats.by_kind, background: stats.background });
    expect(tip).toMatch(/Includes 350 tokens of work done after the reply/);
    expect(tip).toMatch(/saving to memory: 350 tokens/);
  });
});

describe("Usage totals (BUG-27)", () => {
  async function renderStatus(total) {
    const api = await import("../api.js");
    vi.spyOn(api, "fetchStatus").mockResolvedValue({ usage: { total, days: [] } });
    const { StatusTab } = await import("../components/settings/StatusTab.jsx");
    render(<StatusTab />);
    return screen.findByText("Cost");
  }

  it("shows the summed cost", async () => {
    await renderStatus({ tokens: 2470, cached: 0, turns: 3, cost: 0.0123, cost_partial: false });
    expect(screen.getByText("$0.012")).toBeTruthy();
  });

  it("marks a partial cost and never shows $0 for an unknown one", async () => {
    await renderStatus({ tokens: 10, cached: 0, turns: 1, cost: 0.004, cost_partial: true });
    expect(screen.getByText("≥ $0.0040")).toBeTruthy();
  });

  it("says unknown when no reply had a price", async () => {
    await renderStatus({ tokens: 10, cached: 0, turns: 1, cost: null, cost_partial: true });
    expect(screen.getByText("unknown")).toBeTruthy();
  });
});
