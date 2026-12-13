// Phase 20: the Tasks view (only you mark done; Approve runs a draft) and
// Settings → Proactivity (budget, brief, nudge history with "why" + feedback).
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

const NOW = Date.now() / 1000;
const TASKS = [
  { id: 1, title: "Reply to Ravi", kind: "draft", status: "waiting", draft: "Sounds good",
    action: { tool: "gmail_send", args: {} } },
  { id: 2, title: "Renew passport", kind: "task", status: "proposed", due_at: NOW - 3600 },
  { id: 3, title: "Send the deck", kind: "commitment", status: "proposed", direction: "mine", who: "Asha" },
  { id: 4, title: "Buy milk", kind: "task", status: "in_progress" },
];

vi.mock("../api.js", async (orig) => ({
  ...(await orig()),
  fetchTasks: vi.fn(async () => ({ tasks: TASKS, recently_done: [{ id: 9, title: "Old thing" }] })),
  updateTask: vi.fn(async () => ({ ok: true })),
  approveTask: vi.fn(async () => ({ ok: false, error: "Blocked: never rule" })),
  deleteTask: vi.fn(async () => ({ ok: true })),
  addTask: vi.fn(async () => ({ ok: true })),
  fetchProactivity: vi.fn(async () => ({
    settings: { enabled: true, daily_budget: 6, quiet_hours: { start: "22:00", end: "07:00" },
                brief: { enabled: true, morning: "08:00", evening: "19:00", location: "" },
                follow_ups: true, commitments: true, follow_up_days: 3, auto_categories: [] },
    pushes_today: 2, held: 3, quiet_now: false, focus: false,
    weights: [{ category: "watcher", weight: 0.8, acted: 1, dismissed: 3, not_useful: 0 }],
    nudges: [{ id: "n1", title: "Price drop", source: "watcher", category: "watcher",
               decision: "batch", status: "batched", created_at: NOW - 60,
               why: "score 0.25 = 0.6 × 0.8 × 0.8 × weight 0.65 − cost 0.00; under the 0.30 bar → held" }],
  })),
  nudgeFeedback: vi.fn(async () => ({ ok: true })),
  saveProactivity: vi.fn(async () => ({ ok: false, errors: ["quiet hours need start and end as HH:MM"] })),
  sendBriefNow: vi.fn(async () => ({ ok: true })),
  fetchLatestBrief: vi.fn(async () => ({ brief: {
    id: "b1", source: "brief", title: "☀️ Morning brief", created_at: NOW - 600,
    body: "📅 Today\n- 10:00 Standup\n💳 Bills due\n- Airtel: bill · ₹1,299 · due Thu 17 Dec\n🌦 Sunny" } })),
}));

const api = await import("../api.js");
const { default: TasksView, groupTasks, dueText } = await import("../views/TasksView.jsx");
const { ProactivityTab } = await import("../components/settings/ProactivityTab.jsx");
const { default: BriefCard, briefIsFresh } = await import("../components/BriefCard.jsx");

