# Namma Agent — Feature Plan 2027: the proactive agent that lives on your devices

> Status: **proposal** (2026-12-12). Nothing in this file is built yet. Each item will
> move to `PROGRESS.md` as a phase when work starts. The competitor and platform facts
> come from public pages read on 2026-12-12 (sources at the end). Many of these
> products are weeks old, so recheck the facts before you rely on them.

---

## 0. The one-paragraph strategy

Every big competitor launched in Sept–Dec 2026 is a **cloud VM with a browser**:
Meta Muse ("Muse Secure VM"), OpenAI dots (its own cloud computer), and Claude Duet
(its own cloud computer and browser). n8n's Nod is the same idea in local Docker.
None of them can act on **your phone**. Each locks you to one vendor's model, and the
paid ones cost $20–$500 a month. Dots and Duet are also not offered in the UK, the
EEA or Switzerland.

Namma Agent already runs on the user's own desktop, VPS and Android phone, with any
model. The plan is to turn that into the moat: **one open agent spread across your
devices.** It sees what you see, answers a wake word or a hotkey, acts in your real
apps, proves every risky action was approved, and reaches out first, but only when
that is worth the interruption.

Three tracks:

| Track | Goal | Section |
|---|---|---|
| **A. Parity** | Close the gaps that make Namma look behind: secure vault and payments, accounts, OAuth connectors, a cloud browser, the brief and task inbox | §3 |
| **B. Presence** | A wake word, an overlay and screen context on Android and desktop: the Gemini / Siri / Copilot "pop up anywhere" feel | §4 |
| **C. Android hands** | The agent acts on the phone, not just hands the user an intent to tap | §5 |
| **D. Unique engineering** | Mechanisms no competitor ships today | §6 |
| **E. Proactive core** | Proactivity as an engine with a budget, not a cron job | §7 |

---

## 1. Where Namma Agent stands today (audit, 2026-12-12)

**Already strong (keep and build on):**
- Any provider (Anthropic, OpenAI, Google, OpenAI-compatible) with fallback chains.
- **Routines** (`core/routines.py`) and **watchers** (`core/watchers.py`): trigger →
  LLM "only if it matters" gate → notify/act. This is a real proactive base that
  Hermes lacks.
- Engram memory graph, skills learning loop, sub-agent delegation, a reflex layer
  (`core/reflexes.py`), checkpoints.
- Six messaging bridges (Telegram, WhatsApp, Signal, Slack, Discord, console) plus the
  app inbox.
- The OS keyring vault (`core/secrets.py`) and outbound redaction.
- A device gateway with per-device keys, LAN/tunnel access and a hosted VPS mode.
- A native Android app (Kotlin/Compose) with an on-device agent loop
  (`device/DeviceAgent.kt`, `PhoneTools.kt`).
- An Electron desktop app with a global shortcut (`Ctrl+Alt+N` toggles the main window).

**Gaps found in the code:**

| Gap | Evidence | Why it matters |
|---|---|---|
| No secure fill: the model would see any password or card it uses | Browser tools pass values through the model; there is no domain-bound fill | Nod, Muse and Duet all claim "the model never sees the secret" |
| No payment rail, spending caps or per-payment CVC prompt | — | Muse and Duet use one-time cards via Link / Shop Pay; Nod asks for the CVC each time |
| Approval is one flag (`destructive=True`) checked in the loop | `core/tools.py` | Nod runs a separate server-side trust check; dots has four rule levels |
| Google Workspace runs only through the community `gws` CLI | `tools/gws.py` | The project says future work moves to Google's official CLI. Google also announced that agents must connect through its MCP servers or CLI, with dedicated OAuth clients, enforced from **2027-02-01** (verify the exact terms) |
| No OAuth for MCP or connectors | `mcp/catalog.py:102` leaves OAuth-only remote MCP servers out; `core/oauth.py` handles only OpenRouter PKCE | Most hosted MCP servers (Notion, Linear, Atlassian, GitHub, Slack…) use OAuth |
| No multi-account handling | One `gws` login; `mail.accounts` is IMAP only | Duet and Nod let you link several accounts to one connector |
| Android tools hand off intents; the user finishes the action | `PhoneTools.kt`: `send_sms`, `compose_email`, `calendar_event` open the target app | This is the gap the owner reported |
| No wake word, overlay, assistant role or screen context on any platform | Manifest has no `VoiceInteractionService`; desktop hotkey only shows the main window | Gemini (Alt+Space), Copilot ("Hey Copilot") and Siri all pop up over the current app |
| No live view or takeover of a running browser task | — | Duet, dots and Muse let you watch and take over |
| Proactivity is per-routine, with no global budget or context | Routines and watchers fire on their own | Proactive agents get muted when they nag |
| **No run history for routines, watchers or reminders** | `routines.py` `run_routine` keeps only `last_run_ts`, which is set even when the run failed. Errors and delivery failures only go to the log. An empty result is dropped silently. Watchers keep one `last_result` string that the next check overwrites | The user can't tell whether a run happened, when, how, or if it worked. A proactive agent you can't check is one you stop trusting |

### 1b. Turn-quality bugs to fix before any new feature (owner report, 2026-12-13)
Traced in the code and in the installed app's database. Details and steps are in
`PROGRESS.md` Phase 15 (BUG-24 to BUG-28).

