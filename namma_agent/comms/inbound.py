"""Platform-agnostic inbound chat bridge.

:class:`InboundBridge` owns everything that is the *same* no matter which
messenger a message arrived on: per-chat session id, agent/chat mode, the model
picker, the ``/command`` set, ``!shell`` passthrough, the in-chat sudo askpass,
and running one turn through the agent. Subclasses implement only *transport* —
how messages are received and how a reply is sent back.

Phase 8 made messengers full clients of the agent, not just a chat box:

* **Rooms.** ``/projects`` and ``/learn`` move the conversation into a project
  chat or a Learning Room lesson — the same locked room agents (Faber, Magister…)
  answer, with the same memory, documents and grading as the app.
* **Question cards** in replies are shown as numbered questions; a plain reply
  ("B", "A, C", a number, a sentence) is graded like a card answer.
* **Pickers** for chats, projects, topics, modules, personas, models, routines.
* **Memory, automations, status, device pairing and chat export** commands.

Transports can upgrade the presentation through hooks — ``_say_menu`` (tap
buttons), ``_send_question``, ``_send_replies``, ``_send_pairing``,
``_send_file`` — and can stream tool activity (``_activity``) or ask for
approvals in-chat (``_approve``). The defaults are plain text, so every channel
gets every feature.

Concrete bridges:
  * :class:`~namma_agent.comms.telegram.TelegramInbound` — long-poll getUpdates
  * :class:`~namma_agent.comms.signal.SignalInbound`     — poll signal-cli REST
  * :class:`~namma_agent.comms.console.ConsoleInbound`    — local CLI REPL
  * Slack / WhatsApp are webhook-driven: the server calls :meth:`handle_text`.
"""
from __future__ import annotations

import threading
from typing import Callable, Optional

from namma_agent.comms.rich import (
    LETTERS,
    answer_message,
    letters_to_response,
    question_text,
    split_rich,
)
from namma_agent.core.logger import logger

# on_message(text, session_id, mode, askpass, model) -> (reply, session_id)
OnMessage = Callable[..., tuple]


