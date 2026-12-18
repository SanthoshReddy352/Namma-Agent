// The composer's paste/drop attachments and its phone-style voice (2026-12-17):
// pasted screenshots, PDFs and copied files attach like the paperclip; the mic
// shows the words as you speak, stops by itself on silence and never sends; and
// "Read replies aloud" reads a reply sentence by sentence while it is written.
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../api.js", async (importOriginal) => ({ ...(await importOriginal()), uploadFile: vi.fn() }));
vi.mock("../voice.js", async (importOriginal) => {
  const real = await importOriginal();
  return {
    ...real,
    PREVIEW_EVERY_MS: 20,
    dictationEngine: vi.fn(async () => "server"),
    voiceStatus: vi.fn(async () => ({ stt: { system: true }, prefs: { stt_engine: "auto" } })),
    startRecording: vi.fn(),
    transcribe: vi.fn(),
    stopSpeaking: vi.fn(),
    readReplyAloud: vi.fn(),
  };
});

import { uploadFile } from "../api.js";
import * as voice from "../voice.js";
import Composer from "../components/Composer.jsx";
import { checkFiles, nameForPaste, pastedFiles, transferFiles } from "../pasteFiles.js";
import { loadReadReplies, saveReadReplies, useAutoRead } from "../autoRead.js";

const props = { onSend: () => {}, onStop: () => {}, busy: false, mode: "agent", setMode: () => {} };
const file = (name, type, size = 10) => new File(["x".repeat(size)], name, { type });
const clip = (files, text = "") => ({ files, items: [], types: files.length ? ["Files"] : ["text/plain"], getData: (t) => (t === "text/plain" ? text : "") });

beforeEach(() => {
  uploadFile.mockReset();
  uploadFile.mockImplementation(async (f) => ({ ok: true, name: f.name, path: `C:/data/uploads/${f.name}` }));
});
afterEach(() => { localStorage.clear(); sessionStorage.clear(); vi.restoreAllMocks(); });

