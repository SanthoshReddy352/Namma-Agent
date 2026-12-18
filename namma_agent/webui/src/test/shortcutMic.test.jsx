// The shortcut box records key chords; the chosen microphone reaches getUserMedia.
import { describe, expect, it, beforeEach } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { keyEventToAccelerator } from "../shortcutKeys.js";
import { ShortcutInput } from "../components/settings/BehaviorTab.jsx";
import { getMicId, micConstraints, setMicId } from "../voice.js";

describe("keyEventToAccelerator", () => {
  it("turns a chord into an accelerator", () => {
    expect(keyEventToAccelerator({ key: "D", code: "KeyD", ctrlKey: true, shiftKey: true }))
      .toEqual({ accelerator: "Ctrl+Shift+D" });
    expect(keyEventToAccelerator({ key: " ", code: "Space", ctrlKey: true, altKey: true, shiftKey: true }))
      .toEqual({ accelerator: "Ctrl+Alt+Shift+Space" });
    expect(keyEventToAccelerator({ key: "F9", code: "F9" })).toEqual({ accelerator: "F9" });
  });
  it("waits on modifiers, refuses a bare key, cancels on Esc", () => {
    expect(keyEventToAccelerator({ key: "Control", ctrlKey: true })).toEqual({ pending: "Ctrl+…" });
    expect(keyEventToAccelerator({ key: "d", code: "KeyD" }).error).toMatch(/Ctrl or Alt/);
    expect(keyEventToAccelerator({ key: "D", code: "KeyD", shiftKey: true }).error).toMatch(/Ctrl or Alt/);
    expect(keyEventToAccelerator({ key: "Escape" })).toEqual({ cancel: true });
  });
});

describe("ShortcutInput", () => {
  it("records the keys pressed, not letters", () => {
    let got = "";
    render(<ShortcutInput value="" onChange={(v) => { got = v; }} placeholder="Ctrl+Shift+Alt+Space" />);
    const box = screen.getByLabelText(/press the keys/i);
    fireEvent.focus(box);
    fireEvent.keyDown(box, { key: "k", code: "KeyK", ctrlKey: true, altKey: true });
    expect(got).toBe("Ctrl+Alt+K");
  });
});

describe("the chosen microphone", () => {
  beforeEach(() => setMicId(""));
  it("is used when set and the default otherwise", () => {
    expect(micConstraints().deviceId).toBeUndefined();
    setMicId("headset-123");
    expect(getMicId()).toBe("headset-123");
    expect(micConstraints().deviceId).toEqual({ ideal: "headset-123" });
    expect(micConstraints().echoCancellation).toBe(true);
  });
});
