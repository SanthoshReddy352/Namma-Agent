// Phase 16.7: automation run history in the web UI — status pills and run lines
// on routine/watcher rows, the History drawer, the Activity view, live updates.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const NOW = Date.now() / 1000;
const RUNS = [
  { id: "r2", kind: "routine", automation_id: "1", name: "Morning brief", trigger: "schedule",
    status: "failed", started_at: NOW - 60, finished_at: NOW - 48, duration_ms: 12000,
    error: "401 invalid api key", delivery: null, session_id: "s1" },
  { id: "r1", kind: "routine", automation_id: "1", name: "Morning brief", trigger: "manual",
    status: "succeeded", started_at: NOW - 86400, finished_at: NOW - 86388, duration_ms: 12000,
    summary: "Here is your day", session_id: "s1",
    delivery: [{ channel: "telegram", ok: true, error: "" }, { channel: "whatsapp", ok: false, error: "not ready" }] },
];

vi.mock("../api.js", async (orig) => ({
  ...(await orig()),
  listRoutines: vi.fn(async () => ({ routines: [{
    id: 1, name: "Morning brief", prompt: "brief me", enabled: true,
    schedule: { kind: "daily", at: "08:00" }, last_status: "failed", last_run_at: NOW - 60,
    last_duration_ms: 12000, next_run_at: NOW + 3600, success_rate: 0.5, runs: 2 }] })),
  listWatchers: vi.fn(async () => ({ watchers: [{
    id: 4, name: "Price drop", intent: "tell me under 500", enabled: false,
    paused_reason: "Paused after 3 failed runs in a row",
    trigger: { type: "web", url: "https://shop.example" }, last_status: "failed", runs: 3 }] })),
  listAutomationRuns: vi.fn(async ({ kind, status } = {}) => ({
    runs: RUNS.filter((r) => (!kind || r.kind === kind) && (!status || r.status === status)),
  })),
  getAutomationRun: vi.fn(async (id) => ({
    ...RUNS.find((r) => r.id === id), reply: "Here is your day, in full",
    steps: [{ kind: "tool", name: "web_search" }], tokens_in: 900, tokens_out: 120, cost: 0.0021,
  })),
  markRunOpened: vi.fn(async () => null),
  retryAutomationRun: vi.fn(async () => ({ ok: true, run: {
    id: "r3", kind: "routine", automation_id: "1", name: "Morning brief", trigger: "manual",
    status: "succeeded", started_at: NOW, duration_ms: 9000 } })),
}));

const { RoutinesTab } = await import("../components/settings/RoutinesTab.jsx");
const { WatchersTab } = await import("../components/settings/WatchersTab.jsx");
const runsUi = await import("../components/settings/AutomationRuns.jsx");
const { ActivityTab, fmtDuration, runLine, upsertRun } = runsUi;
const api = await import("../api.js");

const liveRun = (event, run) => act(() => {
  window.dispatchEvent(new CustomEvent("namma-automation-run", { detail: { type: "automation_run", event, run } }));
});

describe("run helpers", () => {
  it("formats durations and the row's run line", () => {
    expect(fmtDuration(450)).toBe("450 ms");
    expect(fmtDuration(12000)).toBe("12 s");
    expect(fmtDuration(2500)).toBe("2.5 s");
    expect(fmtDuration(125000)).toBe("2 min 5 s");
    const line = runLine({ enabled: true, last_run_at: NOW - 60, last_duration_ms: 12000,
                           next_run_at: NOW + 3600, success_rate: 0.5, runs: 2 });
    expect(line).toMatch(/^last run .+ · 12 s · next .+ · 50% ok$/);
    expect(runLine({ enabled: true })).toBe("not run yet");
  });

  it("merges a live run into a list, respecting filters", () => {
    const list = [{ id: "a", kind: "routine", status: "running" }];
    expect(upsertRun(list, { id: "a", status: "succeeded" })[0].status).toBe("succeeded");
    expect(upsertRun(list, { id: "b", kind: "watcher", status: "failed" })).toHaveLength(2);
    expect(upsertRun(list, { id: "b", kind: "watcher" }, { kind: "routine" })).toHaveLength(1);
    expect(upsertRun(list, { id: "b", kind: "routine", status: "succeeded" }, { status: "failed" })).toHaveLength(1);
    expect(upsertRun(list, { id: "b", kind: "routine", automation_id: "2" }, { id: 1 })).toHaveLength(1);
  });
});