describe("pasted and dropped files", () => {
  it("takes files only when the clipboard has no plain text", () => {
    const png = file("image.png", "image/png");
    expect(pastedFiles(clip([png]))).toEqual([png]);
    // Word / Excel copy text together with a picture of it: that paste is text.
    expect(pastedFiles(clip([png], "Quarterly totals"))).toEqual([]);
    expect(pastedFiles(clip([], "just text"))).toEqual([]);
    // Hosts that list pasted files only as items.
    const pdf = file("report.pdf", "application/pdf");
    expect(transferFiles({ files: [], items: [{ kind: "string" }, { kind: "file", getAsFile: () => pdf }] })).toEqual([pdf]);
    expect(pastedFiles(null)).toEqual([]);
  });

  it("names a pasted screenshot and checks size and count", () => {
    const at = new Date(2026, 11, 17, 9, 5, 7);
    expect(nameForPaste(file("image.png", "image/png"), at)).toBe("pasted-image-20261217-090507.png");
    expect(nameForPaste(file("image.png", "image/png"), at, 1)).toBe("pasted-image-20261217-090507-2.png");
    expect(nameForPaste(file("Invoice March.pdf", "application/pdf"), at)).toBe("Invoice March.pdf");
    const big = { name: "huge.mov", size: 51 * 1024 * 1024 };
    const empty = { name: "Folder", size: 0 };
    const r = checkFiles([file("a.txt", "text/plain"), big, empty]);
    expect(r.ok.map((f) => f.name)).toEqual(["a.txt"]);
    expect(r.error).toMatch(/huge\.mov is over 50 MB/);
    expect(r.error).toMatch(/Folder is empty/);
    expect(checkFiles(Array.from({ length: 12 }, (_, i) => file(`f${i}.txt`, "text/plain")), { maxFiles: 10 }).ok).toHaveLength(10);
  });

  it("Ctrl+V of a screenshot attaches it", async () => {
    render(<Composer {...props} />);
    fireEvent.paste(screen.getByRole("textbox"), { clipboardData: clip([file("image.png", "image/png")]) });
    await screen.findByText(/pasted-image-\d{8}-\d{6}\.png/);
    expect(uploadFile).toHaveBeenCalledTimes(1);
    expect(uploadFile.mock.calls[0][0].name).toMatch(/^pasted-image-.*\.png$/);
    expect(uploadFile.mock.calls[0][0].type).toBe("image/png");
  });

  it("Ctrl+V of a PDF and a file copied in File Explorer attaches both, with their names", async () => {
    const onSend = vi.fn();
    render(<Composer {...props} onSend={onSend} />);
    fireEvent.paste(screen.getByRole("textbox"), {
      clipboardData: clip([file("a doc.pdf", "application/pdf"), file("notes.txt", "text/plain")]),
    });
    await screen.findByText(/a doc\.pdf/);
    await screen.findByText(/notes\.txt/);
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onSend).toHaveBeenCalledWith("", [
      { name: "a doc.pdf", path: "C:/data/uploads/a doc.pdf" },
      { name: "notes.txt", path: "C:/data/uploads/notes.txt" },
    ]);
  });

  it("leaves a text paste alone, and other fields' pastes too", () => {
    render(<><input aria-label="Search" /><Composer {...props} /></>);
    fireEvent.paste(screen.getByRole("textbox", { name: "" }), { clipboardData: clip([], "hello") });
    fireEvent.paste(screen.getByLabelText("Search"), { clipboardData: clip([file("image.png", "image/png")]) });
    expect(uploadFile).not.toHaveBeenCalled();
  });

  it("a paste with the focus on the chat (not a field) attaches to the composer", async () => {
    render(<Composer {...props} />);
    fireEvent.paste(document.body, { clipboardData: clip([file("image.png", "image/png")]) });
    await screen.findByText(/pasted-image-/);
  });

  it("says what was not attached: too big, or refused by the server", async () => {
    uploadFile.mockImplementation(async () => ({ detail: "file exceeds the 50 MB upload limit (server.max_upload_mb)" }));
    render(<Composer {...props} />);
    fireEvent.paste(screen.getByRole("textbox"), { clipboardData: clip([file("scan.pdf", "application/pdf")]) });
    expect((await screen.findByRole("alert")).textContent).toMatch(/Couldn't attach scan\.pdf \(file exceeds/);
  });

  it("a dropped file attaches too", async () => {
    const { container } = render(<Composer {...props} />);
    fireEvent.drop(container.firstChild, { dataTransfer: { files: [file("photo.jpg", "image/jpeg")], items: [], types: ["Files"] } });
    await screen.findByText(/photo\.jpg/);
  });
});

