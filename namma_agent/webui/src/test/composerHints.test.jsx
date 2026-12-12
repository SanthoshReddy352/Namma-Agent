// The command hints under the composer must name the *configured* assistant,
// never the hard-coded default — a renamed assistant still saw
// "Wipe Namma Agent's memory" in the /clear hint (issue #57).
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import Composer from "../components/Composer.jsx";

afterEach(() => { cleanup(); vi.restoreAllMocks(); localStorage.clear(); });

function renderComposer(props = {}) {
  render(<Composer onSend={() => {}} onStop={() => {}} busy={false} mode="agent"
                   setMode={() => {}} autoFocus={false} skills={[]} {...props} />);
}

function typeCommand(text) {
  const ta = screen.getByRole("textbox");
  fireEvent.change(ta, { target: { value: text } });
}

describe("command hints use the configured assistant name", () => {
  it("shows the configured name in the /clear hint", () => {
    renderComposer({ name: "Aria" });
    typeCommand("/cle");
    expect(screen.getByText("Wipe Aria's memory")).toBeTruthy();
    expect(screen.queryByText("Wipe Namma Agent's memory")).toBeNull();
  });

  it("falls back to the default name when none is configured", () => {
    renderComposer({ name: undefined });
    typeCommand("/cle");
    expect(screen.getByText("Wipe Namma Agent's memory")).toBeTruthy();
  });
});
