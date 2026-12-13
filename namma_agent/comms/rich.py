"""Rich reply parts for chat channels (Phase 8 Telegram revamp).

The web app renders some fenced blocks as UI: a ```question card (Learning
Room / Projects), ```replies quick-reply chips. Messengers can't render those,
so the reply is split here into plain text plus structured parts each bridge
presents its own way — numbered text everywhere, tap buttons on Telegram.

Answers need no special syntax on text channels: the learning behaviour tree
grades a short plain reply to the open question exactly like a card answer.
Buttons send the canonical ``[answer q=ID] {json}`` form.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

_FENCE_RE = re.compile(r"```(question|replies|signin)[ \t]*\n([\s\S]*?)```", re.I)
LETTERS = "ABCDEFGHIJ"
_TYPE_HINT = {
    "single": "Reply with the letter of your answer.",
    "true_false": "Reply True or False.",
    "multi": "Reply with every letter that applies, e.g. A, C.",
    "ordering": "Reply with the letters in the right order, e.g. C, A, B.",
    "numeric": "Reply with a number.",
    "fill_blank": "Reply with the missing word(s).",
    "short": "Reply in a sentence or two.",
    "descriptive": "Explain in your own words.",
    "code": "Reply with your code.",
}


@dataclass
class RichReply:
    text: str
    questions: list[dict] = field(default_factory=list)
    replies: list[str] = field(default_factory=list)


def split_rich(reply: str) -> RichReply:
    """Pull ```question / ```replies fences out of a reply."""
    questions: list[dict] = []
    replies: list[str] = []

    def take(m: "re.Match") -> str:
        kind, body = m.group(1).lower(), m.group(2).strip()
        try:
            data = json.loads(body)
        except ValueError:
            return m.group(0)          # not ours — leave the code block alone
        if kind == "question" and isinstance(data, dict) and data.get("qtype"):
            questions.append(data)
            return ""
        if kind == "signin" and isinstance(data, dict) and data.get("connector"):
            return signin_text(data)
        if kind == "replies" and isinstance(data, list):
            replies.extend(str(x) for x in data if str(x).strip())
            return ""
        return m.group(0)

    text = _FENCE_RE.sub(take, reply or "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return RichReply(text=text, questions=questions, replies=replies[:6])


def signin_text(card: dict) -> str:
    """A ```signin card as chat text (Phase 18.12): messengers can't show the button,
    so it becomes the sign-in link (single-use, its state expires in 10 minutes) or the
    device code. Key fields never travel over a chat: the user is sent to the app."""
    title = str(card.get("title") or card.get("connector") or "the service")
    mode = card.get("mode")
    if mode == "device" and card.get("user_code"):
        uri = card.get("verification_uri_complete") or card.get("verification_uri") or ""
        return (f"🔐 **Sign in to {title}**: open {uri} and enter the code **{card['user_code']}**. "
                "Reply \"done\" once you've approved it.")
    if mode == "redirect" and str(card.get("authorize_url", "")).startswith("https://"):
        return (f"🔐 **Sign in to {title}**: {card['authorize_url']}\n"
                "The link works once and expires in 10 minutes. Reply \"done\" after approving.")
    return (f"🔐 {title} needs a key, which can't be sent over chat. Add it in the app: "
            "Settings → Connectors.")


def question_options(q: dict) -> list[str]:
    opts = [str(o) for o in (q.get("options") or [])]
    if not opts and q.get("qtype") == "true_false":
        opts = ["True", "False"]
    return opts


def visual_url(q: dict) -> str:
    v = q.get("visual")
    if isinstance(v, dict):
        v = v.get("url") or v.get("src") or ""
    v = str(v or "")
    return v if v.startswith(("/api/media/", "http://", "https://")) else ""


def question_text(q: dict, with_hint: bool = True) -> str:
    """A question card as plain chat text (markdown)."""
    lines = []
    head = "📝 Quick check-in" if q.get("survey") else "📝 Question"
    lines.append(f"**{head}**")
    lines.append(str(q.get("prompt") or "").strip())
    if q.get("code"):
        lines.append(f"```\n{q['code']}\n```")
    opts = question_options(q)
    if opts and q.get("qtype") in ("single", "true_false", "multi", "ordering"):
        lines.append("")
        lines.extend(f"{LETTERS[i] if i < len(LETTERS) else i + 1}. {o}" for i, o in enumerate(opts))
    if with_hint:
        lines.append("")
        lines.append(f"_{_TYPE_HINT.get(q.get('qtype', ''), 'Reply with your answer.')}_")
    return "\n".join(x for x in lines if x is not None).strip()


def answer_message(q: dict, response, confidence: str = "") -> str:
    """The canonical card answer the learning tree grades."""
    payload = {"response": response}
    if confidence:
        payload["confidence"] = confidence
    return f"[answer q={q.get('id')}] {json.dumps(payload, ensure_ascii=False)}"


def letters_to_response(q: dict, text: str):
    """Map a typed "B" / "A, C" to option indexes for choice questions; None
    when it doesn't look like letters (then the plain text is the answer)."""
    opts = question_options(q)
    if not opts or q.get("qtype") not in ("single", "true_false", "multi", "ordering"):
        return None
    raw = [p.strip().upper().rstrip(".)") for p in re.split(r"[,;\s]+", text.strip()) if p.strip()]
    if not raw or any(len(p) != 1 or p not in LETTERS[:len(opts)] for p in raw):
        return None
    idx = [LETTERS.index(p) for p in raw]
    if q.get("qtype") in ("single", "true_false"):
        return idx[0] if len(idx) == 1 else None
    return idx
