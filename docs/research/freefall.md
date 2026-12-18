# Freefall's Windows client: notes for Doom (Phase 26.0)

Read 2026-12-17 from Freefall **v0.3.0** (`8fc22dd`, MIT), cloned to `.research/freefall`
(gitignored). These are notes in our own words. Under D-31 no Freefall code is copied into
Namma: we take ideas only. Freefall's macOS and Linux parts are skipped while Doom is
Windows-only (D-32).

## Shape

- One Rust binary, `freefall-windows`, talks to a local Python "brain" over a loopback WebSocket.
  The brain holds the planner and the safety gate; the client holds capture, UI Automation,
  input and the hooks.
- Modes: dry-run (the default), background and guide. **Drive (real input) is refused in the
  Windows build**, because the consent UI doesn't exist yet. The drive code is tested only with
  fakes and a CI fixture app, never on a real desktop.
- Brain authentication: the client starts the brain with a random 32-byte owner token in an
  environment variable. Each session proves both sides with an HMAC over a fresh nonce. Until
  then the client acts on nothing. *Idea for 26.11:* the hands helper and the shell should
  prove each other the same way, never sending the token itself.

## Capture

- Windows.Graphics.Capture, one capture item per monitor (`CreateForMonitor`). A free-threaded
  frame pool holds 2 frames; each frame is read back through a D3D11 staging texture and
  JPEG-encoded with WIC. It waits up to 2 s for the first frame.
- Full screen is the **primary monitor only**. The longer edge is fitted to 1920 px.
- Private mode: one capture item per top-level window of the target app, composited on black.
  If any window capture fails, no frame is sent.
- Windows draws its **yellow capture border** while a session runs, and Freefall accepts it.
- *Ideas for Doom:* per-monitor items; a composite-on-black Private mode; no frame when a part
  fails (never send a partly masked frame).

## Change gate (Python brain, `capture/gate.py`)

- A 96×60 greyscale thumbnail, scored by the mean absolute difference (0–255) against the last
  kept thumbnail. A frame is kept when the score is ≥ 1.5, or after a 2 s heartbeat.
- JPEG quality 70, bilinear downscale.
- *For Doom:* 26.4 planned 64×36 and a 3 s heartbeat. Measure both on real screens before
  choosing (`scripts/doom_spike/`).

## UI Automation

- `ElementFromHandleBuildCache` with one cache request (control view, whole subtree) per read:
  one cross-process call instead of one per property. Namma's current reader walks with
  per-element calls through PowerShell.
- `IsPassword` is in the cache; a field's value is fetched afterwards, and never for a password
  field or anything under one. A password field is never acted on by element.
- Background actions: Invoke, Toggle, SelectionItem, ExpandCollapse, `ValuePattern.SetValue`,
  SetFocus. Raw keys and clicks are **posted as window messages** to the target's own windows
  (`WM_CHAR`, `WM_KEYDOWN`, button messages; `WindowFromPoint` checked against the target), so
  the pointer never moves. Shortcuts with modifiers need drive mode.
- Key messages go to the target thread's focus window. When the app is in the background and
  Windows reports none, it tries the caret window, then the active window, then the topmost.

## Input (drive)

- `SendInput`, every record tagged with a constant in `dwExtraInfo`.
- **Typing: one character per `SendInput` call with a 15 ms pause.** Their finding: bursts lost
  and repeated characters in Windows 11 Notepad, and even 6 ms pacing corrupted 2,000-character
  runs. Lines over 1,000 characters (~15 s) are refused, and the model is told to split them.
  This contradicts 26.5's "chunks of 64 per call", so Doom must measure correctness, not just
  speed (see the spike).
- Before every character after the first, typing stops if: the user pressed a key or button,
  scrolled, the hooks were lost, a modifier is held, or another window came to the front.
- Refused while the user holds Shift, Ctrl, Alt or Win; keys the agent itself holds don't
  count.
- Punctuation goes through `VkKeyScanExW` on the foreground window's keyboard layout.
- Held keys and buttons are tracked, and let go on stop, takeover, a cut-short `SendInput`, and
  exit.
- Private mode: every point and key press must land on the target's window, and keys go out
  only while it is in front.

## Hooks: takeover and Esc twice

- `WH_KEYBOARD_LL` + `WH_MOUSE_LL` on their own thread, never swallowing input.
- Events carrying the agent's tag are ignored; everything else is the user.
- If the hook loop fails (`GetMessageW` returns -1), the session stops as if Esc was pressed
  twice: losing the hooks must never mean losing the stop.
- Takeover applies only while commands run or the agent holds a key. In background and guide
  modes the user can keep working.
- **Elevated windows:** Windows doesn't pass input meant for an admin window to a non-elevated
  process's hooks, so Esc twice may not be seen while such a window has focus. The client warns
  about this before the first frame. *Doom should say the same, and 26.6's watchdog must not
  treat that silence as "hooks lost".*

## Windows list and Store apps

- Windows are listed with `EnumWindows`, `IsWindowVisible`, `IsIconic`, `DWMWA_CLOAKED` (hidden
  virtual-desktop windows) and `DWMWA_EXTENDED_FRAME_BOUNDS` (the real frame without the
  shadow).
- A process is identified by pid + creation time, so a reused pid can't be mistaken for it.
- Store apps are found by their own executable (`Notepad`, `CalculatorApp`), never by
  `ApplicationFrameHost`, which draws every Store app's frame.
- `WindowsTerminal` is refused as a target: its tabs can hold other programs.

## Coordinates

- Per-monitor DPI aware v2: points are physical pixels and every display reports scale 1.
- Private mode stays on the monitor that showed most of the app when the session began.

## Safety bits worth copying as ideas

- Shift+Delete always asks; Win+L and Win+R ask; `cmd` maps to the Windows key on Windows.
- Typed text goes through shell deny rules (no typing commands into Run boxes and the like).
- Before the first frame, it says which hosted services will get the screen, text or audio.
  Hosted decider and speech services are used only when the user named them.
- Only one Freefall at a time: a second launch is refused by the running brain.

## What it doesn't have on Windows (gaps Doom fills)

Real-input drive mode in a shipped build, on-screen drawing, an agent cursor, multi-monitor
full-screen capture, voice push-to-talk (only when a hosted STT is named), a code-signed MSI,
and any real-desktop test of drive.
