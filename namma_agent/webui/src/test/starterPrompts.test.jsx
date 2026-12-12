// Issue #55 — starter prompts on the empty chat screen: rendered per mode,
// clicking a chip fills the composer (never sends), hidden inside a room.
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Outlet, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ChatView from "../views/ChatView.jsx";
import { loadDraft } from "../drafts.js";

const json = (body) => Promise.resolve({
  ok: true, status: 200, headers: { get: () => "application/json" }, json: async () => body,
});

function baseCtx(overrides = {}) {
  return {
    connected: false, messages: [], timeline: [], status: "ready",
    todos: [], todosFor: null, runs: [], mode: "agent", setMode: () => {},
    config: {}, assistantName: "Namma",
    handsfree: false, setHandsfree: () => {}, handsfreeStatus: "off",
    send: vi.fn(), stop: () => {}, newChat: () => {}, refreshSessions: () => {},
    showLocal: () => {}, chatContext: null, suggestion: null, sendToSession: () => {},
    openChat: () => {}, configuredModels: [], currentModel: "", selectModel: () => {},
    chatHasTurns: false, confirmAction: async () => false,
    currentSessionId: () => null, setActiveModel: () => {}, respondApproval: () => {},
    regenerate: () => {}, editResend: () => {}, branch: () => {}, removeMessage: () => {},
    showDivider: () => {}, sessions: [], openSettings: () => {}, rightPane: false,
    titleSlot: null, routeHint: null, dismissRouteHint: () => {},
    questions: {}, graded: {}, lesson: null, learnSuggestions: [], codeSignal: null, lastCheck: null,
    projectMode: "build", setProjectMode: () => {},
    ...overrides,
  };
}

function renderChat(ctx) {
  return render(
    <MemoryRouter>
      <Routes>
        <Route element={<Outlet context={ctx} />}>
          <Route path="/" element={<ChatView />} />
        </Route>
      </Routes>
    </MemoryRouter>);
}

beforeEach(() => {
  window.sessionStorage.clear();
  window.localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(json({ skills: [] }))));
});
afterEach(() => { vi.unstubAllGlobals(); });

describe("starter prompts on the empty chat (issue #55)", () => {
  it("shows agent-mode starters on an empty chat and fills the composer when clicked", () => {
    const ctx = baseCtx();
    renderChat(ctx);
    expect(screen.getByText("Summarise a PDF I upload")).toBeTruthy();
    expect(screen.getByText("Find files larger than 100 MB in my Downloads")).toBeTruthy();
    expect(screen.getByText("Teach me binary search")).toBeTruthy();
    // chat-mode starters are not shown in agent mode
    expect(screen.queryByText("Draft a polite follow-up email")).toBeNull();
    // clicking a chip fills the composer, without sending
    fireEvent.click(screen.getByText("Summarise a PDF I upload"));
    const box = screen.getByRole("textbox");
    expect(box.value).toContain("Summarise a PDF I upload");
    expect(ctx.send).not.toHaveBeenCalled();
    // A chip fills the composer as a suggestion only — it is not saved as
    // the chat draft (that would leak into the next new chat).
    expect(loadDraft("new")).toBe("");
  });

  it("shows chat-mode starters in chat mode", () => {
    renderChat(baseCtx({ mode: "chat" }));
    expect(screen.getByText("Draft a polite follow-up email")).toBeTruthy();
    expect(screen.getByText("Explain what a closure is in JavaScript")).toBeTruthy();
    expect(screen.queryByText("Summarise a PDF I upload")).toBeNull();
  });

  it("hides the starters inside a room", () => {
    renderChat(baseCtx({ chatContext: { room: { id: "magister", room: "magister", role: "Magister", title: "Doubt" } } }));
    expect(screen.queryByTestId("starter-prompts")).toBeNull();
    expect(screen.queryByText("Summarise a PDF I upload")).toBeNull();
  });
});
