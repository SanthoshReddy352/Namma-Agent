import { describe, expect, it } from "vitest";
import { listStartedChatNow, mergeSessions, PENDING_TTL_MS } from "../sessionList.js";

const now = Date.parse("2026-11-27T12:00:00Z");
const iso = (ms) => new Date(ms).toISOString();

describe("sidebar chat list (owner report 2026-11-27)", () => {
  it("keeps a just-started chat the server hasn't saved yet", () => {
    const local = [{ id: "new1", title: "Untitled session", pending: true, created_at: iso(now - 2000) },
                   { id: "old", title: "Old chat" }];
    const server = [{ id: "old", title: "Old chat (server)" }];
    expect(mergeSessions(server, local, now).map((s) => [s.id, s.title])).toEqual(
      [["new1", "Untitled session"], ["old", "Old chat (server)"]]);
  });

  it("lets the server's row win once it knows the chat", () => {
    const local = [{ id: "new1", title: "A model title", pending: true, created_at: iso(now) }];
    const server = [{ id: "new1", title: "A model title", updated_at: iso(now) }];
    const out = mergeSessions(server, local, now);
    expect(out).toHaveLength(1);
    expect(out[0].pending).toBeUndefined();
  });

  it("drops a pending chat whose first message never got saved", () => {
    const local = [{ id: "dead", pending: true, created_at: iso(now - PENDING_TTL_MS - 1) }];
    expect(mergeSessions([], local, now)).toEqual([]);
    expect(mergeSessions([{ id: "a" }], [{ id: "gone" }], now).map((s) => s.id)).toEqual(["a"]);  // non-pending rows follow the server
  });
});

describe("listStartedChatNow (owner report 2026-11-29)", () => {
  it("lists a plain chat this window started", () => {
    expect(listStartedChatNow({ mine: true, kind: "chat" })).toBe(true);
    expect(listStartedChatNow({ mine: true })).toBe(true);                 // older servers send no kind
  });
  it("lists another device's plain chat (the server says its kind)", () => {
    expect(listStartedChatNow({ mine: false, kind: "chat" })).toBe(true);
    expect(listStartedChatNow({ mine: false })).toBe(false);              // unknown kind: wait for the server
  });
  it("never lists another device's learning chat (the reported bug)", () => {
    expect(listStartedChatNow({ mine: false, kind: "learning" })).toBe(false);
  });
  it("never lists learning, project or side chats", () => {
    expect(listStartedChatNow({ mine: true, kind: "learning" })).toBe(false);
    expect(listStartedChatNow({ mine: true, kind: "chat", projectId: "p1" })).toBe(false);
    expect(listStartedChatNow({ mine: true, context: { topic: { id: "t" } } })).toBe(false);
    expect(listStartedChatNow({ mine: true, side: true })).toBe(false);
  });
});

import { quoteMermaidLabels } from "../components/Visuals.jsx";

describe("quoteMermaidLabels (a failed diagram is retried once)", () => {
  it("quotes labels with parentheses, the common model mistake", () => {
    expect(quoteMermaidLabels("flowchart TD\n  F --> G[Let coffee brew (≈5 min)]"))
      .toBe('flowchart TD\n  F --> G["Let coffee brew (≈5 min)"]');
  });
  it("leaves valid shapes and quoted labels alone", () => {
    const ok = 'flowchart TD\n  A[(Database)] --> B["Step (1)"] --> C[Plain]';
    expect(quoteMermaidLabels(ok)).toBe(ok);
  });
});

import { restoreLiveTurn } from "../liveTurn.js";

describe("restoreLiveTurn (open a chat mid-turn)", () => {
  const messages = [{ id: "u1", dbId: 41, role: "user", content: "BGMI news?" }];
  it("brings back the streamed text, timeline, approvals and plan", () => {
    let n = 0;
    const live = { running: true, turn_ref: "t1", text: "Here's ",
      steps: [{ kind: "thinking", text: "The user wants news." }, { kind: "tool", tool: "web_search", state: "running" }],
      approvals: [{ id: "7", tool: "run_shell", args: { command: "ls" } }] };
    const r = restoreLiveTurn(messages, live, () => `s${++n}`);
    expect(r.status).toBe("thinking");
    expect(r.turnRef).toBe("t1");
    expect(r.messages.at(-1)).toMatchObject({ id: "s1", role: "assistant", content: "Here's " });
    expect(r.streamId).toBe("s1");
    expect(r.timeline.map((s) => s.kind)).toEqual(["thinking", "tool", "approval"]);
    expect(r.todosFor).toBe(41);
  });
  it("does nothing for a finished chat", () => {
    expect(restoreLiveTurn(messages, null, () => "x")).toBe(null);
  });
  it("shows the running question when the chat opened before it was saved (Quick Ask hand-off)", () => {
    let n = 0;
    const live = { running: true, text: "", prompt: "History of Mysuru Palace?", started_at: 1000 };
    const r = restoreLiveTurn(messages, live, () => `s${++n}`);
    expect(r.messages.map((m) => m.role)).toEqual(["user", "user", "assistant"]);
    expect(r.messages[1]).toMatchObject({ role: "user", content: "History of Mysuru Palace?", at: 1000000 });
  });
  it("doesn't repeat a question that's already saved", () => {
    const live = { running: true, text: "", prompt: "BGMI news?", started_at: 1000 };
    expect(restoreLiveTurn(messages, live, () => "x").messages.map((m) => m.role)).toEqual(["user", "assistant"]);
    const savedAfterStart = [{ id: "u2", role: "user", content: "[ctx]\n\nBGMI news?", at: 1000500 }];
    expect(restoreLiveTurn(savedAfterStart, live, () => "x").messages.map((m) => m.role))
      .toEqual(["user", "assistant"]);
  });
});