| Problem | Cause found |
|---|---|
| Agent mode doesn't know Setup mode; it gives wrong setup answers and claims changes it never made | `_AGENT_PREAMBLE` never mentions Setup mode; the live setup snapshot is only in Setup mode; setup tools can be deferred behind tool search |
| Sub-agents fail partway | 8 of 37 runs ended `partial / step_limit` with a parent-chosen budget of 8 steps; `delegate_task` still said ok, so the parent redid the work |
| A follow-up question re-reads the whole project | History keeps only the final text plus a list of tool names; tool results are dropped when the turn ends |
| Token stats wrong; no cost; sub-agent cost missing | Cache reads left out of the headline; `delegate` usage never added to the turn; background calls not attributed; Gemini thinking tokens likely uncounted; no price table |
| TTFT wrong | The clock starts inside the agent loop (misses transit and queue wait); Namma's own text (planner fence, cards) stamps it |

---

## 2. Competitor landscape (Dec 2026)

| | **Nod** (n8n) | **Hermes Agent** (Nous) | **Muse** (Meta) | **dots** (OpenAI) | **Claude Duet** (Anthropic) | **Namma today** |
|---|---|---|---|---|---|---|
| Runs where | Your machine, Docker (workspace + Chromium + server) | Local / Docker / SSH / Modal / hosted | Cloud "Secure VM" | Cloud computer + browser; can attach your PC | Cloud computer + browser; Mac app | Your desktop, VPS, phone |
| Model choice | Any (20+ providers, ChatGPT sign-in) | Any | Muse Spark only | GPT-6 Astra only | Opus 5.5 only | Any |
| Open source | Apache-2.0 | MIT | No | No | No | Yes |
| Proactivity | Schedules ("report only on change") | NL schedules, briefings | Works after the app is closed; suggests on its own | Always on; contacts you only to review | Morning brief, checks every few hours, follows up quiet threads, Tasks tab | Routines + watchers with an LLM gate |
| Secrets | Vault fills logins server-side; model never sees them | — | Secure storage the agent uses without seeing | Credentials via enterprise identity | Passwords typed into a form outside the chat | OS keyring vault; no secure fill |
| Payments | Card stored without CVC; CVC typed per payment | — | Link by Stripe one-time card | — | Link / Shop Pay one-time card capped at the approved amount; trading and transfers blocked | None |
| Safety gate | Server-side "dark-room" checker: separate call with no tools or web content; must quote your words | Sandboxes | "Sentinel" agent gates outbound; read/write split per service | 4 rule levels: proceed / wait for request / ask / hand off | Asks before send/pay/sign/delete; outbound classifier for credentials | `destructive` flag + approval cards |
| Connectors | Composio + MCP; multi-account | Plugins, MCP | Built-ins + API keys + browser | Granted apps, Agent 365 | 6,000+ connectors; multi-account; no M365 yet | MCP (token only), `gws`, IMAP |
| Phone | Telegram/WhatsApp chat | Chat apps | iOS/Android app; read notifications (incident) | ChatGPT app | iOS/Android app (no calls/texts) | Native app + on-device agent (intents) |
| Wake word / overlay | No | No | Wake word on AI glasses; "Muse Charm" device | Avatar; OpenAI device reported for 2027 | No | No |
| Price | Free (BYO key) | Free; hosted $20–200/mo | $20 / $100 per month | Pro+, $500/mo plan | Included in Pro/Max/Ultra/Team | Free (BYO key) |

**What to learn from each:**
- **Nod:** enforce rules in the **server, not the prompt**. Use a separate checker that
  never sees untrusted content and must quote the user. Fill secrets after the model
  decides, never through the model.
- **Muse:** read/write permission split per connector; an agent email address; one-time
  cards. Its incidents (blocked by Amazon for not identifying itself and capturing
  credentials; notification access that leaked a Signal message) show what **not** to
  do. The agent must identify itself, and notification access must be scoped and visible.
- **dots:** four-level standing rules; named specialist agents; watch-and-take-over browser.
- **Duet:** the proactive UX pattern (brief → Tasks tab → only you mark done → follow-ups);
  one-time card capped at the approved amount; a hard-blocked list (trading, moving money,
  other people's accounts).
- **Hermes:** plugins that add tools, hooks, themes and integrations; many sandbox backends.
  Namma already reached Hermes parity in Phases 3–9.

---

## 3. Track A — Parity features (what they have, Namma lacks)

### A1. Sealed Vault and Secure Fill — "the model never sees the secret" `P0`
- **Store:** logins, cards (number + expiry, **never the CVC**), TOTP seeds and session
  cookies, sealed in the existing OS vault (`core/secrets.py`). On Android the store is
  StrongBox/Keystore.
- **Placeholders:** the model only ever handles handles like `vault://amazon.in/login`.
  The **browser driver** (`core/browser_controller.py`, Playwright) swaps in the real value
  at `fill()` time, after the action passed the gate (A2).
- **Domain binding:** a secret fills only on its registered eTLD+1, over HTTPS, in a
  top-level frame. This blocks phishing pages and injected iframes.
- **Output scrubbing:** page text and screenshots that come back to the model are scrubbed
  of vault values. The existing redaction map grows to cover vault values.
- **Per-payment CVC:** asked on the phone (biometric sheet) or in a desktop secure
  dialog, used once, never stored.
- **Visible surface:** Settings → Vault (logins, cards, TOTP, per-domain fill history).
- Tests: placeholder resolution, domain mismatch refusal, scrubbing of echoed values.

### A2. Server-side Action Gate (policy engine) `P0`
This replaces the single `destructive` flag with a policy decision on **every** side effect.
- **Standing rules, four levels** (as in dots): `auto` · `only when I asked` · `ask me` ·
  `never / hand to me`. They are set per tool, connector, domain, amount and recipient.
- **Quote-bound check** (as in Nod): for any action not covered by a rule, a separate
  model call with **no tools and no untrusted content** must cite the user's exact words
  that authorize it. Code then verifies the quote exists in a *user* turn. No match means
  ask.
- **Hard-blocked list** (as in Duet): trades, moving money between accounts, other
  people's accounts, changing account security settings, accepting terms. The gate
  refuses these and hands them to the user.
- **Taint tracking:** tool results from web, email or notifications are marked
  untrusted. Any action argument copied from a tainted span (a recipient, URL or amount)
  forces `ask`. This is the CaMeL-style data-flow idea, implemented as span provenance
  in `core/agent.py`.
- **Audit ledger:** every decision, with its rule, quote and evidence, goes to the
  existing audit table. The UI shows "why this was allowed".

### A3. Accounts, sessions and OTP `P1`
- **Multiple identities per service** ("work Gmail", "personal Gmail"), each with its own
  OAuth grant (A4), browser profile (persistent context directory) and cookie jar.
- **OTP without the model:** email codes are fetched server-side from the linked mailbox
  and typed in directly. SMS codes come through Android's SMS User Consent API (the user
  taps once). TOTP is generated from the vault. The code never enters model context
  (Nod does the same).