describe("routine and watcher rows", () => {
  it("show the status pill and the last/next run line", async () => {
    render(<RoutinesTab />);
    expect(await screen.findByText("Morning brief")).toBeTruthy();
    expect(screen.getByText("Failed")).toBeTruthy();
    expect(screen.getByTestId("run-line").textContent).toMatch(/last run .* · 12 s · next .* · 50% ok/);
  });

  it("shows Paused, with its reason, for an auto-paused watcher", async () => {
    render(<WatchersTab />);
    const pill = await screen.findByText("Paused");
    expect(pill.getAttribute("title")).toMatch(/3 failed runs/);
  });

  it("refreshes the row when a run of that kind finishes", async () => {
    render(<RoutinesTab />);
    await screen.findByText("Morning brief");
    const before = api.listRoutines.mock.calls.length;
    liveRun("finished", { id: "x", kind: "watcher", status: "succeeded" });
    expect(api.listRoutines.mock.calls.length).toBe(before);
    liveRun("finished", { id: "x", kind: "routine", status: "succeeded" });
    await waitFor(() => expect(api.listRoutines.mock.calls.length).toBe(before + 1));
  });
});

describe("History drawer", () => {
  it("lists runs and opens one with delivery, reply, tools and actions", async () => {
    render(<RoutinesTab />);
    fireEvent.click(await screen.findByRole("button", { name: "History" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Morning brief — history")).toBeTruthy();
    expect(api.listAutomationRuns).toHaveBeenCalledWith(expect.objectContaining({ kind: "routine", id: 1 }));
    expect(await within(dialog).findByText("401 invalid api key")).toBeTruthy();

    fireEvent.click(within(dialog).getByText(/run by hand/));       // the older, manual run
    const detail = await within(dialog).findByTestId("run-detail");
    expect(await within(detail).findByText("Here is your day, in full")).toBeTruthy();
    expect(within(detail).getByText(/✓ telegram/)).toBeTruthy();
    expect(within(detail).getByText(/✗ whatsapp — not ready/)).toBeTruthy();
    expect(within(detail).getByText("Tools: web_search")).toBeTruthy();
    expect(within(detail).getByText(/1020 tokens · \$0\.0021/)).toBeTruthy();

    const opened = vi.fn();
    window.addEventListener("namma-open-session", opened);
    fireEvent.click(within(detail).getByRole("button", { name: "Open transcript" }));
    expect(opened.mock.calls[0][0].detail).toEqual({ sessionId: "s1" });
    window.removeEventListener("namma-open-session", opened);

    fireEvent.click(within(detail).getByRole("button", { name: "Retry" }));
    expect(await within(dialog).findByText(/Ran again/)).toBeTruthy();
    expect(api.retryAutomationRun).toHaveBeenCalledWith("r1");
  });

  it("says why a watcher's history can be empty", async () => {
    api.listAutomationRuns.mockResolvedValueOnce({ runs: [] });
    render(<WatchersTab />);
    fireEvent.click(await screen.findByRole("button", { name: "History" }));
    expect(await screen.findByText(/Checks where nothing changed aren't listed/)).toBeTruthy();
    expect(screen.getByText(/Paused after 3 failed runs in a row\. Turn it back on/)).toBeTruthy();
  });
});

describe("Activity view", () => {
  it("lists every run with its automation name and filters by kind and status", async () => {
    render(<ActivityTab />);
    expect(await screen.findAllByText(/Morning brief ·/)).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "Watchers" }));
    expect(await screen.findByText("No runs match these filters.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "failed" } });
    await waitFor(() => expect(screen.getAllByText(/Morning brief ·/)).toHaveLength(1));
    expect(api.listAutomationRuns).toHaveBeenLastCalledWith(expect.objectContaining({ kind: "", status: "failed" }));
  });

  it("adds a live run at the top and updates it when it finishes", async () => {
    render(<ActivityTab />);
    await screen.findAllByText(/Morning brief ·/);
    liveRun("started", { id: "r9", kind: "reminder", automation_id: "2", name: "Stretch",
                         status: "running", started_at: NOW });
    await waitFor(() => expect(screen.getAllByRole("listitem")[0].textContent).toMatch(/^Running.*Stretch/));
    liveRun("finished", { id: "r9", kind: "reminder", automation_id: "2", name: "Stretch",
                          status: "succeeded", started_at: NOW, duration_ms: 300 });
    await waitFor(() => expect(screen.getAllByRole("listitem")[0].textContent).toMatch(/^Succeeded.*Stretch.*300 ms/));
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
  });

  it("shows the gate's reason on a filtered-out run's line", async () => {
    api.listAutomationRuns.mockResolvedValueOnce({ runs: [{
      id: "w1", kind: "watcher", automation_id: "4", name: "Invoice PDFs", trigger: "event",
      status: "gated_out", started_at: NOW - 30, duration_ms: 700, gate_decision: "ignore",
      gate_reason: "a temporary file", summary: "File change under C:\\watched\\*" }] });
    render(<ActivityTab />);
    const item = await screen.findByRole("listitem");
    expect(item.textContent).toMatch(/Filtered out.*Gate: a temporary file/);
    expect(item.textContent).not.toMatch(/File change under/);
  });

  it("has an empty state", async () => {
    api.listAutomationRuns.mockResolvedValueOnce({ runs: [] });
    render(<ActivityTab />);
    expect(await screen.findByText(/Nothing has run yet/)).toBeTruthy();
  });
});
