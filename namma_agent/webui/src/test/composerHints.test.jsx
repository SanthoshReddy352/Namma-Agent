import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import Composer from "../components/Composer.jsx";

afterEach(() => { localStorage.clear(); sessionStorage.clear(); });

const skills = [
  { name: "deep-research", description: "Research a topic" },
  { name: "describe", description: "Describe an image" },
];

function renderComposer(props = {}) {
  const onSend = vi.fn();
  render(<Composer onSend={onSend} onStop={() => {}} busy={false} mode="agent" setMode={() => {}}
                   skills={skills} {...props} />);
  return { onSend, box: screen.getByRole("textbox") };
}

describe("composer command hints (issue #54)", () => {
  it("types /de, presses ArrowDown and Enter: fills the command, sends nothing", () => {
    const { onSend, box } = renderComposer({ skills: [{ name: "deep-research", description: "Research a topic" }] });
    fireEvent.change(box, { target: { value: "/de" } });
    expect(screen.getByRole("listbox", { name: "Command hints" })).toBeTruthy();
    fireEvent.keyDown(box, { key: "ArrowDown" });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(box.value).toBe("/deep-research ");
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("moves with arrows (wrapping) and picks with Tab", () => {
    const { box } = renderComposer();
    fireEvent.change(box, { target: { value: "/de" } });
    const options = screen.getAllByRole("option");
    expect(options).toHaveLength(2);
    const selected = () => screen.getAllByRole("option").findIndex((o) => o.getAttribute("aria-selected") === "true");
    expect(selected()).toBe(0);
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(selected()).toBe(1);
    fireEvent.keyDown(box, { key: "ArrowDown" });   // wraps back to the top
    expect(selected()).toBe(0);
    fireEvent.keyDown(box, { key: "ArrowUp" });     // wraps to the bottom
    expect(selected()).toBe(1);
    fireEvent.keyDown(box, { key: "Tab" });
    expect(box.value).toBe("/describe ");
  });

  it("points aria-activedescendant at the highlighted row", () => {
    const { box } = renderComposer();
    fireEvent.change(box, { target: { value: "/de" } });
    const first = screen.getAllByRole("option")[0];
    expect(box.getAttribute("aria-activedescendant")).toBe(first.id);
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(box.getAttribute("aria-activedescendant")).toBe(screen.getAllByRole("option")[1].id);
  });

  it("Escape closes the list; Enter then sends as usual", () => {
    const { onSend, box } = renderComposer();
    fireEvent.change(box, { target: { value: "/de" } });
    fireEvent.keyDown(box, { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSend).toHaveBeenCalledWith("/de", []);
  });

  it("Shift+Enter still adds a newline instead of picking", () => {
    const { onSend, box } = renderComposer();
    fireEvent.change(box, { target: { value: "/de" } });
    fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
    expect(onSend).not.toHaveBeenCalled();
    expect(box.value).toBe("/de");
  });

  it("keeps the projects Tab shortcut when the composer is empty", () => {
    const setPM = vi.fn();
    const { box } = renderComposer({ room: { id: "faber", role: "Faber", emblem: "faber", room: "projects", title: "Build" },
                                    projectMode: "build", setProjectMode: setPM });
    fireEvent.keyDown(box, { key: "Tab" });
    expect(setPM).toHaveBeenCalledWith("plan");
  });
});

// The command hints must name the *configured* assistant, never the
// hard-coded default — a renamed assistant still saw "Wipe Namma Agent's
// memory" in the /clear hint (issue #57).
describe("command hints use the configured assistant name (issue #57)", () => {
  it("shows the configured name in the /clear hint", () => {
    const { box } = renderComposer({ name: "Aria" });
    fireEvent.change(box, { target: { value: "/cle" } });
    expect(screen.getByText("Wipe Aria's memory")).toBeTruthy();
    expect(screen.queryByText("Wipe Namma Agent's memory")).toBeNull();
  });

  it("falls back to the default name when none is configured", () => {
    const { box } = renderComposer({ name: undefined });
    fireEvent.change(box, { target: { value: "/cle" } });
    expect(screen.getByText("Wipe Namma Agent's memory")).toBeTruthy();
  });
});