- **The agent identifies itself:** when a site asks, and in the user agent where
  appropriate. This avoids Muse's Amazon problem.

### A4. Connector Hub: OAuth 2.1, MCP authorization, the end of `gws` `P0`
- **Generic OAuth broker:** generalize `core/oauth.py` into a provider-neutral
  authorization-code + PKCE broker with refresh tokens, sealed in the vault, scoped
  least-privilege, and revocable from Settings.
  - Callback: `http://127.0.0.1:<port>/api/oauth/<provider>/callback/<nonce>` on desktop;
    the `namma://oauth` deep link on Android; `server.public_url` for VPS installs.
- **MCP authorization:** support the MCP spec's OAuth flow (metadata discovery, dynamic
  client registration where offered). The OAuth-only remote servers that
  `mcp/catalog.py` leaves out today can then join the catalogue.
- **Read/write split** per connector (as in Muse), shown as two toggles.
- **Google Workspace migration:**
  1. A `Connector` interface (`capabilities`, `accounts`, `health`). `tools/gws.py`
     becomes one adapter, the fallback.
  2. Primary path: Google's **official Workspace MCP servers / official CLI**, signed in
     through the **verified Namma OAuth client** (decision 2), published from a new owner
     account. Desktop uses a loopback redirect, Android its own client, and VPS installs
     a redirect relay page. Bring-your-own client ID stays as the fallback.
  3. Gmail's restricted scopes need Google's yearly security assessment, so they are a
     second submission after the non-restricted scopes.
