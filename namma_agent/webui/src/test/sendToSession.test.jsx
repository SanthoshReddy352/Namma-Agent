import { act, render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useNammaAgent } from "../api.js";

describe("sendToSession", () => {
  it("appends the user message bubble to the target session immediately", () => {
    const sent = [];
    const origWS = globalThis.WebSocket;
    globalThis.WebSocket = class MockWS {
      constructor() {
        this.readyState = 1;
        queueMicrotask(() => this.onopen?.());
      }
      send(payload) { sent.push(JSON.parse(payload)); }
      close() {}
    };
    const origFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(() => Promise.resolve({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "application/json" }),
      json: () => Promise.resolve([]),
    }));

    let api;
    function Harness() {
      api = useNammaAgent();
      return null;
    }

    try {
      render(<Harness />);
      act(() => {
        const ok = api.sendToSession("sess-1", "/test", "build");
        expect(ok).toBe(true);
      });
      const session = api.sessionData["sess-1"];
      expect(session?.status).toBe("thinking");
      expect(session?.messages).toHaveLength(1);
      expect(session?.messages[0]).toMatchObject({ role: "user", content: "/test" });
      expect(sent).toHaveLength(1);
      expect(sent[0]).toMatchObject({ type: "user_input", text: "/test", session_id: "sess-1", mode: "build" });
    } finally {
      globalThis.WebSocket = origWS;
      globalThis.fetch = origFetch;
    }
  });
});