describe("Tasks view", () => {
  it("groups tasks by what they need from you", () => {
    const g = groupTasks(TASKS);
    expect(g.waiting.map((t) => t.id)).toEqual([1]);
    expect(g.proposed.map((t) => t.id)).toEqual([2]);
    expect(g.commitments.map((t) => t.id)).toEqual([3]);
    expect(g.in_progress.map((t) => t.id)).toEqual([4]);
    expect(dueText(NOW - 10, NOW)).toMatch(/^overdue/);
    expect(dueText(null)).toBe("");
  });

  it("shows drafts, marks done only on your click, and reports a blocked approve", async () => {
    render(<MemoryRouter><TasksView /></MemoryRouter>);
    expect(await screen.findByText("Waiting on you")).toBeTruthy();
    expect(screen.getByText("Sounds good")).toBeTruthy();
    expect(screen.getByText(/You → Asha/)).toBeTruthy();
    expect(screen.getByLabelText("Accept Send the deck")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Mark Buy milk done"));
    await waitFor(() => expect(api.updateTask).toHaveBeenCalledWith(4, { status: "done" }));
    fireEvent.click(screen.getByLabelText("Approve Reply to Ravi"));
    expect(await screen.findByText("Blocked: never rule")).toBeTruthy();
    expect(screen.getByText("Old thing")).toBeTruthy();
  });
});

describe("Settings → Proactivity", () => {
  it("shows the budget, the why, and sends feedback", async () => {
    render(<ProactivityTab />);
    expect(await screen.findByText(/2 sent today · 3 held for the brief/)).toBeTruthy();
    fireEvent.click(screen.getByText("Why?"));
    expect(screen.getByText(/under the 0.30 bar/)).toBeTruthy();
    fireEvent.click(screen.getByText("Not useful"));
    await waitFor(() => expect(api.nudgeFeedback).toHaveBeenCalledWith("n1", "not_useful"));
    expect(screen.getByText("Held for the brief")).toBeTruthy();
  });

  it("shows the server's validation errors", async () => {
    render(<ProactivityTab />);
    const start = await screen.findByLabelText("Quiet hours start");
    fireEvent.change(start, { target: { value: "23:00" } });
    expect(await screen.findByText(/quiet hours need start and end/)).toBeTruthy();
  });
});

describe("Brief card", () => {
  it("shows a fresh brief, counts expanding as opened, and stays dismissed", async () => {
    localStorage.clear();
    const { unmount } = render(<BriefCard />);
    expect(await screen.findByText("☀️ Morning brief")).toBeTruthy();
    expect(screen.queryByText("🌦 Sunny")).toBeNull();                 // first four lines only
    fireEvent.click(screen.getByRole("button", { name: /Show all 5 lines/ }));
    expect(screen.getByText("🌦 Sunny")).toBeTruthy();
    expect(api.nudgeFeedback).toHaveBeenCalledWith("b1", "opened");
    fireEvent.click(screen.getByRole("button", { name: "Dismiss the brief" }));
    expect(screen.queryByTestId("brief-card")).toBeNull();
    unmount();
    render(<BriefCard />);
    await waitFor(() => expect(api.fetchLatestBrief).toHaveBeenCalledTimes(2));
    expect(screen.queryByTestId("brief-card")).toBeNull();
  });

  it("ignores a stale brief", () => {
    expect(briefIsFresh({ created_at: NOW - 3600 }, NOW)).toBe(true);
    expect(briefIsFresh({ created_at: NOW - 15 * 3600 }, NOW)).toBe(false);
    expect(briefIsFresh(null, NOW)).toBe(false);
  });
});

describe("Desktop nudge card", () => {
  it("shows the shell's nudge and sends feedback", async () => {
    const shell = { current: vi.fn(async () => ({ nudge_id: "n7", title: "Bill due Tue: Airtel", body: "₹1,299",
                                                  why: "A bill is coming due", category: "bill", source: "bill" })),
                    close: vi.fn(), hold: vi.fn(), resize: vi.fn(), open: vi.fn() };
    window.nammaDesktop = { nudge: shell, onEvent: () => () => {} };
    const { default: NudgeCard, routeFor } = await import("../components/NudgeCard.jsx");
    render(<NudgeCard />);
    expect(await screen.findByText("Bill due Tue: Airtel")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Why?" }));
    expect(screen.getByText("A bill is coming due")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Not useful" }));
    expect(api.nudgeFeedback).toHaveBeenCalledWith("n7", "not_useful");
    expect(screen.getByText("Noted — fewer like that.")).toBeTruthy();
    expect(routeFor({ category: "bill" })).toBe("/tasks");
    expect(routeFor({ source: "brief", category: "brief" })).toBe("/");
    expect(routeFor({ source: "watcher", category: "watcher" })).toBe("/settings/proactivity");
    delete window.nammaDesktop;
  });
});
