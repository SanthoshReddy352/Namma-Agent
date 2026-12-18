import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { loadDraft, NEW_CHAT, saveDraft } from "../drafts.js";
import { uploadFile } from "../api.js";
import SelectMenu from "./ui/SelectMenu.jsx";
import { canPreviewDictation, DICTATION_GATE, DIDNT_CATCH, dictationEngine, joinDictation, PREVIEW_EVERY_MS,
         startBrowserDictation, startRecording, stopSpeaking, transcribe, voiceStatus } from "../voice.js";
import { silenceGate } from "../voiceOrb.js";
import { checkFiles, isOtherEditable, pastedFiles, renamePasted, transferFiles } from "../pasteFiles.js";
import { MODES, modeById } from "../roles.js";
import RoleEmblem from "./RoleEmblem.jsx";
import { IconChevronDown, IconLock, IconMicrophone, IconPaperclip, IconPlayerPauseFilled, IconPlayerPlayFilled,
         IconPlayerStopFilled, IconSend, IconVolume, IconVolumeOff } from "@tabler/icons-react";

// Textarea never grows past this (the "net safety height") — it scrolls instead.
const MAX_H = 200;
// Flip the controls to the bottom as soon as the text needs a 2nd line. Measured
// as a ratio of the *empty* single-line height (so it's robust to font size/zoom):
// 1 line ≈ 1.0×, 2 lines ≈ 2.0×, so 1.5× cleanly means "wrapped past line one".
const EXPAND_RATIO = 1.5;

// The built-in command hints. `/clear` names the assistant, so it is built
// from the (configurable) display name instead of hard-coding the default.
const slashCommands = (name) => [
  { cmd: "/new", desc: "Start a new chat" },
  { cmd: "/clear", desc: `Wipe ${name}'s memory` },
  { cmd: "/agent", desc: "Switch to agent mode (tools + skills)" },
  { cmd: "/chat", desc: "Switch to chat mode (talk only)" },
  { cmd: "/setup", desc: "Setup mode: models, MCP, Google, email, messaging" },
  { cmd: "/help", desc: "Show available commands" },
];
const BANG_HINT = [{ cmd: "!<command>", desc: "Run a shell command, e.g. !df -h" }];
// Phase 13: Faber's own commands inside a project chat.
const PROJECT_COMMANDS = [
  { cmd: "/init", desc: "Write AGENTS.md: the project's layout, commands and conventions" },
  { cmd: "/review", desc: "Censor reviews the current changes for bugs" },
  { cmd: "/test", desc: "Run the project's checks (tests, lint, types)" },
  { cmd: "/diff", desc: "Show what changed in the workspace" },
  { cmd: "/undo", desc: "Revert the last file change made in this chat" },
];
// The composers on screen, newest last: a paste outside any text field (focus on
// the chat itself) attaches to the newest one only.
const ACTIVE = [];

const ROOM_PLACEHOLDER = {
  magister: "Ask a doubt or tell me where you're stuck…",
  paedagogus: "Reshape the path, set your pace, or ask how you're doing…",
  faber: "Tell Faber what to build or fix…",
  mensor: "Describe what to plan — Mensor reads, never edits…",
};