- **First-party connectors, by priority:** Google (Gmail, Calendar, Drive, Docs, Sheets,
  Tasks, Contacts); **Microsoft 365 / Outlook via Graph** (Duet doesn't support it yet);
  Notion; Slack; GitHub; Todoist; Spotify; Zoom; Dropbox.
- **Long tail:** an optional bridge to an aggregator (Composio, Pipedream Connect, or
  self-hosted Nango/OpenConnector). It is off by default because the credentials then
  live with a third party.
- **The Setup agent runs on the hub.** Setup mode (`setup_tools.py`, `setup_tree.py`)
  connects every service through the hub instead of its own `gws`/IMAP paths:
  - connector tools (catalog, connect, status, accounts, test, disconnect);
  - a planner branch that goes name → client → sign-in card → callback → test call →
    honest read-back;
  - a live sign-in card in chat;
  - short-lived sign-in links (or device flow) on Telegram and WhatsApp.
- **Any OAuth service, not just the presets.** When the user names a service with no
  preset, the Setup agent builds a custom connector:
  1. check for a remote MCP server in the registry;
  2. discover the OAuth endpoints (RFC 8414 / OpenID well-known), or read them from the
     developer docs, treating them as untrusted: HTTPS, the service's own domain, and
     confirmed by the user;
  3. register a client dynamically (RFC 7591), or guide the user through creating an
     OAuth app, with the client secret going straight into the vault;
  4. save the definition without secrets;
  5. generate tools from the service's OpenAPI spec, or add one request tool locked to
     its API base URL, with the token attached by the server;
  6. verify with a real test call.

  The same path covers API keys and the device flow. It is honest when a service only
  allows reviewed apps.
- **Plugins:** extend `skill_market` into **plugin bundles** (tools + skills + connectors +
  UI cards + hooks), with a manifest, signatures and a permission prompt at install.

### A9. Payments: intents first, guarded card checkout where needed `P1` (decision 5)
- **Default: intents.** UPI (`upi://pay`) or the merchant's own payment page or app. The
  user pays with their own PIN or app; the agent never holds money.
- **Guarded card checkout (Nod-style)**, only where a card is the only way:
  - off by default, per card and per merchant domain;
  - the card is stored in the vault **without the CVC**;
  - merchant login uses vault credentials through domain-bound secure fill;
  - an approval card shows the exact amount read from the page, confirmed with a
    fingerprint that mints a single-use capability token (D2, D3);
  - code re-reads the amount before submitting and stops on any change;
  - the CVC is typed by the user for each payment and never stored;
  - a **sealed OTP reader** with **no network and no tools** reads only the bank's
    newest OTP (SMS or mail), checks the merchant and amount when present, and passes
    only the digits to the fill step. The OTP never enters model context or logs;
  - caps, a merchant allowlist, no saved cards or subscriptions, never on banking,
    wallet or crypto sites;
  - receipt to the ledger, a one-tap kill switch.

### A5. Cloud browser with live view and takeover `P1`
- A Docker Chromium sandbox on the user's own VPS (self-hosted only, decision 6) (the Nod / Duet pattern), alongside the
  existing visible local browser.
- Stream it to desktop and phone (CDP screencast over the existing `/ws`). **Take over**
  hands control to the user for logins, captchas and checkouts, then returns it to the agent.

### A6. Brief, Task inbox, follow-ups `P1`
- **Morning brief** card (calendar, mail triage, commitments, weather, commute, bills due).
- **Tasks tab** across web, desktop and Android: the agent proposes, drafts and
  progresses. **Only the user marks a task done.**
- **Quiet-thread follow-ups:** "You asked Ravi for the invoice 5 days ago; no reply.
  Draft a nudge?"

### A7. Realtime voice and presence `P2`
- Full-duplex voice through realtime APIs (OpenAI Realtime, Gemini Live) when the
  provider has them; the current STT → LLM → TTS path stays as the fallback.
- Animated persona coin "presence" (listening, thinking, acting) on overlay and lock screen.

### A8. Agent mailbox `P2`
An address the user forwards receipts and tickets to (for example through Cloudflare
Email Routing to the VPS). Watchers parse what arrives.

---

## 4. Track B — Presence: wake word, overlay and screen context

How the big assistants appear (research summary):
- **Gemini on Windows** (Sept 2026): a native app; **Alt+Space** opens a floating panel
  over the active window; the shortcut can be rebound.
- **Gemini / Assistant on Android:** the app holds the system **Assistant role**
  (`VoiceInteractionService` + `VoiceInteractionSession`). A long press on power or home,
  or a corner swipe, opens a top-level overlay window. The **Assist API** gives the
  assistant the current screen's structure and a screenshot. `FLAG_SECURE` windows are
  excluded.
- **Copilot on Windows:** an opt-in wake word with **on-device spotting**: a 10-second
  in-memory audio buffer, never stored, nothing sent until detection. It works only while
  unlocked and not when other audio plays. A **floating voice UI** appears at the bottom
  of the screen, and the taskbar shows the microphone indicator.
- **Siri (iOS 27):** opens from the Dynamic Island, with on-screen awareness and App
  Intents for actions.

### B1. Android: become the default assistant `P0`
- Implement `VoiceInteractionService`, `VoiceInteractionSessionService` and
  `VoiceInteractionSession`. Request `RoleManager.ROLE_ASSISTANT`.
- On invocation (long-press power, gesture, headset button), show a **half-sheet overlay**
  over the current app with mic, text, the screen context and suggested actions.
- `onHandleAssist()` gives `AssistStructure` (view tree text) and `onHandleScreenshot()`.
  This is the Play-compliant way to answer "what's on my screen?" and act on it, with no
  accessibility service needed.
- Extras: Quick Settings tile, home-screen and lock-screen widgets (Glance), a **chat
  bubble** (Bubbles API) for ongoing tasks, and a share target ("share to Namma").

### B2. Wake word everywhere `P1`
- **Engine:** an openWakeWord-family model (Apache-2.0) as ONNX/TFLite. On Android,
  microWakeWord-class models are small enough for phones; Home Assistant ships it on
  Android. Train a custom "Hey <assistant name>" model; the phrase follows
  `assistant.name`.
- **Android:** a foreground service of type `microphone`, started from a visible
  activity, with a persistent notification. Options: "only while charging", "only on
  Wi-Fi at home", and an auto-pause on low battery.
- **Desktop:** a Python or Electron worker runs the spotter with the Copilot privacy
  model: a ring buffer in RAM, never written, an off switch in the tray, a visible
  indicator, and no listening while locked.
- Detection opens the overlay in voice mode. Audio goes to the cloud STT/LLM only after
  the wake word.

### B3. Desktop overlay ("Quick Ask") `P0`
- A second Electron `BrowserWindow`: frameless, transparent, always on top, centred at
  the top third. **Alt+Space** by default and rebindable (`Ctrl+Alt+N` stays for the full
  window).
- **Context chips**, each one the user's choice: selected text (simulated copy, then
  the clipboard is restored), active window title and app, a screenshot or region
  capture, the file under the cursor in Explorer/Finder.
- Results expand inline. "Open in full chat" continues the session in the main window.
- **Floating voice orb** at the bottom of the screen for wake-word sessions (the Copilot
  pattern).
- Linux: the XDG GlobalShortcuts portal on Wayland, `globalShortcut` on X11.

### B4. Desktop screen understanding and control `P2`
Act through accessibility trees before falling back to vision:
- Windows: UI Automation.
- macOS: the AX API.
- Linux: AT-SPI.

Trees are cheaper and more reliable than screenshot-only computer use. Each action passes
the A2 gate.

---

## 5. Track C — Android hands: the agent acts, not just suggests

### 5.1 What people do on their phones every day (mini research)
Indians average about **3.4–4 h/day in apps** (Sensor Tower; InMobi). Time goes mostly to
social and messaging, video, gaming and commerce. AI apps are a fast-growing new daily
habit (VTION/IAMAI 2025–26). Translated into agent jobs:

