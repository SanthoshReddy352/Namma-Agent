"""Reflexes — the deterministic decision layer around the model.

Game NPCs feel smart because most of their behaviour isn't "thought": cheap,
deterministic rules (behaviour trees, utility scores, state machines) fire on
clear signals in microseconds and only the open-ended part is left to a
planner. This module is that layer for the agent loop (see
docs/DECISION_LAYER.md for the research and the roadmap).

A reflex is a small, pure decision with three properties:

1. **Clear trigger** — it fires on an unambiguous signal in the turn's state
   (the user named a service whose token isn't stored; the plan's last step is
   still marked running when the turn ends), never on a guess about intent.
2. **Cheap** — no model call, no I/O beyond what the decision needs; it adds
   nothing measurable to a turn.
3. **Safe to be wrong in one direction only** — when it misfires the cost is
   a secure field the user ignores or a checkbox ticked, never a destructive
   action or a leaked secret.

Each reflex returns a decision; the agent loop applies it and records it as a
``reflex`` step in the activity timeline, so the user can see when the layer,
not the model, made the call.
"""
from __future__ import annotations

import re
from typing import Callable, Iterable, Optional

# "I want to set up / connect / configure X" — or the user is talking about
# the credential itself. Without one of these words a mention of a service
# ("what is the GitHub MCP?") never opens a secure field.
_SETUP_INTENT = re.compile(
    r"\b(configur\w*|config|set\s*up|setup|connect\w*|add|install\w*|enabl\w*|integrat\w*|"
    r"regist\w*|link|hook\s*up|use|token|api[\s_-]*key|key|credential\w*|secret|pat|password)\b",
    re.IGNORECASE)
# Words that mean "the credential" — they let a follow-up turn ("I can give
# you the token") inherit the service named a few turns earlier.
_SECRET_WORDS = re.compile(
    r"\b(token|api[\s_-]*key|key|credential\w*|secret|pat|password|access\s+code)\b", re.IGNORECASE)

# How many earlier user turns a credential follow-up may look back through.
_LOOKBACK = 4


def secure_field_card(user_input: str,
                      finder: Optional[Callable[[str], Optional[dict]]],
                      earlier_user_turns: Iterable[str] = ()) -> Optional[dict]:
    """The secure-field reflex.

    Fires when the user is setting up a known service (an MCP preset) whose
    required secret isn't stored, and returns the ``request_secret`` arguments
    for it. Two triggers:

    - this message names the service with setup intent ("configure the GitHub
      MCP server");
    - this message talks about the credential ("I can give you the token") and
      one of the last few user turns named the service.

    ``finder(text)`` maps text to the first missing secret of the preset it
    names (``setup_tools.missing_secret_for``). Returns None when nothing fires.
    """
    if not callable(finder):
        return None
    text = (user_input or "").strip()
    if not text or not _SETUP_INTENT.search(text):
        return None
    try:
        card = finder(text)
        if card:
            return card
        if _SECRET_WORDS.search(text):
            for earlier in list(earlier_user_turns)[-_LOOKBACK:][::-1]:
                card = finder(f"{earlier}\n{text}")
                if card:
                    return card
    except Exception:  # noqa: BLE001 — a reflex never breaks a turn
        return None
    return None


def secure_field_applies(*, mode: str, trust: str, remote_channel: bool,
                         tools_used: Iterable[str]) -> bool:
    """Where the secure-field reflex may run: an owner's turn in the app (the
    card only renders in the web/desktop UI, never on Telegram & co.), in Agent
    or Setup mode, when the model didn't already open a field itself."""
    return ((mode or "agent").lower() in ("agent", "setup")
            and trust == "owner"
            and not remote_channel
            and "request_secret" not in set(tools_used or ()))


def finish_plan(todos: list, exit_reason: str) -> Optional[list]:
    """The plan-closing reflex.

    The todo tool tells the model not to spend a round trip ticking the last
    step ("your final answer shows it's finished"), so a finished turn often
    leaves that step marked in progress and the panel spinning forever (owner
    report, 2026-11-27). When a turn ends normally and the step still running
    is the ONLY unfinished one, the plan is done: tick it (and its subtasks).

    Anything else is left alone — pending steps the model never reached stay
    pending, and a stopped or cut-off turn keeps its marker (the UI shows it as
    paused once no turn is running). Returns the new list, or None when nothing
    changes.
    """
    if exit_reason != "completed" or not todos:
        return None
    unfinished = [t for t in todos if t.get("status") != "done"]
    if len(unfinished) != 1 or unfinished[0].get("status") != "in_progress":
        return None
    out = []
    for t in todos:
        if t is unfinished[0]:
            t = {**t, "status": "done"}
            if t.get("subtasks"):
                t["subtasks"] = [{**s, "status": "done"} for s in t["subtasks"]]
        out.append(t)
    return out


# ── Phase 15.1: Agent mode knows about Setup mode ────────────────────────────

# A clear setup verb. Narrower than _SETUP_INTENT: "use" or "key" alone is not
# a request to set something up.
_SWITCH_VERB = re.compile(
    r"\b(set\s*up|setup|connect|configure|add|install|integrate|link|hook\s*up|enable)\b",
    re.IGNORECASE)