// Composer (Phase 9, Hermes layout): the text on top, a toolbar row below —
// attach, the mode list and the model chip on the left; dictation, hands-free
// and send (stop while a turn runs) on the right. Always stacked, so narrow
// windows never squeeze the text field.
export default function Composer({ onSend, onStop, busy, mode, setMode, autoFocus, name = "Namma Agent", skills = [],
                                   handsfree = false, setHandsfree, handsfreeStatus = "off", modelLabel, onOpenModelPicker,
                                   draftKey = NEW_CHAT, room = null, projectMode = "build", setProjectMode,
                                   fillRequest = null, readReplies, setReadReplies, reader = null }) {
  // The unsent text belongs to its chat (drafts.js): restored when you come
  // back to the chat, kept across restarts for existing chats.
  const [text, setText] = useState(() => loadDraft(draftKey));
  const draftRef = useRef(draftKey);
  // A starter chip in the empty chat fills the composer with the chosen
  // prompt (never sends — the user can edit it first). A chip is a
  // suggestion, not typing, so the fill is not persisted as the draft.
  const skipNextDraftSave = useRef(false);
  useEffect(() => {
    if (fillRequest?.text && text !== fillRequest.text) {
      skipNextDraftSave.current = true;
      setText(fillRequest.text);
    }
  }, [fillRequest]);
  useLayoutEffect(() => {
    if (draftRef.current !== draftKey) { draftRef.current = draftKey; setText(loadDraft(draftKey)); }
  }, [draftKey]);
  useEffect(() => {
    if (skipNextDraftSave.current) { skipNextDraftSave.current = false; return; }
    saveDraft(draftRef.current, text);
  }, [text]);
  const [attachments, setAttachments] = useState([]);
  const [uploading, setUploading] = useState(false);
  const [listening, setListening] = useState(false);
  const [level, setLevel] = useState(0);            // the mic's loudness while listening, for the pulse
  const [dragging, setDragging] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [hintIndex, setHintIndex] = useState(0);
  const [hintsDismissed, setHintsDismissed] = useState(false);
  const hintListId = useId();
  const fileRef = useRef(null);
  const dictRef = useRef(null);  // the dictation in progress: { finish(how), cancel() }
  const taRef = useRef(null);
  const oneLineRef = useRef(0); // measured height of the empty (single-line) textarea

  // Grow the textarea to fit its content (up to the safety cap) and flip to the
  // bottom-bar layout once the text wraps past the first line. useLayoutEffect
  // mutates the height *before* paint so it never flashes.
  //
  // The flip is "sticky": expanding widens the textarea (controls move below it),
  // which can re-wrap a 2-line message back to 1 line — so collapsing on height
  // would oscillate. Instead we only collapse when the field is actually empty
  // (e.g. after sending), which makes the transition stable in both directions.
  function autosize() {
    const el = taRef.current;
    if (!el) return;
    el.style.height = "auto";
    // One text line + vertical padding. An empty field is always exactly one
    // line: a placeholder that wraps in a narrow window must not grow the box
    // or summon a scrollbar.
    const cs = getComputedStyle(el);
    const lineH = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.5 || 22;
    const oneLine = Math.ceil(lineH + parseFloat(cs.paddingTop || 0) + parseFloat(cs.paddingBottom || 0));
    if (!oneLineRef.current) oneLineRef.current = oneLine;
    const content = el.value ? el.scrollHeight : oneLine;
    el.style.height = Math.min(content, MAX_H) + "px";
    el.style.overflowY = content > MAX_H ? "auto" : "hidden";
    setExpanded((prev) => {
      if (!el.value.trim()) return false; // empty → controls back on the side
      return prev || content > oneLineRef.current * EXPAND_RATIO;
    });
  }
  // Re-measure on text change *and* after an expand (the width changes with it, so
  // the height must be recomputed); the sticky logic keeps this from looping.
  useLayoutEffect(() => { autosize(); }, [text, expanded]);

  function submit() {
    if (busy) return;
    if (!text.trim() && attachments.length === 0) return;
    // Clear the draft now: sending a new chat's first message swaps this
    // composer for the chat's own, so an effect after setText("") may never run
    // and the next new chat would open pre-filled with the sent text.
    saveDraft(draftRef.current, "");
    onSend(text, attachments);
    setText("");
    setAttachments([]);
  }

  // Attach files — the paperclip, a paste (Ctrl+V of a screenshot or of files
  // copied in File Explorer) and a drop all come here: same checks, same upload.
  async function addFiles(list, { pasted = false } = {}) {
    const files = pasted ? renamePasted(list) : list;
    const { ok, error } = checkFiles(files);
    const problems = error ? [error] : [];
    setNotice(error);
    if (!ok.length) return;
    setUploading(true);
    const failed = [];
    for (const f of ok) {
      const r = await uploadFile(f);
      if (r?.ok) setAttachments((a) => [...a, { name: r.name, path: r.path }]);
      else failed.push(r?.detail ? `${f.name} (${r.detail})` : f.name);
    }
    setUploading(false);
    if (failed.length) problems.push(`Couldn't attach ${failed.join(", ")}.`);
    setNotice(problems.join(" "));
  }

  async function onPick(e) {
    const files = Array.from(e.target.files || []);
    if (fileRef.current) fileRef.current.value = "";
    if (files.length) await addFiles(files);
  }

  // Paste: in the text box, or anywhere on the chat that isn't another field.
  // Text pastes as usual; files (and a screenshot) become attachments.
  const addFilesRef = useRef(addFiles);
  addFilesRef.current = addFiles;
  useEffect(() => {
    const me = {};
    ACTIVE.push(me);
    const onPaste = (e) => {
      if (ACTIVE[ACTIVE.length - 1] !== me || e.defaultPrevented) return;
      const ta = taRef.current;
      if (e.target !== ta) {
        if (isOtherEditable(e.target, ta)) return;
        if (document.querySelector('[aria-modal="true"]')) return;   // a dialog is open: not for the chat
      }
      const files = pastedFiles(e.clipboardData);
      if (!files.length) return;
      e.preventDefault();
      addFilesRef.current(files, { pasted: true });
    };
    document.addEventListener("paste", onPaste);
    return () => {
      document.removeEventListener("paste", onPaste);
      const i = ACTIVE.indexOf(me);
      if (i >= 0) ACTIVE.splice(i, 1);
    };
  }, []);

  const hasFiles = (e) => Array.from(e.dataTransfer?.types || []).includes("Files");
  function onDragOver(e) {
    if (!hasFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    if (!dragging) setDragging(true);
  }
  function onDrop(e) {
    if (!hasFiles(e)) return;
    e.preventDefault();
    setDragging(false);
    addFiles(transferFiles(e.dataTransfer));
  }

  // Dictation, the phone's way: click the mic and talk. The words appear in the
  // box as you speak, it stops by itself when you stop talking (1.8 s of
  // silence, like the phone's recogniser), and the text waits for you to send.
  // Talking over a reply that is being read stops the reading. Click the mic
  // again to stop early. Engines: the computer's own (Windows SAPI) or the
  // cloud endpoint via the server, else the browser's recogniser.
  const [transcribing, setTranscribing] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => () => dictRef.current?.cancel(), []);

  async function record() {
    setNotice("");
    if (dictRef.current) { dictRef.current.finish("stop"); return; }
    if (transcribing) return;
    stopSpeaking();
    const engine = await dictationEngine();
    if (!engine) { setNotice("Dictation isn't available here."); return; }
    const base = text;
    const show = (said) => setText(joinDictation(base, said));
    const session = {};

    if (engine === "browser") {
      let heard = "";
      try {
        const handle = startBrowserDictation({
          onText: (said) => { if (said) { heard = said; show(said); } },
          onEnd: () => {
            if (dictRef.current !== session) return;
            dictRef.current = null;
            setListening(false);
            setLevel(0);
            setNotice((n) => n || (heard ? "" : DIDNT_CATCH));
            taRef.current?.focus();
          },
          onError: (err) => {
            if (err === "not-allowed" || err === "service-not-allowed") setNotice("Microphone access was blocked.");
            else if (err === "network") setNotice("This window's speech recognition needs a connection. Choose another engine in Settings → Voice.");
          },
        });
        session.finish = () => handle.stop();
        session.cancel = () => { dictRef.current = null; handle.cancel(); };
        dictRef.current = session;
        setListening(true);
      } catch (e) {
        setNotice(String(e?.message || e));
      }
      return;
    }

    const st = await voiceStatus();
    const preview = canPreviewDictation(st);
    const gate = silenceGate(DICTATION_GATE);
    let rec = null;
    let over = false;
    let previewing = false;
    let heard = "";
    let timer = null;
    const finish = async (how) => {
      if (over) return;
      over = true;
      clearInterval(timer);
      if (dictRef.current === session) dictRef.current = null;
      setListening(false);
      setLevel(0);
      if (!rec) return;
      if (how === "abort") { rec.cancel(); return; }
      if (how === "cancel") { rec.cancel(); setNotice(DIDNT_CATCH); return; }   // nothing was said
      const wav = await rec.stop();
      setTranscribing(true);
      try {
        const { text: said } = await transcribe(wav);
        if (said?.trim()) show(said);
        else if (!heard) setNotice(DIDNT_CATCH);
      } catch (e) {
        setNotice(String(e?.message || e));
      } finally {
        setTranscribing(false);
        taRef.current?.focus();
      }
    };
    session.finish = finish;
    session.cancel = () => finish("abort");
    dictRef.current = session;
    setListening(true);
    try {
      rec = await startRecording({
        onLevel: (lv) => {
          if (over) return;
          setLevel(lv);
          const r = gate.push(lv, performance.now());
          if (r !== "continue") finish(r);
        },
      });
    } catch (e) {
      over = true;
      if (dictRef.current === session) dictRef.current = null;
      setListening(false);
      setNotice(e?.name === "NotAllowedError" ? "Microphone access was blocked." : "The microphone isn't available.");
      return;
    }
    if (over) { rec.cancel(); return; }            // stopped while the mic was opening
    // The live words: re-read the recording now and then while you speak
    // (only with the computer's own engine; cloud dictation runs once, at the end).
    if (preview) {
      timer = setInterval(async () => {
        if (over || previewing || !gate.spoke) return;
        previewing = true;
        try {
          const { text: said } = await transcribe(rec.snapshot());
          if (!over && said?.trim()) { heard = said; show(said); }
        } catch { /* the final transcription still runs */ } finally {
          previewing = false;
        }
      }, PREVIEW_EVERY_MS);
    }
  }

  // Command hints: show when the message begins with / or !
  let hints = null;
  if (text.startsWith("/")) {
    const typed = text.split(" ")[0].toLowerCase();
    // Built-in commands, then enabled skills: "/deep-research <topic>" runs
    // that skill's procedure for this message (the server loads it).
    hints = [
      ...(room?.room === "projects" ? PROJECT_COMMANDS : room ? [] : slashCommands(name)),
      ...skills.map((s) => ({ cmd: "/" + s.name, desc: s.description, skill: true })),
    ].filter((c) => c.cmd.toLowerCase().startsWith(typed)).slice(0, 12);
  } else if (text.startsWith("!")) {
    hints = BANG_HINT;
  }
  // Keyboard picking (issue #54): the highlighted row, clamped when the list
  // shrinks as you type. Escape hides the list until the text changes again.
  const hintsOpen = Boolean(hints && hints.length > 0 && !hintsDismissed);
  const lastHint = hints && hints.length ? hints.length - 1 : 0;
  const activeIndex = Math.min(hintIndex, lastHint);
  const activeHint = hints && hints.length ? hints[activeIndex] : null;
  const activeHintId = hintsOpen && activeHint ? `${hintListId}-${activeIndex}` : undefined;
  function pickHint(h) {
    if (!h || h.cmd.includes("<")) return false;
    setText(h.cmd + " ");
    setHintIndex(0);
    setHintsDismissed(true); // the command is filled: hide the list until text changes again
    taRef.current?.focus();
    return true;
  }

  return (
    <div className={`relative rounded-2xl border bg-surface-raised/80 backdrop-blur-md shadow-soft ${dragging ? "border-brand ring-2 ring-brand/30" : "border-border/80"}`}
         onDragOver={onDragOver} onDragLeave={() => setDragging(false)} onDrop={onDrop}>
      {notice && (
        <div role="alert" className="absolute -top-8 left-2 right-2 truncate text-sm text-danger" title={notice}>{notice}</div>
      )}
      {reader?.speaking && <ReadingBar reader={reader} />}
      {hintsOpen && (
        <div id={hintListId} role="listbox" aria-label="Command hints"
             className="absolute bottom-full mb-2 left-0 right-0 rounded-xl border border-border bg-surface-raised shadow-pop overflow-hidden">
          {hints.map((h, i) => (
            <div key={h.cmd} id={`${hintListId}-${i}`} role="option"
                 aria-selected={i === activeIndex}
                 onMouseMove={() => setHintIndex(i)}
                 onClick={() => pickHint(h)}
                 className={`w-full flex items-center gap-3 px-3 py-2 text-left cursor-pointer
                   ${i === activeIndex ? "bg-surface-hover" : ""}`}>
              <span className="font-mono text-sm text-brand-deep shrink-0">{h.cmd}</span>
              <span className="text-sm text-fg-muted truncate">{h.skill ? "Skill · " : ""}{h.desc}</span>
            </div>
          ))}
        </div>
      )}
      {attachments.length > 0 && (
        <div className="flex flex-wrap gap-1.5 px-3 pt-3">
          {attachments.map((a, i) => (
            <span key={i} className="flex items-center gap-1.5 text-xs bg-surface-hover border border-border rounded-md px-2 py-1">
              📎 {a.name}
              <button onClick={() => setAttachments((x) => x.filter((_, j) => j !== i))}
                      className="text-ink-faint hover:text-ink">×</button>
            </span>
          ))}
        </div>
      )}
      {/* Short text → a single row with the controls on the side. As the text grows
          the textarea expands (up to MAX_H) and, past EXPAND_AT, the layout flips to
          a column so the controls drop to the bottom of the box. Same element order
          in both layouts, so the textarea never remounts (keeps focus while typing). */}
      <div className="p-2.5 flex flex-col gap-1">
        <input ref={fileRef} type="file" multiple className="hidden" onChange={onPick} />
        <textarea
          ref={taRef}
          value={text}
          autoFocus={autoFocus}
          onChange={(e) => { setText(e.target.value); setHintIndex(0); setHintsDismissed(false); }}
          onKeyDown={(e) => {
            // Command hints own the arrows/Tab/Enter/Escape while they're open.
            if (hintsOpen) {
              if (e.key === "ArrowDown") { e.preventDefault(); setHintIndex(activeIndex >= lastHint ? 0 : activeIndex + 1); return; }
              if (e.key === "ArrowUp") { e.preventDefault(); setHintIndex(activeIndex <= 0 ? lastHint : activeIndex - 1); return; }
              if (e.key === "Escape") { e.preventDefault(); setHintsDismissed(true); return; }
              if ((e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) && pickHint(activeHint)) {
                e.preventDefault(); return;
              }
            }
            if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); return; }
            // opencode-style: Tab flips Build ⇄ Plan in an empty project composer.
            if (e.key === "Tab" && !e.shiftKey && room?.room === "projects" && !text && setProjectMode) {
              e.preventDefault(); setProjectMode(projectMode === "plan" ? "build" : "plan");
            }
          }}
          aria-activedescendant={activeHintId}
          aria-autocomplete="list"
          rows={1}
          placeholder={listening ? "Listening…" : room ? (ROOM_PLACEHOLDER[room.room === "projects" ? (projectMode === "plan" ? "mensor" : "faber") : room.id] || `Message ${room.role}…`)
            : mode === "chat" ? `Message ${name}…`
            : mode === "setup" ? "What should we set up?"
            : `Ask ${name} to do something…`}
          className="composer-input resize-none bg-transparent outline-none px-1.5 py-2 text-prose placeholder:text-fg-subtle overflow-y-hidden max-h-[200px] w-full"
        />
        <div className="flex items-center gap-1 w-full flex-wrap">
          <button aria-label="Attach a document" title="Attach a document" onClick={() => fileRef.current?.click()}
                  className="h-9 w-9 grid place-items-center rounded-lg text-fg-muted hover:bg-surface-hover">
            {uploading ? <span className="text-xs">…</span> : <PaperclipIcon />}
          </button>
          {room?.room === "projects" ? (
            <ProjectModeSwitch mode={projectMode} onChange={setProjectMode} />
          ) : room ? (
            <RoomChip room={room} />
          ) : (
            <ModeMenu mode={mode} setMode={setMode} />
          )}
          {onOpenModelPicker && <ModelChip label={modelLabel} onClick={onOpenModelPicker} />}
          <span className="flex-1" aria-hidden="true" />
          {setReadReplies && (
            <button type="button" onClick={() => setReadReplies(!readReplies)} aria-pressed={!!readReplies}
                    aria-label={readReplies ? "Stop reading replies aloud" : "Read replies aloud"}
                    title={readReplies ? "Reading replies aloud: on (click to turn off)" : "Read replies aloud as they're written"}
                    className={`h-9 w-9 grid place-items-center rounded-lg hover:bg-surface-hover ${readReplies ? "text-brand" : "text-fg-muted"}`}>
              {readReplies ? <IconVolume size={18} stroke={2} aria-hidden="true" /> : <IconVolumeOff size={18} stroke={2} aria-hidden="true" />}
            </button>
          )}
          <button type="button" onClick={record} disabled={transcribing}
                  aria-label={listening ? "Stop dictation" : transcribing ? "Transcribing…" : "Speak a message"}
                  title={listening ? "Listening: stops when you stop talking (click to stop now)" : transcribing ? "Transcribing…" : "Speak a message"}
                  aria-pressed={listening}
                  style={listening ? { transform: `scale(${1 + Math.min(1, level * 8) * 0.25})` } : undefined}
                  className={`h-9 w-9 grid place-items-center rounded-lg hover:bg-surface-hover disabled:opacity-60 transition-transform duration-75 ${listening ? "text-danger" : transcribing ? "text-brand animate-pulse" : "text-fg-muted"}`}>
            {listening ? <IconPlayerStopFilled size={16} aria-hidden="true" /> : <MicIcon />}
          </button>
          {busy ? (
            <button aria-label="Stop" title="Stop" onClick={onStop}
                    className="h-9 w-9 grid place-items-center rounded-lg bg-fg text-bg">
              <StopIcon />
            </button>
          ) : (
            <button aria-label="Send" title="Send" onClick={submit} disabled={!text.trim() && attachments.length === 0}
                    className="h-9 w-9 grid place-items-center rounded-lg bg-brand text-white disabled:opacity-30 hover:bg-brand-deep transition">
              <SendIcon />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

// The phone's read-aloud bar: shown while a reply is being read, with pause /
// resume and stop (stop ends it for this reply; the switch stays on).
function ReadingBar({ reader }) {
  const { paused, index, total } = reader;
  return (
    <div className="flex items-center gap-2 px-3 pt-2.5 text-sm text-fg-muted" data-testid="reading-bar" aria-live="polite">
      <IconVolume size={15} stroke={2} aria-hidden="true" className="text-brand shrink-0" />
      <span className="truncate">{paused ? "Paused" : "Reading aloud"}{total > 1 ? ` · ${Math.min(index + 1, total)} of ${total}` : ""}</span>
      <span className="flex-1" aria-hidden="true" />
      <button type="button" onClick={paused ? reader.resume : reader.pause} aria-label={paused ? "Resume reading" : "Pause reading"}
              title={paused ? "Resume" : "Pause"} className="h-7 w-7 grid place-items-center rounded-md hover:bg-surface-hover text-fg">
        {paused ? <IconPlayerPlayFilled size={14} aria-hidden="true" /> : <IconPlayerPauseFilled size={14} aria-hidden="true" />}
      </button>
      <button type="button" onClick={reader.stop} aria-label="Stop reading" title="Stop reading this reply"
              className="h-7 w-7 grid place-items-center rounded-md hover:bg-surface-hover text-fg">
        <IconPlayerStopFilled size={14} aria-hidden="true" />
      </button>
    </div>
  );
}

// Phase 9: modes are picked from a list (Hermes-style), each shown as its
// Roman role with a one-line description. Replaces the old 3-way pill.
function RoleTile({ role, emblem, size = 22 }) {
  return (
    <span aria-hidden="true" style={{ width: size, height: size }} title={role}
          className="grid place-items-center shrink-0 rounded-md bg-accent-wash text-accent">
      <RoleEmblem role={emblem || role} size={Math.round(size * 0.72)} />
    </span>
  );
}

function ModeMenu({ mode, setMode }) {
  const options = MODES.map((m) => ({
    id: m.id, label: `${m.label} · ${m.role}`, description: m.description,
    leading: <RoleTile role={m.role} emblem={m.emblem} size={28} />,
  }));
  return (
    <SelectMenu label="Mode" value={mode} onChange={setMode} options={options}
                renderTrigger={() => {
                  const cur = modeById(mode);
                  return (<><RoleTile role={cur.role} emblem={cur.emblem} /><span className="text-fg">{cur.label}</span></>);
                }} />
  );
}

// Phase 12–13: a locked room shows its agent instead of the mode list — the
// room decides who answers, like Setup mode's Architectus.
function RoomChip({ room }) {
  return (
    <span className="inline-flex items-center gap-1.5 h-8 rounded-md px-2 text-sm text-fg" data-testid="room-chip"
          title={`${room.role} · ${room.title}: ${room.description || ""} This chat is locked to ${room.role}.`}>
      <RoleTile role={room.role} emblem={room.emblem} />
      <span>{room.role}</span>
      <IconLock size={12} stroke={2} className="text-fg-subtle" aria-label="locked" />
    </span>
  );
}

function ProjectModeSwitch({ mode, onChange }) {
  const opts = [["build", "Build", "Faber", "faber"], ["plan", "Plan", "Mensor", "mensor"]];
  return (
    <div role="radiogroup" aria-label="Project agent" className="inline-flex items-center rounded-lg border border-border p-0.5"
         title="Tab switches Build ⇄ Plan">
      {opts.map(([id, label, role, emblem]) => (
        <button key={id} type="button" role="radio" aria-checked={mode === id} onClick={() => onChange?.(id)}
                className={`inline-flex items-center gap-1 h-7 rounded-md px-2 text-sm transition
                  ${mode === id ? "bg-accent-wash text-fg" : "text-fg-muted hover:text-fg"}`}>
          <RoleEmblem role={emblem} size={14} />
          <span>{label}</span>
          <span className="hidden sm:inline text-2xs text-fg-subtle">· {role}</span>
        </button>
      ))}
    </div>
  );
}

// The model chip: shows the current model and opens the model picker overlay.
function ModelChip({ label, onClick }) {
  return (
    <button type="button" onClick={onClick} aria-label={`Model: ${label || "choose a model"}`} title="Choose a model"
            className="inline-flex items-center gap-1 h-8 max-w-[180px] rounded-md px-2 text-sm text-fg-muted hover:text-fg hover:bg-surface-sunken transition-colors duration-fast">
      <span className="truncate">{label || "Choose a model"}</span>
      <IconChevronDown size={12} stroke={2} aria-hidden="true" />
    </button>
  );
}

const PaperclipIcon = () => (<IconPaperclip size={18} stroke={2} aria-hidden="true" />);
const MicIcon = () => (<IconMicrophone size={18} stroke={2} aria-hidden="true" />);
const SendIcon = () => (<IconSend size={18} stroke={2} aria-hidden="true" />);
const StopIcon = () => (<IconPlayerStopFilled size={16} aria-hidden="true" />);