| Daily job | Today on the phone | What Namma should do |
|---|---|---|
| Messaging (WhatsApp/Telegram/SMS groups) | Open each app, scroll, reply | Summarize unread groups from notifications; **reply in place** via notification actions; draft and send on approval |
| Payments and bills (UPI, cards, recharges) | Open the UPI app, find the biller, pay | Track bills from SMS and email; prepare a **UPI intent** (`upi://pay`). The user confirms with the UPI PIN, a built-in human approval step |
| OTPs and bank alerts | Copy OTP; ignore alerts | Consent-based OTP fill (A3); an **expense ledger** parsed on the device from bank SMS and notifications |
| Commute and travel | Cab apps, maps, train status, PNR | Leave-now alerts from calendar + traffic; boarding passes and PNRs pulled from mail onto the lock screen |
| Food and grocery reorder | Open the app, find the last order | "Reorder usual" via app deep links, with UI automation in the Full build (§5.3) |
| Calendar and reminders | Manual entry | Create events directly through the Calendar Provider (no intent hand-off); turn a screenshot or message into a reminder |
| Calls | Unknown callers, missed-call follow-up | `CallScreeningService` role: label spam; after a call, offer "remind me to call back" |
| Photos and documents | Endless gallery scrolling | Search photos by content and text (MediaStore + cloud vision on request); bills, IDs and tickets filed into a "Docs" folder |
| Media | Switch apps to pause or skip | `MediaSessionManager` control: play, pause, skip, "play my focus playlist" |
| Phone upkeep | Storage full, battery drain, DND | Storage cleanup suggestions, battery hogs (UsageStats), DND and modes by context |
| Health and habits | Separate apps | Health Connect read (steps, sleep) feeding the brief and nudges |
| Language | Mixed-language messages | Translate or summarize notifications in Kannada, Hindi, Tamil, Telugu and more; code-mixed voice input |

### 5.2 Action tiers on Android (from safest to strongest)

| Tier | Mechanism | Examples | Distribution |
|---|---|---|---|
| T0 | Intents and deep links (today) | Open maps, compose | Play |
| T1 | **Platform APIs with runtime permissions** | Calendar/Contacts write, alarms, media control, DND, Health Connect, MediaStore, UsageStats, geofences, activity recognition | Play |
| T1+ | **NotificationListenerService** | Read notifications, **reply through their RemoteInput actions**, dismiss, summarize | Play (sensitive, so a clear disclosure is needed) |
| T2 | **AppFunctions** | Expose Namma's own functions to Gemini and other agents now. Calling *other* apps needs the privileged `EXECUTE_APP_FUNCTIONS`, so watch that API | Play |
| T3 | **AccessibilityService "Hands" mode** | Drive any app's UI from the accessibility tree: reorder, fill forms, multi-step flows | **Sideload / F-Droid / GitHub "Full" build only.** Play only allows autonomous accessibility use for verified accessibility tools, and assistants are not eligible |
| T4 | **Shizuku / wireless ADB** (power users) | Input injection, app standby, settings, and the **Shadow Display** (§6, D1) | Full build |
| T5 | **Desktop-driven ADB** | The desktop agent drives the paired phone over USB/Wi-Fi ADB (scrcpy-style) | Desktop |

Two build flavors: **`play`** (T0–T2) and **`full`** (T0–T4). Both come from one
codebase with a Gradle `productFlavors` split and use the same signing keys as today.

### 5.3 "Hands" mode design (Full build)
- Before any change, show a prominent disclosure and get consent, plus a **per-app
  allowlist**.
- A **red border overlay** shows whenever the agent is driving. Stop by a double press
  on volume-down or a shake.
- **Never-touch list:** banking and UPI apps, password managers, `FLAG_SECURE` windows,
  the Settings security pages.
- The model sees a compact accessibility-tree representation (role, text, bounds,
  actionable), with screenshot + vision only as a fallback. Every action passes the A2
  gate, which runs on the phone for on-device runs and is mirrored to the server.

---

## 6. Track D — Unique engineering (no competitor ships these)

### D1. Shadow Display — background phone automation `P2` (Full build)
Gemini's screen automation runs tasks in an **on-device "virtual phone environment"**, so
it doesn't take over your screen. Namma can do something similar in the open:
- Through Shizuku (shell privileges), create a `VirtualDisplay` and launch the target
  app on it (`ActivityOptions.setLaunchDisplayId`).
- Drive it with injected input and read it via screenshots and accessibility.
- Mirror it live into a small picture-in-picture card the user can tap to take over.
- **Result:** "reorder my usual from <app>" runs while you keep using your phone.
- Risk: OEM restrictions on secondary displays. Feature-detect, and fall back to
  foreground Hands mode.

### D2. Proof-carrying actions: capability tokens instead of trust `P1`
Every side effect needs a **capability token** minted by the gate (A2), macaroon-style:
- **Caveats** limit it, for example `merchant=swiggy.in`, `amount≤₹600`,
  `expires=21:00`, `recipient∈{Amma}`, `uses=1`.
- **Sub-agents and routines get attenuated tokens.** A sub-agent can narrow its token
  but can never widen it. A prompt-injected sub-agent therefore *cannot* spend more,
  email someone new, or act later than allowed.
- The **executor** (a separate module from the model loop) checks the chain of HMACs
  before running. The token and caveats are logged in the audit ledger.