describe("dictation, the phone's way", () => {
  function fakeRecording() {
    const rec = { snapshot: vi.fn(() => new Blob(["so far"])), stop: vi.fn(async () => new Blob(["all"])), cancel: vi.fn() };
    let onLevel = null;
    voice.startRecording.mockImplementation(async (opts) => { onLevel = opts.onLevel; return rec; });
    return { rec, level: (lv) => act(() => { onLevel(lv); }) };
  }

  it("shows the words while you speak, stops on silence, and waits for you to send", async () => {
    let now = 0;
    vi.spyOn(performance, "now").mockImplementation(() => now);
    const { rec, level } = fakeRecording();
    voice.transcribe.mockReset();
    voice.transcribe.mockResolvedValueOnce({ text: "book a table" }).mockResolvedValue({ text: "book a table for two" });
    const onSend = vi.fn();
    render(<Composer {...props} onSend={onSend} />);
    const box = screen.getByRole("textbox");
    fireEvent.change(box, { target: { value: "Note:" } });
    fireEvent.click(screen.getByRole("button", { name: "Speak a message" }));
    await waitFor(() => expect(voice.startRecording).toHaveBeenCalled());
    expect(voice.stopSpeaking).toHaveBeenCalled();             // talking stops a reply being read
    expect(screen.getByRole("button", { name: "Stop dictation" }).getAttribute("aria-pressed")).toBe("true");
    level(0.001);                                              // the room
    for (now = 100; now <= 400; now += 100) level(0.2);        // speech
    expect(await screen.findByDisplayValue("Note: book a table")).toBeTruthy();   // the live words
    now = 2300;                                                // 1.9 s of quiet
    level(0.001);
    expect(await screen.findByDisplayValue("Note: book a table for two")).toBeTruthy();
    expect(rec.stop).toHaveBeenCalled();
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Speak a message" }).getAttribute("aria-pressed")).toBe("false");
  });

  it("says it didn't catch anything when nobody talks", async () => {
    let now = 0;
    vi.spyOn(performance, "now").mockImplementation(() => now);
    const { rec, level } = fakeRecording();
    voice.transcribe.mockReset();
    render(<Composer {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Speak a message" }));
    await waitFor(() => expect(voice.startRecording).toHaveBeenCalled());
    level(0.001);
    now = 7100;
    level(0.001);
    expect((await screen.findByRole("alert")).textContent).toMatch("Didn't catch that");
    expect(rec.cancel).toHaveBeenCalled();
    expect(voice.transcribe).not.toHaveBeenCalled();
  });

  it("a second click stops early and transcribes what was said", async () => {
    const { rec } = fakeRecording();
    voice.transcribe.mockReset();
    voice.transcribe.mockResolvedValue({ text: "remind me at five" });
    voice.voiceStatus.mockResolvedValueOnce({ stt: { system: false, cloud: true }, prefs: {} });   // cloud: no live preview
    render(<Composer {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Speak a message" }));
    await waitFor(() => expect(voice.startRecording).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: "Stop dictation" }));
    expect(await screen.findByDisplayValue("remind me at five")).toBeTruthy();
    expect(rec.snapshot).not.toHaveBeenCalled();
    expect(voice.canPreviewDictation({ stt: { system: true }, prefs: { stt_engine: "cloud" } })).toBe(false);
    expect(voice.joinDictation(" Hi ", " there ")).toBe("Hi there");
  });
});

describe("read replies aloud", () => {
  it("cuts a reply into sentences and lines, waits for unfinished ones, and skips code", () => {
    const { speechParts } = voice;
    expect(speechParts("Hello there. How are", 0)).toEqual({ parts: ["Hello there."], next: 12 });
    expect(speechParts("Hello there. How are you? ", 12).parts).toEqual(["How are you?"]);
    expect(speechParts("Steps:\n1. Open **Settings**\n2. Pick", 0).parts).toEqual(["Steps:", "1. Open Settings"]);
    expect(speechParts("Run this:\n```js\nx()", 0)).toEqual({ parts: ["Run this:"], next: 10 });
    expect(speechParts("Run this:\n```js\nx()\n```\nDone", 0, true).parts).toEqual(["Run this:", "Code block.", "Done"]);
    expect(speechParts("It costs 3.5 rupees", 0, true).parts).toEqual(["It costs 3.5 rupees"]);
  });

  it("reads parts in order as they arrive, pauses, resumes and stops", async () => {
    const said = [];
    const handles = [];
    const prepare = (text) => {
      let end;
      const h = { text, play: vi.fn(() => { said.push(text); return new Promise((r) => { end = r; }); }),
        pause: vi.fn(), resume: vi.fn(), stop: vi.fn(() => end?.()), finish: () => end?.() };
      handles.push(h);
      return h;
    };
    const states = [];
    const r = voice.createStreamReader({ prepare, onChange: (s) => states.push(s) });
    r.feed("First one. Sec");
    await waitFor(() => expect(said).toEqual(["First one."]));
    r.feed("First one. Second one. Third");
    r.pause();
    expect(handles[0].pause).toHaveBeenCalled();
    r.resume();
    expect(handles[0].resume).toHaveBeenCalled();
    handles[0].finish();
    await waitFor(() => expect(said).toEqual(["First one.", "Second one."]));
    // The reply was rewritten (a progress line folded away): go on from where it changed.
    r.feed("First one. Second one. And the answer.", true);
    handles[1].finish();
    await waitFor(() => expect(said).toEqual(["First one.", "Second one.", "And the answer."]));
    r.stop();
    expect(r.state.speaking).toBe(false);
    expect(states.at(-1)).toMatchObject({ speaking: false });
  });

  function Harness({ enabled, messages, streaming, chatKey = "c1", onReader }) {
    const reader = useAutoRead({ enabled, messages, streaming, chatKey });
    onReader?.(reader);
    return <div data-testid="state">{reader.speaking ? "speaking" : "quiet"}</div>;
  }

  function fakeReader() {
    const r = { feed: vi.fn(), stop: vi.fn(), pause: vi.fn(), resume: vi.fn() };
    voice.readReplyAloud.mockReset();
    voice.readReplyAloud.mockImplementation(({ onChange }) => { r.onChange = onChange; return r; });
    return r;
  }

  it("follows a new reply while it streams, and finishes it when the turn ends", () => {
    const r = fakeReader();
    const user = { id: "m1", role: "user", content: "hi" };
    const { rerender } = render(<Harness enabled messages={[user]} streaming />);
    expect(voice.readReplyAloud).not.toHaveBeenCalled();
    rerender(<Harness enabled messages={[user, { id: "m2", role: "assistant", content: "Hello." }]} streaming />);
    expect(voice.readReplyAloud).toHaveBeenCalledTimes(1);
    expect(r.feed).toHaveBeenLastCalledWith("Hello.", false);
    rerender(<Harness enabled messages={[user, { id: "m2", role: "assistant", content: "Hello. All done." }]} streaming={false} />);
    expect(r.feed).toHaveBeenLastCalledWith("Hello. All done.", true);
    act(() => r.onChange({ speaking: true, paused: false, index: 0, total: 2 }));
    expect(screen.getByTestId("state").textContent).toMatch("speaking");
  });

  it("doesn't read an old reply on opening a chat, nor when the switch is off; another chat stops it", () => {
    const r = fakeReader();
    const old = [{ id: "m1", role: "user", content: "q" }, { id: "m2", role: "assistant", content: "Old answer." }];
    const { rerender } = render(<Harness enabled messages={old} streaming={false} />);
    expect(voice.readReplyAloud).not.toHaveBeenCalled();
    rerender(<Harness enabled={false} messages={[...old, { id: "m3", role: "assistant", content: "New." }]} streaming />);
    expect(voice.readReplyAloud).not.toHaveBeenCalled();
    rerender(<Harness enabled messages={[...old, { id: "m4", role: "assistant", content: "Newer." }]} streaming />);
    expect(voice.readReplyAloud).toHaveBeenCalledTimes(1);
    rerender(<Harness enabled messages={[{ id: "m9", role: "assistant", content: "Elsewhere." }]} streaming={false} chatKey="c2" />);
    expect(r.stop).toHaveBeenCalled();
  });

  it("keeps the switch, and the composer shows it with the reading bar", () => {
    saveReadReplies(true);
    expect(loadReadReplies()).toBe(true);
    const setReadReplies = vi.fn();
    const reader = { speaking: true, paused: false, index: 1, total: 3, pause: vi.fn(), resume: vi.fn(), stop: vi.fn() };
    render(<Composer {...props} readReplies setReadReplies={setReadReplies} reader={reader} />);
    expect(screen.getByTestId("reading-bar").textContent).toMatch("Reading aloud · 2 of 3");
    fireEvent.click(screen.getByRole("button", { name: "Pause reading" }));
    fireEvent.click(screen.getByRole("button", { name: "Stop reading" }));
    expect(reader.pause).toHaveBeenCalled();
    expect(reader.stop).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Stop reading replies aloud" }));
    expect(setReadReplies).toHaveBeenCalledWith(false);
  });
});
