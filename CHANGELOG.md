# Changelog

All notable changes to this project are documented here. The format is loosely
based on [Keep a Changelog](https://keepachangelog.com/).

## [2.5.0] — 2026-12-19

A large feature release: Phases 15–25 of the roadmap, plus fixes found while checking
them on the desktop and on real phones.

### Added
- **Turn quality (Phase 15):** the agent knows what is set up, delegates to sub-agents,
  keeps follow-up context and reports honest usage stats.
- **Automation run history (Phase 16):** every routine, watcher and reminder run is
  recorded and shown in an activity view, with Retry.
- **Trust layer (Phase 17):** standing rules, hard blocks, a vault you can edit,
  provenance for values copied from pages or mail, and read-URL exfiltration checks;
  the phone has its own Keystore vault and gate.
- **Connector Hub (Phase 18):** one place to sign in to Google and other services
  (auth code + PKCE, refresh, revoke), from Settings or from chat.
- **Quick Ask and screen context (Phase 19):** a global overlay on Windows with context
  chips (selected text, screenshot); on Android a long-press assistant sheet, tile,
  widget, bubble and Share target.
- **Proactive engine (Phase 20):** an attention budget for every nudge (urgency ×
  relevance × confidence, quiet hours), a morning brief, bill and follow-up reminders,
  with a desktop nudge card and phone notifications.
- **Android hands (Phase 21):** a linked agent can use the phone's tools; notifications
  (read, reply, dismiss), Health Connect, location and place reminders, hands mode,
  Shizuku, recorded skills, daily jobs and on-screen text recognition.
- **Voice (Phase 22):** "Hey <name>" wake word on Windows and Android, Indic voices, and
  a composer mic and read-aloud that work like the phone's.
- **Money and proof (Phase 23):** card checkout approved with a fingerprint-signed,
  single-use token (desktop, web and phone), spending caps and receipts; Razorpay test
  mode checked end to end.
- **Frontier features behind the Lab switch (Phase 24, off by default):** device mesh,
  situation timeline, Windows desktop control, cloud browser with take-over, Shadow
  Display on Android, agent mailbox and open commerce (Beckn/ONDC).
- **The phone on its own (Phase 25):** the Android app can run the agent without a
  server: Google Calendar, Contacts and Gmail, reminders, routines, watchers, run
  history, the trust gate, proactivity, MCP and memory.
- **Agent use v2:** web pages are read as a tagged tree and acted on by reference;
  desktop control left the Lab with screenshots, per-app "Allow for this chat",
  off-limits apps and an Esc-twice stop. Browser clicks and fills run without asking
  unless they pay or touch card details.
- Paste files and screenshots straight into the desktop composer.
- Brief view laid out in sections on desktop and phone; notifications use the app logo.

### Fixed
- Google sign-in started from chat uses the server's real port (no more refused
  callback in the desktop app); the sign-in button is readable.
- Raw tool-call text from some models no longer shows up as the reply (BUG-40).
- The agent's browser, Quick Ask and the live browser panel can be moved (BUG-41).
- Approved draft skills stay approved (BUG-42); the skill marketplace no longer stalls
  on an unreachable GitHub address (BUG-43).
- The agent uses its own browser and sign-ins instead of opening yours, and replies no
  longer carry whole page reads (BUG-38/39).