- This makes "the agent may book a cab under ₹400 for my 6 pm meeting" a precise,
  checkable grant instead of a prompt instruction.

### D3. Biometric approval as a cryptographic signature `P1`
- Approvals for risky actions, from any device, are signed by an **Android Keystore key
  that requires user authentication** (StrongBox where present, fingerprint or face per
  use). The server verifies the signature before minting the D2 token.
- An approval card shown on the desktop can be confirmed with **the phone's
  fingerprint**: cross-device, like a passkey.
- A prompt-injected agent, a compromised channel or a stolen device key **cannot forge
  an approval**. Today an approval is just a button press over the WebSocket.

### D4. Device mesh routing `P1`
The agent picks **where** each step runs:
- Phone: UPI, SMS OTP, biometrics, camera, location.
- Desktop: heavy browser work, files, IDEs.
- VPS: always-on watchers and the cloud browser.

It uses the existing device gateway (`core/devices.py`) plus a capability advert per
device (battery, network, unlocked, apps installed). Example: "Pay the electricity
bill" → the VPS finds the bill in mail → the phone gets a UPI intent → the user enters
the PIN → the VPS files the receipt.

### D5. Recorded skills that heal themselves `P1`
- The user **shows** a flow once (Android accessibility events, or desktop UIA + browser
  CDP). Namma compiles it into a **deterministic replay script** with semantic selectors
  (text, role, relative position), not coordinates.
- Runs cost **zero model tokens**. When a selector drifts, the model is called only to
  repair that step, then the script is updated and versioned (ties into the existing
  `skill_capture.py`).
- Play policy explicitly allows *deterministic, rule-based* automation from a static,
  human-defined script. Recorded macros may therefore fit the Play build where free-form
  Hands mode does not. **Confirm this with a policy review before shipping.**

### D6. Commitment tracker `P1`
- Extract **promises** from messages, mail and meetings in both directions: "I'll send
  the deck by Friday" (yours) and "Will share the PO tomorrow" (owed to you).
- Each becomes a node in Engram with a due date and a source link. The proactive engine
  (§7) follows up at the right time with a draft ready.
- Duet follows up quiet threads; this goes further and tracks the promise itself.

### D7. Situational context timeline (on device) `P2`
- A local, encrypted timeline on the phone: notifications (metadata), calendar, coarse
  location and places, activity (driving, walking), DND/focus, connected Bluetooth
  (car, earbuds).