class InboundBridge:
    def __init__(self, on_message: OnMessage,
                 get_models: Optional[Callable[[], list]] = None):
        self._on_message = on_message
        # Returns the configured model profiles (for the /model picker). Optional so
        # callers/tests that don't switch models still work.
        self._get_models = get_models or (lambda: [])
        # Trust level of this channel's sender (core.trust): owner | trusted |
        # untrusted. Assigned by CommsManager.start_inbound from config; the
        # bridge sets it as the turn-local level around every turn it runs.
        self.trust = "owner"
        # Phase 8: the feature facade (comms.actions.ChannelActions). Assigned by
        # CommsManager.start_inbound; None keeps the bridge chat-only.
        self.actions = None
        self._session_id: Optional[str] = None
        self._mode = "agent"
        self._model_id: Optional[str] = None        # chosen brain (None = default)
        self._pending_models: Optional[list] = None  # set while awaiting a number
        # Where the conversation lives: a plain chat, a project or a lesson.
        self._context: dict = {"kind": "chat", "label": "", "id": "", "topic_id": ""}
        # A generic numbered picker: [(label, callback)] while awaiting a number.
        self._picker: Optional[list] = None
        # The last question card shown (its plain reply is its answer).
        self._open_question: Optional[dict] = None
        self._quick_replies: list[str] = []
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        # Pending sudo-password request (set while a turn waits for a reply).
        self._pw_lock = threading.Lock()
        self._pw_event: Optional[threading.Event] = None
        self._pw_value: Optional[str] = None

    # -- transport hooks (subclasses override) -----------------------------

    @property
    def available(self) -> bool:
        return True

    @property
    def channel_name(self) -> str:
        return "inbound"

    def _say(self, text: str) -> None:
        """Send a plain message back to the user."""
        raise NotImplementedError

    def _reply(self, text: str, ref=None) -> None:
        """Send an answer, optionally referencing the user's message. Default: plain."""
        self._say(text)

    def _say_menu(self, text: str, buttons: list[tuple[str, str]]) -> None:
        """A message with choices. ``buttons`` are (label, callback-data) pairs;
        text channels just show the numbered text."""
        self._say(text)

    def _send_question(self, q: dict) -> None:
        self._say(question_text(q))

    def _send_replies(self, options: list[str]) -> None:
        self._say("Reply with: " + " · ".join(f"“{o}”" for o in options))

    def _send_pairing(self, p: dict) -> None:
        self._say(self._pairing_text(p))

    def _send_file(self, name: str, data: bytes, caption: str = "") -> bool:
        """Send a file. Returns False when the channel can't."""
        return False

    # Optional per-turn hooks. None = not supported by this transport.
    _activity: Optional[Callable[[str, dict], None]] = None
    _approve: Optional[Callable[[str, dict], bool]] = None

    def _turn_finished(self) -> None:
        """Called after every turn (e.g. to clear a live status line)."""

    def _run_loop(self) -> None:
        """The receive loop (runs on the bridge's daemon thread). Webhook-driven
        bridges leave this as a no-op and are fed via :meth:`handle_text`."""
        self._stop.wait()

    def _scrub(self, ref) -> None:
        """Delete a message (used to remove a typed password). No-op if unsupported."""

    def _help_text(self) -> str:
        from namma_agent.config import assistant_name
        name = assistant_name()
        lines = [f"{name} commands:",
                 "• plain text — I handle it (agent mode by default)",
                 "• !<cmd> — run a shell command, e.g. !df -h",
                 "• /new — start a fresh conversation · /chats — resume one",
                 "• /mode chat|agent — switch mode",
                 "• /model — switch the AI model (pick by number)"]
        if self.actions is not None:
            lines += ["• /projects — work inside a project · /project new <name>",
                      "• /learn — Learning Room topics · /learn <topic> — start one",
                      "• /modules · /continue — lessons of the current topic",
                      "• /persona — change my personality",
                      "• /memory <query> · /remember <fact>",
                      "• /routines · /status · /where",
                      "• /pair — link the phone app or another computer",
                      "• /export — this chat as a file · /home — leave a project/lesson"]
        lines += ["• /clear — wipe my memory", "• /help — this message"]
        return "\n".join(lines)

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        if not self.available or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run_loop,
                                        name=f"{type(self).__name__}", daemon=True)
        self._thread.start()
        logger.info("[%s] inbound started", self.channel_name)

    def stop(self) -> None:
        self._stop.set()

    # -- inbound entry -----------------------------------------------------

    def handle_text(self, text: str, ref=None) -> None:
        """Route one inbound text message: password capture → model picker →
        picker → /command → otherwise run it as a turn."""
        text = (text or "").strip()
        if not text:
            return
        if self._pw_event is not None:
            self._capture_password(text, ref)
            return
        if self._pending_models is not None and not text.startswith("/"):
            self._handle_model_selection(text)
            return
        if self._picker is not None and not text.startswith("/") and self._handle_pick(text):
            return
        if self._handle_command(text):
            return
        self._process(text, ref)

    # -- commands ----------------------------------------------------------

    def _handle_command(self, text: str) -> bool:
        """Handle /commands locally. Returns True if consumed."""
        low = text.lower()
        cmd, _, arg = text.partition(" ")
        cmd = cmd.lower().split("@", 1)[0]       # Telegram: /help@MyBot
        arg = arg.strip()
        if cmd in ("/start", "/help"):
            self._say(self._help_text())
            return True
        if cmd == "/new":
            if self._context["kind"] == "project" and self.actions is not None:
                sid = self.actions.project_session(self._context["id"], fresh=True)
                self._session_id = sid
                self._say(f"Started a fresh chat in project “{self._context['label']}”.")
            else:
                self._leave_room()
                self._say("Started a fresh conversation.")
            return True
        if low == "/mode" or low.startswith("/mode "):
            arg = text[5:].strip().lower()
            if arg in ("chat", "agent"):
                self._mode = arg
                self._say(f"Mode set to {arg}.")
            else:
                self._say(f"Current mode: {self._mode}. Use /mode chat or /mode agent.")
            return True
        if low == "/model":
            self._show_model_menu()
            return True
        if low == "/clear":
            self._run_turn("Clear all of my memory.")
            return True
        if self.actions is None:
            return False
        handler = {
            "/home": lambda: (self._leave_room(), self._say("Back to a plain chat.")),
            "/chats": self._cmd_chats,
            "/projects": lambda: self._cmd_project(""),
            "/project": lambda: self._cmd_project(arg),
            "/learn": lambda: self._cmd_learn(arg),
            "/modules": self._cmd_modules,
            "/continue": self._cmd_continue,
            "/persona": lambda: self._cmd_persona(arg),
            "/personas": lambda: self._cmd_persona(arg),
            "/memory": lambda: self._cmd_memory(arg),
            "/recall": lambda: self._cmd_memory(arg),
            "/remember": lambda: self._cmd_remember(arg),
            "/routines": self._cmd_routines,
            "/status": lambda: self._say(self._safe(self.actions.status_text, "Status is unavailable.")),
            "/where": self._cmd_where,
            "/pair": self._cmd_pair,
            "/devices": self._cmd_devices,
            "/export": self._cmd_export,
            "/note": lambda: self._cmd_note(arg),
        }.get(cmd)
        if handler is None:
            return False
        try:
            handler()
        except Exception as exc:  # noqa: BLE001 — a command never kills the bridge
            logger.warning("[%s] %s failed: %s", self.channel_name, cmd, exc)
            self._say(f"Sorry — {cmd} didn't work ({exc}).")
        return True

    @staticmethod
    def _safe(fn, fallback: str):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            logger.debug("channel action failed: %s", exc)
            return fallback

    # -- generic picker ------------------------------------------------------

    def _offer(self, title: str, items: list[tuple[str, Callable[[], None]]], footer: str = "") -> None:
        """Show a numbered choice; the next number (or button) runs its callback."""
        if not items:
            self._say(title)
            return
        self._picker = items
        lines = [title, ""] + [f"{i}. {label}" for i, (label, _) in enumerate(items, 1)]
        lines += ["", "0. Cancel"]
        if footer:
            lines += ["", footer]
        self._say_menu("\n".join(lines), [(label, f"pick:{i}") for i, (label, _) in enumerate(items, 1)])

    def _handle_pick(self, text: str) -> bool:
        items = self._picker or []
        choice = text.strip().rstrip(".")
        if choice.lower() in ("0", "cancel", "stop"):
            self._picker = None
            self._say("Okay.")
            return True
        if not choice.isdigit():
            self._picker = None      # they moved on — treat the text as a message
            return False
        n = int(choice)
        if not 1 <= n <= len(items):
            self._say(f"{n} isn't on the list. Reply with 1–{len(items)}, or 0 to cancel.")
            return True
        self._picker = None
        try:
            items[n - 1][1]()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[%s] picker action failed: %s", self.channel_name, exc)
            self._say(f"Sorry — that didn't work ({exc}).")
        return True

    # -- rooms ---------------------------------------------------------------

    def _leave_room(self) -> None:
        self._session_id = None
        self._context = {"kind": "chat", "label": "", "id": "", "topic_id": ""}
        self._open_question = None

    def _enter(self, kind: str, session_id: str, label: str, ident: str = "", topic_id: str = "",
               announce: str = "") -> None:
        self._session_id = session_id
        self._context = {"kind": kind, "label": label, "id": ident, "topic_id": topic_id}
        self._open_question = None
        if announce:
            self._say(announce)

    def _cmd_where(self) -> None:
        c = self._context
        if c["kind"] == "project":
            self._say(f"📁 In project “{c['label']}”. /new for a fresh project chat · /home to leave.")
        elif c["kind"] == "lesson":
            self._say(f"🎓 In lesson “{c['label']}”. /modules to switch · /home to leave.")
        elif c["kind"] == "path":
            self._say(f"🧭 Planning the path for “{c['label']}”. /modules to start a lesson.")
        else:
            title = self.actions.session_label(self._session_id) if self._session_id else "a new conversation"
            self._say(f"💬 Plain chat — {title}. Mode: {self._mode}.")

    def _cmd_chats(self) -> None:
        chats = self.actions.recent_chats()
        if not chats:
            self._say("No chats yet — just send a message to start one.")
            return

        def resume(c):
            return lambda: self._enter("chat", c["id"], c["title"], announce=f"💬 Resumed “{c['title']}”. Carry on.")
        self._offer("Your recent chats — pick one to continue:", [(c["title"][:48], resume(c)) for c in chats])

    def _cmd_project(self, arg: str) -> None:
        a = self.actions
        if arg.lower().startswith("new "):
            name = arg[4:].strip()
            if not name:
                self._say("Give the project a name: /project new <name>")
                return
            p = a.create_project(name)
            self._open_project(p["id"], p["name"], created=True)
            return
        projects = a.projects()
        if arg:
            match = next((p for p in projects if p["name"].lower() == arg.lower()), None) or \
                next((p for p in projects if arg.lower() in p["name"].lower()), None)
            if match:
                self._open_project(match["id"], match["name"])
                return
            self._say(f"No project matches “{arg}”. /project new {arg} creates it.")
            return
        if not projects:
            self._say("No projects yet. Create one with /project new <name>.")
            return

        def open_(p):
            return lambda: self._open_project(p["id"], p["name"])
        self._offer("Your projects — pick one to work in:",
                    [(f"{p['name'][:40]} ({p['chats']} chats)", open_(p)) for p in projects],
                    footer="New: /project new <name>")

    def _open_project(self, pid: str, name: str, created: bool = False) -> None:
        sid = self.actions.project_session(pid)
        verb = "Created and opened" if created else "Opened"
        self._enter("project", sid, name, ident=pid,
                    announce=(f"📁 {verb} project “{name}”. Messages now go to its chat — the project's notes "
                              f"and documents are in context. /note <fact> saves a project note · /new starts a fresh "
                              f"project chat · /home leaves."))

    def _cmd_note(self, text: str) -> None:
        if self._context["kind"] != "project":
            self._say("Open a project first (/projects), then /note <fact>.")
            return
        if not text:
            self._say("Usage: /note <something to always remember in this project>")
            return
        self.actions.add_project_note(self._context["id"], text)
        self._say("📌 Saved to the project's notes.")

    def _cmd_learn(self, arg: str) -> None:
        a = self.actions
        if arg:
            depth = "solid"
            words = arg.split()
            if words and words[-1].lower() in ("curious", "solid", "deep", "expert"):
                depth = words[-1].lower()
                arg = " ".join(words[:-1]) or arg
            t = a.create_topic(arg, depth)
            sid = a.path_session(t["id"])
            self._enter("path", sid, t["title"], ident=t["id"], topic_id=t["id"],
                        announce=f"🎓 New topic “{t['title']}” ({depth}). Building your learning path…")
            from namma_agent.comms.actions import BUILD_PATH_PROMPT
            self._reply_turn(BUILD_PATH_PROMPT)
            self._cmd_modules()
            return
        topics = a.topics()
        if not topics:
            self._say("Nothing in the Learning Room yet. Start with /learn <topic>, e.g. /learn how neural networks learn")
            return

        def open_(t):
            return lambda: self._show_modules(t["id"])
        self._offer("Learning Room — pick a topic:",
                    [(f"{t['title'][:40]} · {t['done']}/{t['total']}", open_(t)) for t in topics],
                    footer="New: /learn <topic> [curious|solid|deep|expert]")

    def _cmd_modules(self) -> None:
        tid = self._context.get("topic_id")
        if not tid:
            self._cmd_learn("")
            return
        self._show_modules(tid)

    def _show_modules(self, topic_id: str) -> None:
        topic = self.actions.topic(topic_id)
        if not topic:
            self._say("That topic is gone.")
            return
        plan = topic.get("plan") or []
        if not plan:
            sid = self.actions.path_session(topic_id)
            self._enter("path", sid, topic["title"], ident=topic_id, topic_id=topic_id,
                        announce=f"🧭 “{topic['title']}” has no path yet. Tell me what you want from it, or say “build the path”.")
            return
        cur = self.actions.current_module(topic) or {}
        mark = {"done": "✅", "in_progress": "▶️"}

        def lesson(m):
            return lambda: self._open_lesson(topic, m)
        items = [(f"{mark.get(m.get('status') or '', '▶️' if m.get('id') == cur.get('id') else '○')} {m['title'][:44]}", lesson(m))
                 for m in plan]
        prog = topic.get("progress") or {}
        self._offer(f"🎓 {topic['title']} — {prog.get('done', 0)}/{prog.get('total', len(plan))} done. Pick a module:", items,
                    footer="/continue opens the next one.")
        self._context["topic_id"] = topic_id

    def _open_lesson(self, topic: dict, module: dict) -> None:
        sid = self.actions.module_session(topic["id"], module["id"])
        if not sid:
            self._say("Couldn't open that module.")
            return
        self._enter("lesson", sid, f"{topic['title']} · {module['title']}", ident=module["id"], topic_id=topic["id"],
                    announce=(f"🎓 Lesson: {module['title']}. Your teacher takes it from here — answer questions by "
                              f"replying with the letter or your answer. /modules to switch · /home to leave."))
        self._reply_turn("Let's start the lesson.")

    def _cmd_continue(self) -> None:
        tid = self._context.get("topic_id")
        topics = self.actions.topics()
        if not tid and topics:
            tid = topics[0]["id"]
        topic = self.actions.topic(tid) if tid else None
        if not topic:
            self._say("No topic to continue. Start one with /learn <topic>.")
            return
        m = self.actions.current_module(topic)
        if not m:
            self._say(f"🎓 “{topic['title']}” is complete — or has no path yet. /modules to look.")
            return
        self._open_lesson(topic, m)

    # -- personas / memory / automations / devices ---------------------------

    def _cmd_persona(self, arg: str) -> None:
        personas, active = self.actions.personas()
        if arg:
            match = next((p for p in personas if arg.lower() in (p["id"].lower(), p["name"].lower())), None)
            if match:
                self._say(f"✅ Personality: {self.actions.set_persona(match['id'])}.")
            else:
                self._say(f"No persona called “{arg}”. /persona lists them.")
            return

        def pick(p):
            return lambda: self._say(f"✅ Personality: {self.actions.set_persona(p['id'])}.")
        self._offer("Pick my personality:",
                    [(f"{p['name']}{' ✓' if p['id'] == active else ''}{(' — ' + p['title']) if p.get('title') else ''}", pick(p))
                     for p in personas])

    def _cmd_memory(self, query: str) -> None:
        if not query:
            self._say("Usage: /memory <what to look up>, e.g. /memory my sister's birthday")
            return
        hits = self.actions.recall(query)
        if not hits:
            self._say("Nothing in memory about that yet.")
            return
        self._say("🧠 What I remember:\n" + "\n".join(f"• {h.get('text', '')[:220]}" for h in hits[:6]))

    def _cmd_remember(self, text: str) -> None:
        if not text:
            self._say("Usage: /remember <fact>, e.g. /remember I'm vegetarian")
            return
        res = self.actions.remember(text)
        self._say("🧠 Got it — I'll remember that." if res.get("ok", True) else f"Couldn't save that: {res.get('error')}")

    def _cmd_routines(self) -> None:
        routines = self.actions.routines()
        if not routines:
            self._say("No routines yet. Ask me: “every weekday at 8am send me a news brief”.")
            return

        def run(r):
            def go():
                self._say(f"⏳ Running “{r.get('name')}”…")
                out = self.actions.run_routine(int(r["id"]))
                self._reply(out or "Done.")
            return go
        self._offer("Your routines — pick one to run now:",
                    [(f"{'🟢' if r.get('enabled') else '⚪'} {str(r.get('name') or 'routine')[:40]}", run(r)) for r in routines])

    def _pairing_text(self, p: dict) -> str:
        lines = [f"🔗 Pairing code: **{p['display']}**", "",
                 "Open the Namma Agent app → Connect, then scan the QR or enter:"]
        if p.get("url"):
            lines.append(f"• Server: {p['url']}")
        else:
            lines.append("• Server: this machine's address (set server.public_url so devices can find it)")
        lines.append(f"• Code: {p['display']}")
        lines += ["", "Works once, expires in 10 minutes."]
        return "\n".join(lines)

    def _cmd_pair(self) -> None:
        if self.trust != "owner":
            self._say("Only the owner can link new devices.")
            return
        self._send_pairing(self.actions.pairing())

    def _cmd_devices(self) -> None:
        devs = self.actions.devices()
        if not devs:
            self._say("No linked devices yet. /pair links the phone app.")
            return
        self._say("📱 Linked devices:\n" + "\n".join(f"• {d['name']} ({d['platform']})" for d in devs)
                  + "\n\nRevoke them in the app or Settings → Devices.")

    def _cmd_export(self) -> None:
        if not self._session_id:
            self._say("Nothing to export yet — this conversation is empty.")
            return
        out = self.actions.export_chat(self._session_id)
        if not out:
            self._say("Couldn't export this chat.")
            return
        name, data = out
        if not self._send_file(name, data, "This chat, with its images"):
            self._say("This channel can't send files. Export the chat from the app instead.")

    # -- model switching (numbered picker) ---------------------------------

    def _show_model_menu(self) -> None:
        models = list(self._get_models() or [])
        if not models:
            self._say("No models are configured yet. Add some in Settings → Models, "
                      "then use /model to switch.")
            return
        lines = ["Pick a model — reply with its number:", ""]
        buttons = []
        for i, m in enumerate(models, start=1):
            current = " ✅ (current)" if m.get("id") == self._model_id else ""
            label = m.get("label") or m.get("model") or m.get("id")
            lines.append(f"{i}. {label}{current}")
            buttons.append((f"{label}{' ✓' if current else ''}", f"pick:{i}"))
        default_mark = " ✅ (current)" if self._model_id is None else ""
        lines.append(f"\n0. Cancel{default_mark}")
        self._pending_models = models
        self._say_menu("\n".join(lines), buttons)

    def _handle_model_selection(self, text: str) -> None:
        models = self._pending_models or []
        choice = text.strip()
        if choice.lower() in ("cancel", "stop", "abort"):
            choice = "0"
        if not choice.lstrip("-").isdigit():
            self._say(f"That isn't a number. Reply with 1–{len(models)} to choose, or 0 to cancel.")
            return
        n = int(choice)
        if n == 0:
            self._pending_models = None
            self._say("Okay — keeping the current model.")
            return
        if not 1 <= n <= len(models):
            self._say(f"{n} isn't on the list. Reply with a number from 1 to {len(models)}, or 0 to cancel.")
            return
        chosen = models[n - 1]
        self._pending_models = None
        self._model_id = chosen.get("id")
        label = chosen.get("label") or chosen.get("model") or chosen.get("id")
        if self._context["kind"] in ("project", "lesson", "path"):
            # Rooms keep their thread: the new brain continues the same chat.
            self._say(f"✅ Switched to {label} for this {self._context['kind']}.")
        else:
            self._session_id = None  # switching the brain starts a fresh conversation
            self._say(f"✅ Switched to {label}. Started a fresh conversation.")

    # -- sudo askpass (in-chat) --------------------------------------------

    def askpass(self, prompt: str) -> Optional[str]:
        """Ask for the sudo password in chat and wait for the reply (one at a time).
        The reply is captured, scrubbed where supported, and returned — never logged."""
        ev = threading.Event()
        with self._pw_lock:
            if self._pw_event is not None:
                return None
            self._pw_event, self._pw_value = ev, None
        self._say(f"🔒 {prompt}\nReply with your sudo password — I'll delete it right after.")
        got = ev.wait(timeout=120)
        with self._pw_lock:
            value, self._pw_event, self._pw_value = self._pw_value, None, None
        return value if got else None

    def _capture_password(self, text: str, ref=None) -> None:
        with self._pw_lock:
            self._pw_value = text
            ev = self._pw_event
        self._scrub(ref)
        if ev:
            ev.set()

    # -- turns -------------------------------------------------------------

    def _progress_send(self, text: str) -> None:
        """Deliver one intermediate progress line (the agent's per-tool-round
        explanation) as its own message. Default routes through ``_say``; a
        transport overrides it to send synchronously/in-order if needed."""
        if (text or "").strip():
            self._say(text)

    def _execute(self, text: str) -> str:
        """Run one turn through the agent, persisting the session. Returns the reply.

        Exposes a per-turn *progress sink* (via the interactive contextvar) so the
        agent's intermediate 'preamble' lines are delivered live, as their own
        messages, rather than bundled into the final reply (see service._channel_turn)."""
        from namma_agent.core.interactive import (
            reset_activity_sink,
            reset_channel_approver,
            reset_progress_sink,
            set_activity_sink,
            set_channel_approver,
            set_progress_sink,
        )
        from namma_agent.core.trust import reset_message_trust, set_message_trust

        token = set_progress_sink(self._progress_send)
        act_token = set_activity_sink(self._activity)
        appr_token = set_channel_approver(self._approve)
        # The channel's trust level rides the turn as a contextvar (same thread),
        # so the agent loop + memory pipeline see it without a signature change.
        trust_token = set_message_trust(self.trust)
        try:
            reply, self._session_id = self._on_message(
                text, self._session_id, self._mode, self.askpass, self._model_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[%s] turn failed: %s", self.channel_name, exc)
            reply = "Sorry — something went wrong handling that."
        finally:
            reset_message_trust(trust_token)
            reset_channel_approver(appr_token)
            reset_activity_sink(act_token)
            reset_progress_sink(token)
            try:
                self._turn_finished()
            except Exception:  # noqa: BLE001
                pass
        return reply or "(no response)"

    def _deliver(self, reply: str, ref=None) -> None:
        """Send a reply, presenting question cards / quick replies natively."""
        rich = split_rich(reply)
        if not rich.questions and not rich.replies:
            # A sign-in card becomes its link/code text (split_rich); else send as is.
            self._reply(rich.text if "```signin" in (reply or "") else reply, ref)
            return
        if rich.text:
            self._reply(rich.text, ref)
        for q in rich.questions:
            self._open_question = q
            self._send_question(q)
        self._quick_replies = rich.replies
        if rich.replies:
            self._send_replies(rich.replies)

    def _run_turn(self, text: str) -> None:
        """Plain turn → plain reply (used by /commands)."""
        self._deliver(self._execute(text))

    def _reply_turn(self, text: str, ref=None) -> None:
        """Run a turn and deliver the answer as a reply to the user's message."""
        self._deliver(self._execute(text), ref)

    def _answer_text(self, text: str) -> str:
        """A typed "B" / "A, C" to the open choice question becomes its card
        answer; anything else goes through unchanged (the tutor grades plain
        replies itself)."""
        q = self._open_question
        if not q:
            return text
        resp = letters_to_response(q, text)
        if resp is None:
            return text
        self._open_question = None
        return answer_message(q, resp)

    def answer_option(self, index: int) -> None:
        """A tapped option on the open question card."""
        q = self._open_question
        if not q:
            self._say("That question has already been answered.")
            return
        self._open_question = None
        label = LETTERS[index] if index < len(LETTERS) else str(index + 1)
        logger.debug("[%s] answered %s with %s", self.channel_name, q.get("id"), label)
        self._reply_turn(answer_message(q, index))

    def _process(self, text: str, ref=None) -> None:
        # `!cmd` → run a shell command via the agent's run_shell tool.
        if text.startswith("!"):
            cmd = text[1:].strip()
            self._reply_turn(
                f"Run this shell command with run_shell and show me the output:\n{cmd}", ref)
            return
        self._reply_turn(self._answer_text(text), ref)