#: Tools that really change setup. A claim of a configuration change needs one of
#: them to have run this turn.
SETUP_WRITE_TOOLS = frozenset({
    "save_provider", "save_model", "verify_provider", "mcp_add_server",
    "mcp_remove_server", "mail_add_account", "gws_auth_login", "request_secret",
    "connector_connect", "connector_disconnect", "set_config", "update_config",
    "telegram_setup", "channel_setup",
})

# "I've added / configured / connected …" — a first-person claim of a change.
_CHANGE = r"(added|configured|connected|set\s+up|saved|installed|enabled|linked|registered|stored)"
_CLAIM = re.compile(
    r"\bI(?:'ve|’ve|\s+have)?\s+(?:now\s+|already\s+|just\s+|successfully\s+){0,2}" + _CHANGE + r"\b"
    r"|\b(?:is|are|has\s+been|have\s+been)\s+(?:now|successfully)\s+" + _CHANGE + r"\b",
    re.IGNORECASE)
_CONFIG_WORD = re.compile(
    r"\b(api[\s_-]*keys?|keys?|tokens?|providers?|models?|mcp|servers?|integrations?|"
    r"connectors?|telegram|discord|whatsapp|slack|gmail|e-?mail|accounts?|webhooks?|"
    r"config\w*|settings?|credentials?|secrets?|channels?)\b", re.IGNORECASE)


def setup_switch_card(user_input: str, *, mode: str, remote_channel: bool,
                      finder: Optional[Callable[[str], Optional[str]]],
                      tools_used: Iterable[str] = ()) -> Optional[dict]:
    """The setup-intent reflex: in Agent mode, a setup verb plus a service {name}
    knows how to set up ("set up Telegram", "connect the GitHub MCP") offers a
    one-tap switch to Setup mode, which has the live setup state, the setup tools
    and secure fields. ``finder(text)`` returns the service's label or None.
    Not for remote channels (no card there) or when setup already ran."""
    if mode != "agent" or remote_channel or finder is None:
        return None
    if SETUP_WRITE_TOOLS.intersection(tools_used):
        return None
    if not _SWITCH_VERB.search(user_input or ""):
        return None
    try:
        service = finder(user_input)
    except Exception:  # noqa: BLE001 — a reflex never breaks a turn
        return None
    if not service:
        return None
    return {"service": service, "text": user_input.strip()[:2000]}


def false_setup_claim(answer: str, tools_used: Iterable[str]) -> Optional[str]:
    """The sentence of ``answer`` that claims a configuration change ("I've
    configured the Telegram bot") when no setup tool ran this turn, else None."""
    if SETUP_WRITE_TOOLS.intersection(tools_used):
        return None
    for sentence in re.split(r"(?<=[.!?\n])\s+", answer or ""):
        if _CLAIM.search(sentence) and _CONFIG_WORD.search(sentence):
            return sentence.strip()[:300]
    return None


FALSE_CLAIM_NUDGE = (
    "[Check before you answer: your reply says a setup change was made "
    "(\"{claim}\"), but no setup tool ran in this turn, so nothing was changed. "
    "Rewrite the answer without claiming it. Either do it with the setup tools, or "
    "tell the user how to do it — Setup mode (the mode switch next to the message "
    "box) has the live setup state, the setup tools and secure key fields.]")


# A reply that asks the user to put a credential in the chat ("share that token
# with me") instead of opening a secure field: live gpt-4.1-mini did this for
# Telegram in Agent mode (2026-12-13). Chat text is stored and sent to the model;
# a secure field writes straight to the vault.
_ASK_VERB = re.compile(r"\b(share|send|paste|give|provide|type|enter|tell|post|reply\s+with)\b",
                       re.I)
_SECRET_NOUN = re.compile(r"\b(token|api[\s-]?key|key|password|passcode|secret|credential)s?\b",
                          re.I)
_TO_CHAT = re.compile(r"\b(with\s+me|to\s+me|me\s+the|here|in\s+(?:the|this)\s+chat|"
                      r"in\s+your\s+(?:next\s+)?(?:reply|message)|below)\b", re.I)
_SAFE_PLACE = re.compile(r"secure\s+(?:field|input|box)|setup\s+mode|settings|\bvault\b|"
                         r"\b(?:don'?t|do\s+not|never)\b", re.I)


def secret_ask_in_chat(answer: str, tools_used: Iterable[str]) -> Optional[str]:
    """The sentence of ``answer`` that asks for a credential in the chat, when no
    secure field was opened this turn; else None."""
    if "request_secret" in set(tools_used or ()):
        return None
    for sentence in re.split(r"(?<=[.!?\n])\s+", answer or ""):
        if (_ASK_VERB.search(sentence) and _SECRET_NOUN.search(sentence)
                and _TO_CHAT.search(sentence) and not _SAFE_PLACE.search(sentence)):
            return sentence.strip()[:300]
    return None


SECRET_ASK_NUDGE = (
    "[Check before you answer: your reply asks the user to give a credential in the "
    "chat (\"{ask}\"). Never do that: chat text is stored and sent to the model. "
    "Call request_secret to show a secure field (the value goes straight to the "
    "vault and you never see it), or tell them to switch to Setup mode. Rewrite the "
    "answer.]")