- It answers "what is the user doing right now?" without sending raw sensor data
  anywhere. Only a one-line situation summary ("driving to office, ETA 20 min, meeting
  at 10") goes to the cloud brain. This respects the cloud-only-brain invariant, because
  no model runs on the device.

### D8. Undo for actions (compensating transactions) `P2`
- Checkpoints undo file edits; extend that to **actions**. Each connector action
  registers a compensation: unsend within the window, delete the event, archive the
  draft, cancel the order link.
- The audit ledger gets an **Undo** button while the compensation window is open, and
  **dry-run previews** for browser flows ("this is the form I'm about to submit").

### D9. Open-commerce and India-native rails `P2`
- **UPI-intent payments:** the PIN is the human approval, and the agent never holds money.
- **ONDC / Beckn protocol:** search, order and track across open-network sellers through
  an open protocol instead of scraping closed apps. No US competitor will do this.
- **Indic voice:** Indian-language STT/TTS providers (for example Sarvam, AI4Bharat or
  Bhashini APIs) as a voice provider option; code-mixed input; regional-language
  notification summaries.
- **DigiLocker / e-documents:** read-only document fetch where an official API exists.

### D10. Injection canaries `P1`
- Plant per-session **honeytoken** strings in the system context. If any outbound action
  (email body, form field, URL) contains one, the gate blocks it and raises an alert.
- Cheap, deterministic, and it catches exfiltration that the taint tracking (A2) missed.

---

## 7. Track E — The proactive core

A proactive agent fails in two ways: it is silent when it matters, or it nags until
muted. Duet checks "every few hours"; dots pings "only when something needs review".
Namma should decide **when an interruption is worth it**.

### E0. Run history and activity for every automation `P0` (do first)
Every routine, watcher check, reminder and background task writes a **run record**, so
the user can always see whether it ran, when, how, and whether it worked.
- **Run record** (new SQLite table `automation_runs`):
  - Identity and trigger: kind, automation id and name, trigger (schedule / event /
    manual / catch-up).
  - Timing: start, end, duration.
  - **Status:** `running` · `succeeded` · `failed` · `no_output` · `gated_out` (the
    watcher gate said ignore) · `skipped` · `missed` (the agent was off at the scheduled
    time) · `cancelled`.
  - What happened: error text, the gate's decision and reason, the session id (so the
    run's full transcript and tool steps can be opened), tool-step count, tokens and cost.
  - **Delivery result per channel** (Telegram ok, WhatsApp failed: 403, app inbox ok).
- **A recorder that cannot forget:** a context manager wraps each run, so a crash still
  leaves a finished `failed` row with the error.
- **Live events:** `automation_run` started and finished events on the event bus and
  `/ws`, so open screens update as runs happen.
- **Failure notices:** a failed run, or a run whose delivery failed, sends a notice to
  the app inbox and desktop. After N failures in a row, the automation pauses itself and
  says why.
- **Missed runs:** at startup, schedules that came due while the agent was off are
  recorded as `missed`, then caught up or skipped by a per-routine policy.
- **Surfaces:**
  - Every routine and watcher row shows last status, last run time, next run time and
    success rate.
  - A **History** drawer per automation lists its runs, with Open transcript and Retry.
  - A global **Activity** view shows all runs, filterable by kind and status.
  - Android gets the same screens.
  - An `automation_history` tool lets the agent answer "did my morning brief run today?".
- **Retention:** keep the last 200 runs per automation or 90 days, whichever is longer,
  then prune.
- E1's learning uses these records as its feedback signal, and the trust audit (A2)
  links to them.

### E1. Attention budget (utility-scored interruptions) `P0`
Every candidate nudge (watcher hit, routine result, commitment due, bill, leave-now)
gets a score:

```
score = urgency × relevance × confidence − interruption_cost(context)
```

- `interruption_cost` rises in meetings (calendar), while driving (activity recognition),
  at night, in DND/focus mode, or after recent dismissals.
- Each candidate gets one decision: **now** (push / overlay / voice), **batch** (next
  brief or digest), or **drop**.
- A **daily budget** (for example 6 pushes) is enforced. Over budget, the rest batch.
- **Learning:** acting on a nudge, dismissing it, or tapping "not useful" updates
  per-category weights (a simple bandit, deterministic and inspectable, in the
  `reflexes.py` style). No extra model calls.
- Visible surface: Settings → Proactivity shows the budget, the per-category weights,
  and a "why did I get this?" link on every nudge.

### E2. Proactive sources (all routed through E1)
Mail, calendar and chat (A4 connectors); phone notifications (T1+); commitments (D6);
bills and expenses (§5.1); travel; the situation timeline (D7); web watchers; Learning
Room nudges (`learning_nudge.py`, already built).

### E3. Proactive surfaces
- Lock-screen card or Live Update (Android).
- The overlay (B1/B3).
- Voice ("you should leave in 10 minutes"), only when earbuds or the car are connected.
- Telegram/WhatsApp (existing).
- The morning and evening brief (A6).

### E4. Draft first, act second
- A proactive action always arrives as a **ready draft** with one-tap approve, signed
  per D3 when risky.
- Standing rules (A2) can promote a category to `auto`, for example "auto-file receipts"
  or "auto-decline meeting conflicts on Fridays".

---

## 8. Phased roadmap (proposed phase numbers continue `PROGRESS.md`)

| Phase | Theme | Contents | Why this order |
|---|---|---|---|
| **15** | Turn quality (fix first) | §1b: Agent mode knows Setup mode, sub-agents finish, follow-up turns reuse what was read, honest token/cost ledger incl. sub-agents, correct TTFT | Bugs in today's product; they waste money and trust before any new feature ships |
| **16** | Automation run history | E0: run records, recorder, live events, failure notices, missed runs, History and Activity views, Android, `automation_history` tool | Small, fixes a trust gap the owner hit, and E1 + A2 build on it |
| **17** | Trust foundation | A2 Action Gate (rules, quote check, taint, hard blocks), A1 Sealed Vault + Secure Fill, D10 canaries, audit "why" UI | Everything after this (payments, Hands, proactive actions) depends on it |
| **18** | Connector Hub | A4 OAuth broker + MCP OAuth, `Connector` interface, Google official MCP/CLI path with `gws` as fallback, Microsoft 365, multi-account (A3), plugin bundles, the Setup agent on the hub, any OAuth service on request (custom connectors) | `gws` risk and the 2027-02-01 Google deadline |
| **19** | Presence | B3 desktop overlay (Alt+Space) + context chips, B1 Android assistant role + overlay + Assist context, QS tile and widgets | Biggest visible jump; mostly UI on existing APIs |
| **20** | Proactive engine | E1 attention budget, A6 brief + Tasks inbox + follow-ups, D6 commitments, E3 surfaces, E4 draft-first | Turns connectors into value |
| **21** | Android hands | T1 platform APIs, T1+ notification replies, `play`/`full` flavors, T3 Hands mode, D5 recorded skills, §5.1 daily jobs | Needs the gate (17) and the overlay (19) |
| **22** | Voice | B2 wake word (Android + desktop), A7 realtime voice, Indic voice (D9) | Builds on the overlay and the proactive surfaces |
| **23** | Money and proof | D3 biometric signatures, D2 capability tokens, A9 payment intents + guarded card checkout with the sealed OTP reader, spending caps, D8 undo | Highest risk; needs 17 + 18 + 21 |
| **24** | Frontier | D1 Shadow Display, D4 device mesh routing, D7 situation timeline, A5 cloud browser takeover, A8 agent mailbox, B4 desktop control, ONDC, DigiLocker | Research-grade; ship behind a lab flag |

Each phase follows the existing rules: offline/mocked tests, a visible UI surface, Windows
first-class, and `PROGRESS.md` updated in the same change.

---

## 9. Owner decisions (decided 2026-12-13)

1. **Two Android builds: yes.** `play` (T0–T2) and `full` (T0–T4, with Hands mode and
   Shizuku), from one codebase.
2. **Google OAuth: a verified Namma OAuth client.** The owner publishes the consent screen
   from a new Google account. Non-restricted scopes are submitted first, then Gmail's
   restricted scopes, which need the yearly security assessment. Self-hosted VPS installs
   sign in through a redirect relay page or from the paired desktop or phone.
   Bring-your-own client ID stays as the fallback.
3. **On-device helpers: allowed when narrow and single-purpose** (wake word, OTP
   extraction, PII redaction, classification, deterministic parsers). They never plan,
   choose tools or write replies, so the brain stays cloud-only. No general on-device
   LLM for now. Chosen because it unblocks voice (B2), the sealed OTP reader (A9) and the
   situation timeline (D7) with the smallest change to the invariant.
4. **Aggregators: optional add-ons.** Core connectors stay in the app. Composio,
   Pipedream or Nango are extra connector groups the user chooses to set up with their
   own account.
5. **Payments: intents by default; guarded card checkout where needed** (see A9). The user
   pays in their own UPI or payment app. Card checkout, Nod-style, is allowed only with
   every safeguard in A9.
6. **Stay bring-your-own-key and self-hosted.** No hosted plan. The cloud browser (A5) runs
   on the user's own VPS.

---

## 10. How we'll know it worked

- **Proactivity:** at least 40% of pushed nudges are acted on; mute and uninstall rate
  after 30 days; pushes per day stay within the budget.
- **Trust:** zero unsafe actions on an internal prompt-injection suite (build one modeled
  on Nod's published 240-decision and 216-attack tests); 100% of side effects carry a
  gate record.
- **Presence:** median time from invocation to first token under 1.5 s on the overlay;
  wake-word false accepts under 1 per 10 hours.
- **Android:** number of daily jobs (§5.1) completed end-to-end without the user opening
  the target app.

---

## Sources

- Nod: [github.com/n8n-io/nod](https://github.com/n8n-io/nod) ·
  [nod-guide](https://github.com/theNetworkChuck/nod-guide) ·
  [MindStudio review](https://www.mindstudio.ai/blog/n8n-nod-personal-agent-review) ·
  [amjid.au](https://amjid.au/insights/n8n-nod/)
- Hermes Agent: [hermesagent.com](https://hermes-agent.nousresearch.com/) ·
  [desktop](https://hermes-agent.nousresearch.com/desktop)
- Meta Muse: [Meta newsroom](https://about.fb.com/news/2026/09/introducing-muse-personal-ai-agent/) ·
  [TechCrunch](https://techcrunch.com/2026/09/08/meta-debuts-its-muse-ai-agent-will-consumers-trust-it/) ·
  [Wikipedia](https://en.wikipedia.org/wiki/Muse_(AI_agent))
- OpenAI dots: [TechCrunch](https://techcrunch.com/2026/09/29/openai-launches-dots-its-bubbly-agentic-avatar/) ·
  [Fortune](https://fortune.com/2026/09/29/openai-takes-on-metas-muse-with-new-dot-agents-and-unveils-a-potential-google-workspace-competitor/)
- Claude Duet: [support article](https://support.claude.com/en/articles/17631495-get-started-with-claude-duet) ·
  [Flavio Copes](https://flaviocopes.com/claude-duet/) ·
  [DataCamp](https://www.datacamp.com/blog/claude-duet) ·
  [The Decoder](https://the-decoder.com/anthropic-officially-launches-claude-duet-in-more-than-150-countries-without-a-waitlist/)
- Google Workspace CLI and agent policy: [googleworkspace/cli](https://github.com/googleworkspace/cli) ·
  [Workspace blog: AI agent protections](https://workspace.google.com/blog/product-announcements/built-for-trust-and-control-new-ai-agent-protections-and-developer-tools-in-google-workspace) ·
  [InfoQ](https://www.infoq.com/news/2026/06/google-workspace-cli/)
- Gemini on Windows: [Google blog](https://blog.google/innovation-and-ai/products/gemini-app/the-gemini-app-is-now-available-for-windows/) ·
  [9to5Google](https://9to5google.com/2026/09/10/gemini-windows-app)
- Android assistant APIs: [Assist API guide](https://developer.android.com/training/articles/assistant) ·
  [VoiceInteractionService](https://developer.android.com/reference/android/service/voice/VoiceInteractionService) ·
  [AppFunctions](https://developer.android.com/ai/appfunctions) ·
  [InfoQ on AppFunctions](https://www.infoq.com/articles/android-appfunctions-agent-interface/)
- Gemini screen automation: [Google blog](https://blog.google/innovation-and-ai/products/gemini-app/android-multi-step-tasks/) ·
  [support page](https://support.google.com/gemini/answer/16940971)
- Play accessibility policy: [Play Console help](https://support.google.com/googleplay/android-developer/answer/10964491)
- Copilot wake word: [Microsoft support](https://support.microsoft.com/en-us/microsoft-copilot/copilot-wake-word-hey-copilot)
- Siri / iOS 27: [9to5Mac](https://9to5mac.com/2026/06/08/new-siri-whats-new/) ·
  [MacStories](https://www.macstories.net/news/siri-ai-and-the-latest-in-apple-intelligence-the-macstories-overview/)
- Wake word engines: [Home Assistant on wake words](https://www.home-assistant.io/voice_control/about_wake_word) ·
  [livekit-wakeword](https://github.com/livekit/livekit-wakeword)
- Integration platforms: [Nango comparison](https://nango.dev/blog/best-open-source-api-integration-platforms-for-ai-agents) ·
  [OpenConnector](https://github.com/oomol-lab/open-connector)
- India phone usage: [Business Standard / Sensor Tower](https://www.business-standard.com/technology/tech-news/india-s-app-downloads-2025-genai-microdrama-sensor-tower-state-of-mobile-2026-126012200623_1.html) ·
  [YourStory / VTION-IAMAI](https://yourstory.com/herstory/2026/05/urban-women-spend-more-time-online-than-men-entertainment-ecommerce-report)