- Phone alarms are set silently and confirmed (BUG-36); phone diagrams render (BUG-37).
- Web UI: starter prompts on the empty chat (#55), keyboard pick for slash-command
  hints (#54), the configured assistant name in hints (#57), bundled JetBrains Mono,
  user message shown in session sends (#24).

### Changed
- Android build on AGP 9.5, Kotlin 2.5 and Gradle 9.9; Electron 45.7; protobuf ≥ 7.37.
- `cryptography` and `psutil` are listed requirements.

### Removed
- The Phase 26 "Doom" voice-and-screen experiment (dropped before release).

## [2.4.5] — 2026-12-12

Linux AppImage fixes from the first outside Linux report (#62), plus fixes that landed
since 2.4.4.

### Fixed
- **The Linux AppImage starts on Debian 12 and Ubuntu 22.04.** It was built on Ubuntu
  24.04, so its bundled Python needed glibc 2.38 and quit at once on older distros
  (`GLIBC_2.38 not found`). It is now built on Ubuntu 22.04 (glibc 2.35), and every
  release starts it inside Debian 12 and Ubuntu 22.04 containers before publishing.
  Reported by @flaviomartil.
- **The Linux installer explains instead of crashing when it can't open its window.**
  With no display, or no GTK/Qt backend, it says why and offers the terminal install
  (`--cli`); double-clicked, it shows an error dialog. The window itself still needs a
  bundled GTK/WebKit backend on Linux (open).
- **A hosted agent no longer crash-loops on a garbled saved key.** The Linux/macOS key
  vault's seed could change across restarts, so a key saved in Settings decoded to
  garbage and stopped the agent from booting. New keys use a stable per-vault key file,
  older ones are re-sealed, and a bad value is skipped with a warning instead of
  stopping boot. A key that was already garbled must be re-entered in Settings.
- **Telegram delivery failures show in Settings → Messaging** (a blocked bot or a wrong
  chat id used to fail silently).
- The installer window's first paint matches the Windows light/dark theme (#7).

### Added
- `--self-test` for the native installer: starts it, loads the bundle and exits (used
  by the release smoke test).

## [2.4.4] — 2026-11-30

Polish found while preparing the launch videos: sub-agents, web search, the Learning
Room gallery, Android reminders and the server installer.

### Fixed
- **Sub-agents get enough rounds to finish.** A model could cap a child at 4 tool rounds
  (`budget.max_steps`), and research children came back "partial" mid-search. A child
  now gets at least 8 rounds (never more than your Sub-agent step limit).
- **`site:` web searches no longer come back empty.** The search endpoint often returns
  nothing for `site:github.com …`. Such a search now retries without `site:` and lists
  that site's pages first, and the result says so.
- **Lesson diagrams appear in the topic's "Visuals & demos".** Diagrams the teacher draws
  inline (Mermaid) were never counted, so the gallery said "No diagrams yet" under a
  lesson full of them. Each is now recorded, titled from its own labels.
- **Re-running the server installer restarts the agent.** Re-running `deploy/install.sh`
  is the documented update, but it used `systemctl enable --now`, which leaves a running
  service on the old code. It now restarts the service. (The installer is fetched from
  `main`, so this applies to every install from now on.)
- **Android: a reminder confirms the time you asked for.** "Remind me at 9 PM" was
  confirmed as "20:59". The reminder itself fired on time; only the confirmation was
  rebuilt from a rounded-down delay. It now shows the due time.

## [2.4.3] — 2026-11-30

More fixes found while recording the launch demos: sub-agents, the memory graph, the
Learning Room and the coding agent.

### Fixed
- **Sub-agents get a token budget they can work in.** `delegate_task`'s `budget.max_tokens`
  counts every round's input and output, and each round re-sends the child's prompt and
  tools (~4k). A model that asked for 1,200 per child left all of them stopping "partial"
  after one search. Budgets below 20,000 are raised to 20,000, and the tool schema now
  says what the number covers.
- **Facts saved to core memory show up in the memory graph.** A core-memory save
  (`memory_save` with a block, which some models always use) stored plain text with no
  subject/predicate/object, so the graph stayed empty however much you told it. Each
  core save now gets its triple in the background, and the memory consolidation pass
  backfills facts already stored without one.
- **The approval card asks in plain words.** It reused the activity log's past-tense
  labels, so a pending delete read "Needs your approval to run Deleted a file". It now
  reads "Needs your approval to delete a file — <path>".
- **Learning Room checks no longer show as raw JSON.** When the teacher model typed its
  own question block and left it unclosed, the real question card after it was swallowed
  into one code block. An unclosed typed question block is now dropped like a closed one.
- **The coding agent finds tests in a plain Python folder.** Without a `pyproject.toml`,
  `setup.py` or `requirements.txt`, a repo of `.py` files with `test_*.py` tests got no
  test command, so `/test` had nothing to run. Such folders count as Python now, and
  plain `unittest` suites run with `python -m unittest discover` (no pytest needed).

## [2.4.2] — 2026-11-30

A fix release: the desktop app's hosted mode works again on Windows, and two bugs found
while recording the launch video are fixed.

### Fixed
- **The desktop app's own screens load.** Release builds turn off the
  `grantFileProtocolExtraPrivileges` fuse, which stops `file://` from reading inside
  `app.asar`. The connect screen ("Use a hosted agent…"), splash, error and reconnect
  pages all loaded blank on the installed app, so hosted mode couldn't be set up. They
  are now served through a private `namma-page://` scheme, and the fuse stays on.
- **A flagged web page no longer shows up in the answer.** When `web_extract` screened
  a page and flagged it for possible prompt injection, the agent took the page's URL in
  the result for a generated image and pasted the whole guarded page, warning markers
  included, above the model's reply (seen in a Telegram answer on 2.4.1). Flagged
  results are never surfaced as media now, and `web_extract` reports the page as
  `source` instead of `url`.
- **A `.env` saved with a byte-order mark works.** Windows PowerShell 5.1's
  `Set-Content -Encoding utf8` (and some editors) add one, and it stuck to the first
  key's name, so that key (often the provider key) silently went missing and the app
  showed the first-run wizard. The file is now read as `utf-8-sig`.

## [2.4.1] — 2026-11-30

A server-install release: the one-line VPS installer now finishes in minutes on a
1 GB box (Oracle Always-Free) instead of hanging or building for over an hour.

### Fixed
- **The installer downloads the prebuilt web UI.** Every release now attaches
  `namma-agent-webui-<ver>-<tree>.tar.gz` (+ `.sha256`). `deploy/install.sh` uses it
  when it was built from exactly the checked-out UI source (git tree hash), verifies
  the checksum, and only builds with Node as a fallback. On a 1 GB box the Vite build
  spent over an hour swapping.
- **Updates never keep a stale UI.** The installed UI records the source it came from
  (`dist/.source-tree`). Re-running the installer replaces the UI only when the source
  changed. Before, an existing `dist/` was kept forever.
- **No more hang on a needrestart dialog.** apt runs non-interactively
  (`DEBIAN_FRONTEND=noninteractive`, `NEEDRESTART_MODE=a`, `NEEDRESTART_SUSPEND=1`).
  On a stock Ubuntu 22.04 box, a "Pending kernel upgrade" dialog stopped `curl … | sudo bash`.
- **The Node fallback works on Ubuntu 22.04.** apt's Node 12 can't run Vite, so the
  installer fetches a checksum-verified Node 22 LTS (x64 or arm64) into a private
  folder. The build also gets a 1.5 GB heap, backed by the swap file, so it no longer
  dies with "JavaScript heap out of memory".
- Re-running the installer on a box where `/opt/namma-agent` belongs to the `namma`
  user no longer trips git's "dubious ownership" check.

## [2.4.0] — 2026-11-29

The first release of the **Namma Agent desktop app** and the **Android app**, a
redesigned interface, and a much more dependable agent. Everything since 2.3.2 is below.

### Highlights
- **A real desktop app for Windows** (Electron): a per-user installer and
  uninstaller, a tray icon, native notifications, start at login, `namma://`
  links, and **automatic updates** from GitHub Releases. Updating keeps your
  chats, settings and keys, and opens straight on the chat home.
- **A redesigned interface**: a Hermes-style layout with a slim title band,
  side panel (Runs, Plan, Files, Preview), status bar, command palette
  (Ctrl+K), settings that save themselves, five themes in light and dark, and
  painted-paper chat backgrounds.
- **Roman roles and personas.** The modes are roles (Imperator acts, Scriba
  talks, Architectus sets things up, Legatus does delegated work), and five
  personas (Caesar, Cicero, Augustus, Seneca, Aurelius) change *how* the
  assistant works. The main agent can now give a sub-agent the persona that
  fits its job.
- **WhatsApp, rebuilt**: link your own number by QR code or pairing code, or
  connect Meta's Business Cloud API, from one step-by-step panel.
- **A decision layer** around the model: cheap rules that make the calls with
  one right answer (open the secure key field, close a finished plan), so the
  model can't get them wrong, and a **setup planner** (a behaviour tree) that
  drives setup step by step while the model still writes the replies.
- **An Android app** that works like the desktop, links to your computer or a
  hosted agent, or **runs the agent on the phone itself**.
- **Connect from any device:** desktop, phone, browser and messaging apps reach the
  same agent, at home, on a VPS or over the internet, each with its own revocable key.
- **Sub-agents that run in parallel**, **tool search** (about 70 % fewer
  tool-schema tokens), and a **memory graph** you can browse.

### Android app (new)
Install `NammaAgent-<ver>.apk` from the Release (a native Kotlin/Compose app, Android 8+).
On first start it asks how to run: **link to your computer**, **link to a hosted agent**, or
**run the agent on this phone**. You can add several agents and switch between them any time.

- **Everything the desktop has, in a phone layout:** chats with live streaming, Thinking,
  tool steps, approvals and the plan; Agent · Chat · **Setup** modes (secure fields go
  straight to the vault); Projects; the Learning Room with native question cards and
  lessons; agents and personas; memory (facts, search, and the knowledge graph with pan,
  zoom, tap and **Fit**); automations; models (with the add-a-model wizard), tools, skills,
  the MCP catalogue, messaging and linked devices; every Settings section from the desktop.
- **Looks like the desktop:** the same five themes in light and dark, fonts (Cinzel, Gelasio,
  JetBrains Mono), Tabler icons, Roman emblems, coin medallion, engraved persona coins and the
  painted-paper backdrop, with a floating capsule bottom bar and the desktop's app icon.
- **Sub-agents:** a live strip above the composer, with a card per sub-agent (steps, result,
  tokens and budget) and **Stop**.
- **Workspace sheet:** the desktop's side pane in phone form. A button in the chat's top bar
  opens Runs, Plan, Files and Preview, grouped by prompt; tap a prompt to jump to it.
- **Leave a running chat and come back:** its thinking, steps, plan and pending approvals are
  all still there, and it keeps updating live.
- **Maths and diagrams** render with the desktop's own KaTeX and mermaid, with tap to zoom;
  a diagram's box keeps one height, so the chat never jumps while it loads. Tables line up,
  stripe across, wrap before scrolling and render maths in cells.
- **Read-aloud:** natural voices picked per language (Kannada, Hindi, Tamil, Telugu and more),
  Markdown read as sentences (tables row by row, links by their text, no emoji names),
  replies read while they stream, a player bar with pause, skip and speed, and
  Settings → Voice. Voice dictation uses the phone's own speech engine.
- **Token budget:** each reply shows time to first token and tokens used of the turn budget.
- **Notifications:** routines, watchers, reminders and finished background tasks reach the
  phone's inbox, also while the app is closed.
- **The agent on the phone itself** (no computer or server): pick a provider (Anthropic,
  Gemini, or any OpenAI-compatible one: OpenAI, OpenRouter, Groq, DeepSeek, Mistral, xAI,
  OpenCode Zen or a custom URL), paste a key and pick a model from the live list. Keys are
  sealed with the Android Keystore. It uses phone tools instead of a shell: web search and
  fetch, files in its own folder, reminders and notifications, memory, and actions you
  confirm (email, SMS, call, calendar, alarm, timer, map, share). Nothing is sent without you
  tapping Send; deleting a file, reading the clipboard or saving to Downloads asks first.
  Parallel sub-agents, approvals, the plan and Thinking work as on the desktop, with the
  desktop's persona and prompt rules, adjustable step limits, and rate limits waited out
  instead of failing the turn. (Projects and the Learning Room need a computer or server.)

### Connect from any device
One agent, reachable from every device you use. Each phone or computer pairs once with a
one-time code (QR or typed) and gets **its own key you can revoke** (Settings → Devices,
Telegram `/pair`, or `namma devices pair`). Pairing QRs are web links, so any camera app
opens them; the app's scanner also reads inverted codes.

| From | To | How |
|---|---|---|
| Desktop app | this computer | the default: the agent runs locally |
| Desktop app | a VPS / Oracle Cloud agent | **Hosted agent** (tray → Runs on, or Settings → Devices), **over SSH** with the key you already use: no open ports, domain or HTTPS; the pairing code is made for you on the server. In hosted mode nothing runs on your PC. |
| Phone | your computer, same Wi-Fi | Settings → Devices → **Allow phones on this Wi-Fi** (a key-protected listener on port 8765); the phone finds the agent by itself |
| Phone | your computer, anywhere | **Share over the internet** (cloudflared or ngrok) |
| Phone | a hosted agent | through the desktop app on the same Wi-Fi (it relays to the server; each phone still gets its own server key), or the agent's public URL from anywhere |
| Phone | nothing else | **run the agent on the phone** (above) |
| Browser | any agent | the same web UI at the agent's address, after pairing |
| Telegram, WhatsApp, Signal, Discord, Slack | your agent | full clients: chats, projects, lessons, personas, memory, routines and approvals |

- **Routes switch by themselves:** the desktop and the phone remember every address of an
  agent (SSH, public URL, Wi-Fi) and move to one that answers when you change networks.
- **A hosted agent that keeps working:** the desktop asks you to set it up again only when the
  server refuses the login (SSH key refused, host key changed, key revoked). Network trouble
  shows a *Reconnecting* page that retries by itself, and *This computer* no longer forgets
  the hosted agent: switch back from the tray or Settings → Devices.
- **A chat started on one device shows live on the others**, including its thinking and plan.
- **From source:** `namma serve --lan` and `namma serve --tunnel cloudflared|ngrok` print a
  pairing QR; remote callers must pair first.

### Added
- **Sub-agent step limit setting** (Settings → Behavior, desktop and phone,
  `delegation.max_steps`): 0 follows the main tool step limit. On the phone's own agent, the
  tool step limit and the sub-agent step limit are now settings too (they were fixed at 16 and 8).
- **Telegram is a full client.** It now has projects (`/projects`, `/project new`,
  `/note`, `/add`), Learning Room lessons (`/learn`, `/modules`, `/continue`) with
  tap-to-answer questions, `/persona`, `/memory`, `/remember`, `/routines`,
  `/status`, `/pair` and `/export`. You also get button pickers, a live "working…"
  status line, photos, and optional Allow/Deny approvals (`comms.approvals: ask`).
  Signal, Discord, Slack, WhatsApp and the terminal get the same commands as
  numbered lists. Guide: `docs/TELEGRAM.md`.
- **Learning Room teachers.** Module chats are now locked to **Magister**, a
  dedicated teacher, and the path chat to **Paedagogus**, a path guide. A behaviour
  tree runs each lesson: it grades your answers itself, re-teaches what you got
  wrong, gives hints instead of answers, and finishes a module only when you've
  mastered it and say you're confident.
- **Real questions in the chat**: choose one, choose many, true/false, number,
  fill in the blank, put in order, short answer, explain in your words and write
  code. Any of them can include a diagram or image. You also rate how sure you
  are.
- **Learner insights** on each topic: mastery per module and objective, accuracy
  by question type, confidence vs. accuracy, reviews due (spaced repetition),
  misconceptions, and a study shelf of flashcard decks and cheat sheets.
- **Projects coding agent.** Project chats are locked to **Faber** (Build) or
  **Mensor** (Plan, read-only), with a crew of sub-agents: Explorator, Censor,
  Probator and Scriptor. Point a project at your code folder; Faber reads, edits
  precisely, runs your tests and lint, and shows every change with a diff and
  Revert. Commands: `/init`, `/review`, `/test`, `/diff`, `/undo`.
- **Banners in normal chats** suggest the Learning Room when you're learning, and
  Projects when you're building something.
- **winget**: the manifest generator now targets the desktop installer
  (`winget install SanthoshReddy352.NammaAgent` once the release is published).
- **Desktop app** (`desktop/`, Electron 45): single instance, splash and error
  pages, remembered window position, a custom title bar matched to the theme,
  tray menu (show, new chat, start at login, keep running when closed, check
  for updates, logs, quit), a global show/hide shortcut (Ctrl+Alt+N), and
  locked-down renderer settings. Release builds turn off Electron's debugging
  fuses.
- **Installer and uninstaller** (`NammaAgentSetup-<version>.exe`, no admin
  needed). The uninstaller asks whether to keep your chats, settings and keys;
  Settings → About can uninstall everything in one step.
- **In-app updates**: Update now downloads with progress in the banner and in
  Settings → About, installs with the installer's progress window, and reopens
  the app.
- **Persona portraits** for all five Roman personas drawn the way the home-screen logo is (a coin with a
  theme-tinted engraving), readable in every theme; the default persona uses
  the logo itself.
- **Personas for sub-agents**: `delegate_task` and `background_task` take a
  `persona` (per task, too). Each persona lists what it is best for, so the main
  agent can pick one. The Runs tab shows each sub-agent's persona, its brief,
  the **complete system prompt** it ran under, every step, its result and its
  transcript.
- **Personas explained** in Settings → Persona: what a persona is, roles versus
  personas, and how sub-agents use them; persona cards show strengths and tone.
- **WhatsApp panel** (Settings → Messaging):
  - *Link my phone*: the session opens at once (no gateway step first), shows the
    QR with a refresh countdown, offers a pairing code instead, and walks
    through every state (connecting, waiting, expired, pairing, linked,
    reconnecting, unlinked, error) with the one action that fixes it. Send test
    message, Unlink, and "who can chat with the assistant" (only you, by
    default, through "Message yourself").
  - *Business Cloud API*: Verify with Meta (shows the business number, or
    Meta's error with a fix), a copyable webhook URL, a generated verify token,
    an optional app secret, and Send test message (falls back to the
    `hello_world` template outside the 24-hour window).
- **Decision layer** (`core/reflexes.py`, `docs/DECISION_LAYER.md`): rules that
  run at the end of a turn and show in the activity timeline as "Decision
  layer: …".
- **Setup planner** (`core/behavior_tree.py`, `core/setup_tree.py`): a behaviour
  tree ticks before the model on every setup turn. It opens the secure key
  field when a token is missing, adds a catalogue MCP server once its token is
  saved (with the usual approval card), reads back whether it connected, and
  answers "is it configured?" from the live status. The model gets a short note
  and only the tools that step needs (web search stays for fixes and services
  outside the catalogue). No extra model calls. In Agent mode it handles explicit
  MCP setup requests the same way, without limiting the agent's tools.
- **Any MCP server in setup**: catalogue names match even when spaced ("context 7"); optional keys
  aren't asked for; servers outside the catalogue get hints from the official MCP Registry
  (`mcp_registry_search`) and a fixed procedure; `mcp_add_server` accepts flat `name` + `url` or
  `command` (the DeepWiki "name" error is gone); and every server the model adds has its real
  connection status shown after the reply.
- **Settings → Security: add, replace or delete any secret by name.**
- **A wider MCP catalogue: 33 presets** (was 11), covering what Hermes Agent, Claude Code
  and Codex users reach for: DeepWiki, Microsoft Learn, Cloudflare and AWS docs, Hugging
  Face, Brave, Exa, Tavily, Firecrawl, Chrome DevTools, Sentry, Supabase, Stripe, Figma,
  PostgreSQL, MongoDB, Airtable, Notion, knowledge-graph memory, MarkItDown, Kubernetes
  and Terraform. Read-only modes where the server offers one.
- **Diagrams: Code, Image and Zoom.** Hover a rendered diagram to copy its Mermaid source,
  copy it as a PNG, or open it in the zoom/pan viewer (clicking the diagram does too).
- **Sub-agent reports read like chat replies**: the Runs pane and the dock above the
  message box render each report as Markdown (headings, tables, links) with a footer:
  Copy, time to first token, tokens (and cached), duration, and the budget it ran under.
  The collapsed card shows tool calls, rounds, tokens and time.
- **Drafts stay with their chat**: unsent text in the message box comes back when you
  return to a chat, and survives closing the app (a new chat's draft lasts until the app
  is closed).
- **Spelling in the desktop app**: right-click a misspelled word for suggestions and
  "Add to dictionary", plus Undo/Redo/Cut/Copy/Paste/Select all and link actions.
- A divider marks a persona switch mid-chat; the Personas tab explains what changes.
- **Side panel grouped by prompt**: Runs, Plan, Files and Preview list each
  prompt's sub-agents, plan and files under that prompt (newest first); click a
  prompt to jump to it in the chat. The panel is **resizable** from its left
  edge (drag, or arrow keys on the handle), and remembers its width.
- **Providers**: one catalogue of 52 providers drives setup and Settings, with
  OpenRouter sign-in (PKCE) and adapters for Amazon Bedrock, Google Vertex and
  Azure OpenAI.
- **Memory graph**: typed entities and relations with sources, a derived
  schema and salience ranking, and a redesigned Memory page (graph, schema,
  ranked lists, merge and rename).
- **Chat**: inline Mermaid diagrams, charts and sandboxed visuals; regenerate,
  edit, branch and delete; an in-chat model switch; a step inspector and plan
  card; Stopping and Queued states; reconnects resume a running reply.
- **Setup mode** for providers, models, MCP servers, Google, email and
  messaging, with secure key fields, a paste guard and real verification.
- **MCP**: an 11-preset catalogue (GitHub with toolsets and read-only mode),
  import, URL install, detection, Streamable HTTP, and background connects with
  live status.
- **OS voices**: read aloud with the system's own voices and Windows dictation.
- **Sub-agents that really run in parallel.** `delegate_task` takes a goal plus
  the context a sub-agent needs, or `tasks[]` to fan out (up to 3 at once). An
  "orchestrator" sub-agent may split its own work once more. Each result reports
  status, exit reason and whether it was cut short.
- **Sub-agents panel**: live status, current tool and a Cancel button.
  Cancelling a sub-agent cancels the ones it started; Stop cancels everything
  the turn started.
- Background tasks run on a bounded pool and post their report into the chat
  when they finish; new `cancel_background_task`.
- `scripts/delegation_eval.py`: a 20-task delegation eval (`--mock` for an
  offline check of the harness; `--openai-model` and a hard `--max-tokens` cap
  for live runs).
- **Tool search.** Past 40 enabled tools, each request sends only the core tools
  plus `tool_search` / `tool_describe` / `tool_call`; the model finds the rest on
  demand (same approval rules).
- **Toolset profiles** (General, Productivity, Code, Research, Minimal) and a
  tool-search mode switch in Settings → Toolsets.
- **Usage log of every model call**, including background work (memory writer,
  compaction, titles, summaries, watcher checks, sub-agents), with the
  cache-read ratio in Settings → Status. Optional per-turn token budget
  (`conversation.turn_token_budget`).
- **In-turn context budget**: past 60 % of the model's context window, old tool
  outputs are cleared, then earlier history is summarized.
- The assistant knows its own install, config and data paths, and `about_namma`
  reports the live setup (models, MCP servers, toolsets).

### Changed
- The composer's model chip shows your real default model ("No model set up" when there is
  none) instead of the built-in `big-pickle` placeholder.
- On Android, the bar above the composer shows only the current prompt's sub-agents and plan,
  as on the desktop.
- Lessons stream live with the same chat UI as every other chat.
- **Setup mode stays on setup.** "What can you do?" describes only setup work;
  writing, research or coding requests get a one-line pointer to Agent mode; a
  tool outside the current setup step is refused instead of run.
- **The dock above the message box shows only the current prompt's** sub-agents
  and plan. A new prompt starts clean; earlier ones stay in the side panel.
- **Imperator delegates big work on its own**: three or more independent parts
  that each need tool work go to parallel sub-agents (with a fitting persona),
  told to use their tools and cite sources.
- **The secure key field appears in Agent mode too.** When you ask to set up a
  service whose token isn't stored (for example "configure the GitHub MCP
  server"), the field opens even if the model only asks for the token in chat,
  and a follow-up like "I can give you the token" gets it as well. Telegram and
  other channels never get one.
- **A finished plan stops spinning.** When a turn ends with only its last step
  still marked in progress, that step is ticked; an unfinished step shows a
  paused icon once nothing is running.
- **After an update the app opens on the chat home.** The provider wizard now
  appears only when no model is configured at all.
- **Tray icon and app icon match**: the tray shows the same light tile and
  statue as Start and the taskbar, with bolder lines at small sizes.
- WhatsApp's *Link my phone* option answers only you by default (your own
  "Message yourself" chat) instead of anyone when no number is set.
- WhatsApp needs `neonize` 0.12.4 or newer (and `protobuf` 7.36 or newer).
- The date now rides the latest message at day resolution, so the system prompt
  stays cache-friendly; OpenAI requests carry a per-chat `prompt_cache_key`.
- API keys saved in Settings go to the secrets vault instead of `.env`.
- **Your settings now live in one user config, `data/user_config.yaml`** (or
  `$NAMMA_DATA_DIR/user_config.yaml`), written by Settings, the setup wizard and
  `namma config set`. The documented `config.yaml` is never rewritten. An existing
  `config.local.yaml` is migrated automatically on first start and renamed
  `config.local.yaml.migrated`. In Docker, the user config and `.env` live in the
  data volume and survive an image rebuild.
- Lab (security) and Home Assistant tools are hidden from the model until enabled.
- Model profiles use the `provider.fallback` chain.
- Paths with `..` are accepted (the resolved path is checked); the app may edit its
  own install folder (with approval).

### Removed
- Leftover Cognee plugin fallbacks and the unused `memory_nudge_every` setting.

### Security
- **WhatsApp Cloud API webhooks only obey your number** (`NAMMA_WHATSAPP_TO`).
  Before, anyone who messaged the business number could drive the agent. With
  `NAMMA_WHATSAPP_APP_SECRET` set, requests without Meta's valid
  `X-Hub-Signature-256` are refused.
- Auto mode no longer overrides an explicit "always decline" policy: scheduled
  routines, watchers and the `/v1` API keep declining destructive tools.
- Remote-channel turns now get a trust-based approval policy. `owner` channels are
  allowed; `trusted` channels are declined unless `comms.trusted_can_run_destructive: true`.
  Previously destructive tools ran with no gate at all.
- `.env` writes reject line breaks, NUL and invalid key names.
- `/api/upload` streams to disk with a size cap (`server.max_upload_mb`, default 50)
  and never overwrites an existing file.

### Fixed
- **Thinking and plan disappeared when you left a running chat** and came back, on the phone
  (on-device or linked to a computer), and on the desktop after a reload or for a chat started
  on another device. Reopening a running chat now shows its thinking, steps, plan and pending
  approvals, and keeps updating live.
- **The phone chat jumped while a diagram loaded.** A diagram's box now gets its height before
  it's drawn and keeps it; the exact height is remembered for next time.
- Diagrams stuck on mermaid's error "bomb" until the chat was reopened; a diagram that doesn't
  parse is retried with its labels quoted and reported to the model (phone and desktop).
- The Android memory graph's **Fit** button did nothing (the graph vanished).
- Learning Room chats started on the phone showed up as normal chats on the desktop.
- Groq's gpt-oss models failed on the second step of every tool turn ("property
  'reasoning_content' is unsupported").
- On-device agent: provider rate limits are waited out instead of failing the turn; requests
  that are too large are retried with older tool results trimmed; a sub-agent that runs out of
  steps still reports what it found.
- Android tables: columns line up, rows are striped across the whole table, wide tables
  wrap to fit the screen before scrolling, and maths in cells renders.
- Settings → Model showed "no key" for a configured provider: the server now sends
  `key_set` for provider connections. A new contract test checks every field the phone
  app reads against the real server.
- Stopping a reply, then editing or regenerating the prompt, no longer hides the
  new reply's thinking steps, plan and sub-agents.
- **A failed turn's error disappeared when you switched chats or reloaded**: it was only
  shown live. Errors are now saved with the chat (as their own kind of turn that never
  reaches the model), along with the prompt if the turn failed before saving it.
- **A new chat's sent text came back in the next new chat**: the draft is now cleared the
  moment you send.
- **A new chat could vanish from Chats while its first reply was running.** It was listed
  at once as "Untitled session", but a refresh 1.5 s later replaced the list with the
  server's, which only knows chats whose first message is saved (that happens after the
  prompt is prepared). The list now merges: a just-started chat stays listed until the
  server has it, then takes its title.
- **Some diagrams couldn't be zoomed or copied** (the viewer showed a broken image): a
  label with a line break became HTML inside the SVG, which isn't valid as an image.
  Diagrams now use plain SVG text labels and export through `XMLSerializer`.
- **The image viewer's controls sat under the desktop window buttons**; they're now a
  bar at the bottom centre.
- **Switching chats flickered**: every message replayed its fade-in, diagrams re-rendered
  from a placeholder, and images reloaded without their size. Now only new messages
  animate, rendered diagrams are cached, and images keep their size.
- **Caesar's and Seneca's sidebar coins were dark blobs**: their engravings are much
  denser than the others, so every portrait is now brought to the same ink density, with
  a lighter variant for small sizes.
- **Parallel tool results were shown on the wrong steps.** When several searches or page
  reads ran at once, the activity timeline and the sub-agent trail attached each result
  to the newest running step of the same tool, so the order came out reversed (a Milvus
  result under a Qdrant query). The model always received the right results; only the
  record the user reads was wrong. Steps now match by call id.
- **Sub-agent reports were cut at 6,000 characters**, leaving long research reports
  without their last sections; the limit is now 20,000.
- **Page reads skip site chrome**: `web_extract` reads a page's main content region, so
  GitHub and docs pages no longer spend the budget on "Skip to content… You signed in…",
  and each extract is labelled with its URL.
- **Sub-agents with web tools follow an evidence rule**: cite the exact page behind each
  claim, say what kind of source it is, write "not found" instead of substituting a
  weaker source, and label estimates.
- **The WhatsApp QR never appeared.** The bundled WhatsApp library (`neonize`
  0.3.18) was rejected by WhatsApp as outdated (error 405) before any QR was
  issued. The app now requires 0.12.4, and the panel warns about an old version.
- **Desktop notifications from a development run turned into "Electron"** after
  the first one. Electron 45 wrote its own `Electron.lnk` for the app's ID because
  no shortcut carried its (random, per-run) toast activator. Each build now has a
  fixed ID pair written onto its own shortcut, and a stray shortcut is removed.
  Releases show "Namma Agent", development runs "Namma Agent (Dev)".
- **Stop now actually stops a turn.**
  - An in-flight model call is abandoned within ~0.2 s and no more tokens reach the
    chat.
  - The remaining tool calls are skipped, a running shell command is killed, and a
    pending approval card releases.
  - A new prompt sent right after Stop now waits for the stopped turn to finish
    instead of running alongside it in the same chat.
- `delegate_task` no longer leaves the parent turn writing into the hidden sub-agent
  session. The parent's Stop button reaches the child, a child step cap applies when
  the parent is unlimited, and unknown toolsets return an error listing the valid ones.
- Requests never send more than 128 tools (OpenAI/Gemini limit); MCP tools are trimmed
  first and MCP tool names are capped at 64 characters.
- Settings changes to the agent's loop and context knobs apply live; config setters no
  longer leave background runners on a stale config.
- A second launch focuses the running window instead of starting a duplicate backend
  plus a second window and tray icon.

### Changed
- New defaults: `tool_result_max_chars: 24000` (overflow saved to
  `<data>/tool_outputs/`), `tool_loop_limit: 40`. `read_file` pages with
  `offset`/`max_chars`; `find_files` skips dependency and build folders.
- The assistant is told to use `render_diagram` rather than raw Mermaid blocks.
- Project tracking moved to `PROGRESS.md`. Hackathon, presentation and Cognee-era
  documents were removed, and `data/checkpoints/` is no longer tracked.

## [2.3.2]

### Added
- **Self-hosting (Phase 6)**: `server.host`/`server.port` bind config
  (loopback default) with **access-token auth** on every API call + the
  websocket when set (`NAMMA_AUTH_TOKEN`; UI unlock screen);
  `NAMMA_DATA_DIR` relocates all runtime state; one-line VPS installer
  (`deploy/install.sh`: swap file, systemd unit with `MemoryMax`, token
  generation), `Dockerfile` + `docker-compose.yml` (non-root, healthcheck,
  loopback publish), server-lite 1 GB config profile, and four beginner-proof
  guides (`docs/DEPLOY.md`, `DEPLOY_ORACLE.md`, `DEPLOY_VPS.md`,
  `GATEWAYS.md`); CI now builds and smoke-tests the server image.
- **System tray icon** (Windows/Linux/macOS, pystray): show/hide window, live
  gateway status, open-in-browser, quit. Optional — app runs without it.
- **Start-on-login toggle** (Settings → Behavior): HKCU Run key on Windows,
  XDG autostart on Linux. `GET/POST /api/autostart`.
- **Windows toast actions**: notifications are real Action-Center toasts with
  Reply / Open buttons that deep-link into the chat UI; balloon fallback kept.
- **WSL awareness** in environment memory: distros in the HOST prompt block,
  `/mnt/<drive>` ↔ `<Drive>:\` path translation, `\\wsl$\` passthrough.
- **winget packaging**: `installers/winget/generate.py` emits the manifest set
  for a published release (silent install via the installer's `--cli` mode).
- **Docs site**: MkDocs Material + GitHub Pages workflow; new
  `docs/WHY_NAMMA.md` and `docs/BENCHMARKS.md` (published memory benchmark,
  offline recall@5 = 92%).

### Fixed
- `run_shell` no longer inherits stray virtualenv PATH entries (e.g. a leftover
  Hermes venv shadowing `python`); the agent's own interpreter now resolves first.

### Changed
- README overhauled around the trust/measured-memory/watchers/Windows story
  (Cognee-era content removed); ARCHITECTURE/COMMS/INSTALL docs updated to the
  current architecture (trust model, watchers, self-review, Phase 5 polish).

## [2.2.8] — Namma Agent Installer

### Changed
- **Installer Updated for Better User Experience**

## [2.2.7] — Namma Agent Installer

### Changed
- **Installer Updated for Better User Experience**

## [2.2.6] — Namma Agent Installer

### Changed
- **Installer Updated for Better User Experience**

## [2.2.5] — Namma Agent Installer

### Changed
- **Installer Updated for Better User Experience**

## [2.2.4] — Namma Agent Installer

### Changed
- **Installer Updated for Better User Experience**  
- **Update the Theme of the Application**  

## [2.2.3] — Namma Agent Installer

### Changed
- **Installer Updated for Better User Experience**  
- **Used Pywebview2 + React for the Installer UI**  

## [2.2.2] — Namma Agent Build/Release

### Changed
- **Fixed GitHub CI & Release Workflows for Namma Agent**  
- **Fixed Bundling Issues**  

## [2.2.1] — Namma Agent GitHub Workflow

### Changed
- **Fixed GitHub CI & Release Workflows for Namma Agent**  

## [2.2.0] — Renamed to Namma Agent

### Changed
- **Project renamed to Namma Agent** — *Intelligence for Everyone. Your Trusted
  AI Companion. Your Agent, Your Advantage.* A full rename, not just docs:
  - **Package:** the `friday/` package is now `namma_agent/`; run it with
    `python -m namma_agent`. All imports (`from namma_agent…`), the
    `NammaAgentService` class, the `useNammaAgent` web hook, and the `about_namma`
    / `exit_namma` tools were renamed accordingly.
  - **Environment variables:** `FRIDAY_*` → `NAMMA_*` (`NAMMA_API_KEY`,
    `NAMMA_TELEGRAM_TOKEN`, `NAMMA_CONFIG`, `NAMMA_LOG_LEVEL`, …). `ASSISTANT_NAME`
    is unchanged. **Existing `.env` files must migrate their keys.**
  - **Data paths:** `data/friday.db` → `data/namma_agent.db`, `logs/friday.log` →
    `logs/namma_agent.log`, `~/.friday/` → `~/.namma_agent/` (skills, tools,
    personas, browser profile). **Existing databases/profiles must be moved or are
    recreated fresh.**
  - **Default assistant name:** the configurable display name now defaults to
    *Namma Agent* (was *FRIDAY*); set `assistant.name` / `ASSISTANT_NAME` to call
    the assistant anything you like — the mechanism is unchanged.
  - **Docs:** the README and `docs/` set were rewritten under the new name, and
    [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) was redesigned to document the
    current codebase — Projects (FTS5/BM25 RAG + injection screening), the Learning
    Room (scoped teacher agent, conversational assessment, confidence gate),
    deterministic memory auto-capture, shareable packs, and document conversion —
    with ten new architectural-decision entries.

## [2.1.0] — Project knowledge bases + Learning Room v2

### Added
- **Project documents (multi-document RAG)** — upload up to 25 files (10 MB
  each) per project. Each file is text-extracted, screened for prompt injection
  (`core/docscan.py`), chunked structure-aware with overlap, and indexed into
  SQLite FTS5 (`core/docindex.py`). The agent grounds project chats via
  `search_project_documents` (BM25 ranking, per-document diversity, neighbour
  stitching, file/section citations) with a data-not-instructions guard around
  every excerpt. Flagged files are quarantined out of retrieval until the user
  explicitly trusts them (Documents panel in the project view).
- **Cross-session project continuity** — a project chat's system prompt now
  carries summaries of the project's earlier conversations (auto-summarized
  when a new project chat opens) plus a `search_project_history` tool, so a
  session days later picks up where the last one left off.
- **Learning Room: path chat** — each topic's overview thread is now a
  dedicated "Path chat" (button on the dashboard): ask about the path, reshape
  it, and set **standing teaching preferences** (`set_teaching_preference`,
  e.g. "research every answer") that apply in every module from then on.
- **Learning Room: React Flow path view** — a Claude-style List/Flow toggle on
  the topic dashboard; the Flow view renders the path as generous module cards
  on a pannable, zoomable infinite canvas (status colors, minimap, click to
  open a module).
- **Syllabus → path** — upload a school/college syllabus (PDF/DOCX/…) in the
  "New topic" modal; Namma Agent screens it (injection or non-syllabus content is
  flagged, nothing is built), verifies it is a syllabus, infers the learner's
  level automatically, and builds the module path from it.
- **Learning Telegram nudges** — module-completion progress pings
  (`learning.notify_progress`) and "it's been a while" reminders for idle
  topics (`learning.nudge_after_days`, riding the opt-in
  `scheduler.run_in_background` switch).

### Fixed
- **Path chat opened as a blank "new chat"** — the overview session is now
  seeded with a path-chat welcome (new `POST /api/learning/{id}/session`), and
  its breadcrumb shows `Learning Room / Topic / Path chat` with the back arrow
  landing on the topic dashboard.
- **Quiz checks drifted into plain text** — the teaching contract now mandates
  `pose_quiz` for every comprehension check (plain-text checks aren't tracked
  and don't count) and at least one visual per concept, not just the first.
- **Module completion was unreliable / chats mixed** — completion now goes
  through an explicit confidence gate ("do you feel confident about this
  module?"): yes → the teacher MUST call `mark_module_complete`; no → it probes
  the shaky ideas and re-teaches. Completion drops a "Module complete →
  Continue to <next module>" card into the chat (opens the next module's own
  thread), and a finished module's chat becomes review-only — it refuses to
  teach new content and redirects to the next module, so lessons never bleed
  between module threads.
- **Path state-awareness** — quizzes and completions are attributed to the
  module whose *thread* they happen in (not the global "current" pointer), and
  jumping ahead to a not-yet-reached module asks for confirmation first.

- **Broken inline images ("Not Found")** — `render_diagram` retries transient
  mermaid-cli failures and rescues `-1`-suffixed output files; the contract and
  tool errors forbid the model from fabricating `/api/media/…` links; dead
  links degrade to an "image — unavailable" chip instead of a broken icon.
- **Turns ending on a dangling "Check:"** — announcing a check now obligates a
  `pose_quiz` call in the same turn.
- **Genuine syllabi flagged on upload** — scanner false positives fixed
  ("you are now …" needs persona-changing language; hidden-unicode threshold
  raised above normal PDF-extraction noise) and the syllabus analysis retries
  once with an explicitly generous is-it-a-syllabus rule.

- **Quiz cards vanished on chat reopen** — posed quizzes are now persisted as
  `quiz` turns (kept out of the model's message history) and restored in place
  — after the assistant message that posed them, already answered with the
  learner's pick — when the chat is reopened.
- **Dashboard quiz history is now clickable** — each check expands to the full
  question: every option (correct one ticked, a wrong pick marked) plus the
  explanation; the full quiz payload is stored with each result.

- **"Could not parse the syllabus analysis"** — the analysis JSON now parses
  even when the model wraps it in prose or code fences (balanced-object
  extraction, string-aware); verified end-to-end against the real failing PDF.
  Upload failures are no longer mislabelled "Document flagged" — only actual
  security flags say that; transient errors say "try again". Syllabus warnings
  are capped to a short readable note.
- **Polish & optimization** — auto-sent "[build path]" prompts are hidden when
  reopening the path chat; persisted quiz turns are excluded from conversation
  search (no JSON noise in recall); topic resolution is skipped for non-learning
  chats on session open; React Flow is code-split and loads only when the Flow
  view is opened (main bundle 806→627 kB).

### Changed
- **Quizzes no longer dead-end** — answering a quiz hands the result back to
  the teacher, which must keep the lesson moving: next in-module step, or
  module completion (with celebration) when everything is covered.
- **Teaching contract** — research-backed pedagogy: recall warm-ups (spaced
  retrieval practice), one running example continued across modules (module
  recaps persist via `mark_module_complete(recap=…)`), Socratic hints before
  answers, early-exit when the learner's goal is met, and a hard curriculum
  boundary: content reserved for later modules is never taught or teased early.

## [2.0.0] — Cloud-only rebuild

Namma Agent (then named FRIDAY) was rebuilt from the ground up as a **cloud-only**
assistant. The entire
application now lives in the `namma_agent/` package; the legacy local-model /
intent-recognizer / PyQt stack was removed.

### Added
- **Provider-agnostic brain** — native Anthropic, OpenAI, and Google providers
  plus a generic OpenAI-compatible client (Ollama, LM Studio, opencode, custom
  base URL), with a config-driven fallback chain.
- **One agent loop** — generate → call tools → loop → final answer, with token
  streaming, native tool calling, and a bounded/cancellable turn.
- **Tool registry** — ~55 auto-discovered tools across files, shell/system, web,
  browser, network, security, weather/news, smart home, vision, documents,
  scheduler, memory, tasks/goals, focus, skills, comms, workspace, and MCP.
- **Cross-session memory** — single SQLite store (sessions/turns/facts with FTS5),
  curated `USER.md` / `MEMORY.md` notes, and session summaries.
- **Skill system** — `SKILL.md` procedural memory with a learning loop
  (`create_skill` / `update_skill`).
- **Voice** — local Piper TTS (spoken answers + narration) and push-to-talk STT,
  both degrading gracefully without audio hardware.
- **Web UI** — React + Tailwind chat with a live tool/progress timeline, mode
  switch (chat/agent), stop button, attachments, and a settings panel.
- **Messaging bridges** — Telegram (inbound + outbound) and Discord; MCP client.
- **Configurable assistant name** — `assistant.name` in `namma_agent/config.yaml`
  (or the `ASSISTANT_NAME` env var) renames the assistant everywhere from one place.

### Removed
- The entire legacy v1 tree: intent recognizer, planning/routing layers, the
  domain stores, the local GGUF/llama stack, kokoro, the PyQt GUI, the terminal
  CLI, and the old Next.js docs site.
- The legacy root scaffolding (`config.yaml`, `requirements.txt`, `setup.sh/ps1`,
  `SETUP_GUIDE*.md`, `STATUS.md`) and the `docs/` planning archive. Setup and run
  instructions now live in the [README](README.md).
