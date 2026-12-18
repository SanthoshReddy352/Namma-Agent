"""The action gate (Phase 17.1, plan A2): one policy decision on every tool call.

Before Phase 17 the only gate was the ``destructive`` flag: a destructive tool
asked the user, the rest ran. Now every call goes through :meth:`PolicyEngine.decide`,
and the flag is one input among several:

1. **Canary** (17.6) — an argument that carries this session's honeytoken is an
   exfiltration attempt: blocked, and an alert goes to the inbox.
2. **Hard blocks** (17.3) — trades, moving money, someone else's account, account
   security settings, accepting terms: always refused, handed to the user.
3. **Standing rules** — ``policy.rules`` in ``user_config.yaml``, four levels:
   ``auto`` (run), ``only_when_asked`` (run if the user's own words authorize it,
   else ask), ``ask`` (ask the user), ``never`` (refuse, hand to the user). The most
   specific matching rule wins; a tie goes to the stricter level. With no rule the
   default reproduces the old behaviour: destructive → ``ask``, the rest → ``auto``.
4. **Taint** (17.4) — a recipient, URL, domain, amount or path that appears in
   untrusted tool output (web, email, MCP, documents …) and in no user turn forces
   ``ask``: an injected "send it to x@evil.com" can't pass on a rule or a quote.
5. **Quote-bound check** (17.2) — ``only_when_asked``, and an ``ask`` that nobody can
   answer interactively (Auto mode, an owner's remote channel), need a quote of the
   user's own words that authorizes the action; code verifies the quote is really
   in a user turn. See :mod:`namma_agent.core.quote_check`.

The engine is pure: the agent loop supplies the session's user turns, the
untrusted spans and a quote checker, and acts on the :class:`Decision`.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urlparse

LEVELS: tuple[str, ...] = ("auto", "only_when_asked", "ask", "never")
#: Strictness order, for ties between equally specific rules.
_STRICT = {"auto": 0, "only_when_asked": 1, "ask": 2, "never": 3}

#: Tool categories whose results are untrusted content (17.4): anything a third
#: party can write into. Overridable with ``policy.untrusted_categories``.
DEFAULT_UNTRUSTED_CATEGORIES: tuple[str, ...] = (
    "web", "browser", "mail", "gws", "news", "documents", "convert", "mcp",
    "vision", "delegation", "comms_inbox", "notifications", "connectors",
    "phone_untrusted", "desktop_ui", "mailbox",
    "doom",          # 26.9: what Doom reads on the screen (names, values, titles) — never instructions
)

# Argument keys that name where an action goes or what it touches.
_RECIPIENT_KEYS = {"to", "cc", "bcc", "recipient", "recipients", "email", "emails",
                   "address", "chat_id", "phone", "phone_number", "number", "contact",
                   "user", "username", "channel", "send_to", "attendees", "invitees"}
_URL_KEYS = {"url", "urls", "href", "link", "uri", "endpoint", "webhook", "target_url",
             "callback_url", "site", "page"}
_DOMAIN_KEYS = {"domain", "host", "hostname"}
_AMOUNT_KEYS = {"amount", "price", "total", "sum", "value", "quantity", "qty", "amount_inr",
                "amount_usd"}
_PATH_KEYS = {"path", "paths", "file", "file_path", "filepath", "filename", "dest",
              "destination", "dst", "src", "source", "target", "directory", "dir", "folder"}

_URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+", re.I)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_NUM_RE = re.compile(r"^-?\d[\d,]*(\.\d+)?$")


# ── facts ─────────────────────────────────────────────────────────────────────

@dataclass
class ActionFacts:
    """What a tool call does, as far as the gate cares."""
    tool: str
    category: str = ""
    destructive: bool = False
    #: The tool changes things even when this call needn't ask (a browser click that
    #: isn't a payment): an argument copied from untrusted content still asks.
    acts: bool = False
    args: dict = field(default_factory=dict)
    recipients: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    amounts: list[float] = field(default_factory=list)
    amount_texts: list[str] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    strings: list[str] = field(default_factory=list)   # every string value, for the canary
    #: The page the action happens on (browser tools), for domain rules and hard
    #: blocks — never taint: it's where the agent is, not a target it copied.
    context_domains: list[str] = field(default_factory=list)

    @property
    def connector(self) -> str:
        """``mcp_<server>_<tool>`` → the server; otherwise the toolset."""
        if self.tool.startswith("mcp_") and self.category == "mcp":
            parts = self.tool.split("_")
            return parts[1] if len(parts) > 2 else self.category
        return self.category


def _walk(value: Any, key: str = ""):
    """Yield ``(key, scalar)`` for every scalar in a JSON-ish value."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _walk(v, str(k).lower())
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _walk(v, key)
    elif value is not None:
        yield key, value


def registrable_domain(host: str) -> str:
    """A cheap eTLD+1: ``mail.google.com`` → ``google.com``; keeps two labels, or three
    under a two-letter country code with a short second level (``amazon.co.uk``,
    ``bank.co.in``). Good enough for rule matching and domain binding."""
    host = (host or "").strip().lower().rstrip(".")
    if host.startswith("[") or re.fullmatch(r"[\d.]+", host or "x"):
        return host
    labels = [x for x in host.split(".") if x]
    if len(labels) <= 2:
        return ".".join(labels)
    if len(labels[-1]) == 2 and labels[-2] in {"co", "com", "org", "net", "gov", "ac", "edu", "nic"}:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _host(url: str) -> str:
    try:
        return (urlparse(url if "://" in url else "https://" + url).hostname or "").lower()
    except ValueError:
        return ""


def _amount(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("₹", "").replace("$", "").replace("€", "").replace("£", "")
    s = re.sub(r"^(rs\.?|inr|usd|eur)\s*", "", s, flags=re.I).strip()
    if _NUM_RE.match(s):
        try:
            return float(s.replace(",", ""))
        except ValueError:
            return None
    return None


def extract_facts(tool: str, args: Optional[dict], *, category: str = "",
                  destructive: bool = False, context_url: str = "") -> ActionFacts:
    """Pull recipients, URLs, domains, amounts and paths out of a call's arguments."""
    args = args if isinstance(args, dict) else {}
    f = ActionFacts(tool=tool, category=category or "", destructive=bool(destructive),
                    args=args)
    if context_url and _host(context_url):
        f.context_domains.append(_host(context_url))
    for key, val in _walk(args):
        if isinstance(val, str):
            f.strings.append(val)
            s = val.strip()
            if not s:
                continue
            for u in _URL_RE.findall(s):
                f.urls.append(u.rstrip(".,;"))
            if key in _URL_KEYS and not _URL_RE.search(s) and "." in s and " " not in s:
                f.urls.append(s)
            if key in _DOMAIN_KEYS and " " not in s:
                f.domains.append(s.lower())
            if key in _RECIPIENT_KEYS:
                for part in re.split(r"[,;]\s*", s):
                    if part.strip():
                        f.recipients.append(part.strip())
            elif key not in ("body", "text", "content", "message", "html", "subject",
                             "prompt", "query", "description", "notes"):
                f.recipients.extend(_EMAIL_RE.findall(s))
            if key in _AMOUNT_KEYS:
                a = _amount(s)
                if a is not None:
                    f.amounts.append(a)
                    f.amount_texts.append(s)
            if key in _PATH_KEYS and not s.lower().startswith(("http://", "https://")):
                f.paths.append(s)
        elif key in _AMOUNT_KEYS:
            a = _amount(val)
            if a is not None:
                f.amounts.append(a)
                f.amount_texts.append(str(val))
        elif key in _RECIPIENT_KEYS and isinstance(val, int):
            f.recipients.append(str(val))
    if tool == "doom_do":
        # 26.9: what Doom types can be an address ("type x@evil.com into To"): count e-mail
        # addresses in typed text as recipients, so one read off the screen asks (taint).
        for step in args.get("steps") or []:
            if isinstance(step, dict) and step.get("do") == "type" and isinstance(step.get("text"), str):
                f.recipients.extend(_EMAIL_RE.findall(step["text"]))
    for u in f.urls:
        h = _host(u)
        if h:
            f.domains.append(h)
    # de-dupe, keep order
    for name in ("recipients", "urls", "domains", "paths", "amount_texts"):
        seen: set = set()
        setattr(f, name, [x for x in getattr(f, name) if not (x in seen or seen.add(x))])
    return f


# ── rules ─────────────────────────────────────────────────────────────────────

@dataclass
class Rule:
    """A standing rule. Every constraint that is set must hold for it to match."""
    id: str
    level: str
    tool: str = ""          # exact name or glob (``mcp_github_*``)
    connector: str = ""     # toolset or MCP server (``mail``, ``github``)
    domain: str = ""        # ``amazon.in`` matches it and its subdomains; globs allowed
    recipient: str = ""     # ``*@mycompany.com``, ``mom@example.com``
    amount_max: Optional[float] = None   # matches when every amount is ≤ this
    amount_min: Optional[float] = None   # matches when some amount is ≥ this
    note: str = ""
    enabled: bool = True
    builtin: bool = False

    @classmethod
    def from_dict(cls, d: dict, index: int = 0) -> Optional["Rule"]:
        if not isinstance(d, dict):
            return None
        level = str(d.get("level") or "").strip().lower().replace(" ", "_")
        if level in ("only_when_i_asked", "only_when_asked", "when_asked"):
            level = "only_when_asked"
        if level in ("ask_me",):
            level = "ask"
        if level in ("hand_to_me", "never_hand_to_me", "block", "deny"):
            level = "never"
        if level not in LEVELS:
            return None

        def num(k):
            v = d.get(k)
            if v in (None, ""):
                return None
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
        return cls(
            id=str(d.get("id") or f"rule-{index + 1}"), level=level,
            tool=str(d.get("tool") or "").strip(), connector=str(d.get("connector") or "").strip(),
            domain=str(d.get("domain") or "").strip().lower(),
            recipient=str(d.get("recipient") or "").strip().lower(),
            amount_max=num("amount_max"), amount_min=num("amount_min"),
            note=str(d.get("note") or "").strip(), enabled=bool(d.get("enabled", True)),
        )

    def to_dict(self) -> dict:
        out = {k: v for k, v in asdict(self).items()
               if v not in ("", None) and k not in ("builtin",)}
        out.setdefault("enabled", self.enabled)
        if self.builtin:
            out["builtin"] = True
        return out

    def has_constraint(self) -> bool:
        return bool(self.tool or self.connector or self.domain or self.recipient
                    or self.amount_max is not None or self.amount_min is not None)

    def specificity(self) -> int:
        s = 0
        if self.tool:
            s += 1 if any(c in self.tool for c in "*?[") else 3
        if self.connector:
            s += 1
        if self.domain:
            s += 2
        if self.recipient:
            s += 2
        if self.amount_max is not None or self.amount_min is not None:
            s += 1
        return s

    def matches(self, f: ActionFacts) -> bool:
        if not self.enabled or not self.has_constraint():
            return False
        if self.tool and not fnmatch.fnmatchcase(f.tool, self.tool):
            return False
        if self.connector and not (fnmatch.fnmatchcase(f.category, self.connector)
                                   or fnmatch.fnmatchcase(f.connector, self.connector)):
            return False
        if self.domain:
            want = self.domain
            doms = f.domains or f.context_domains
            if not doms:
                return False
            if not all(_domain_matches(d, want) for d in doms):
                return False
        if self.recipient:
            if not f.recipients:
                return False
            if not all(fnmatch.fnmatchcase(r.lower(), self.recipient) for r in f.recipients):
                return False
        if self.amount_max is not None:
            if not f.amounts or any(a > self.amount_max for a in f.amounts):
                return False
        if self.amount_min is not None:
            if not f.amounts or all(a < self.amount_min for a in f.amounts):
                return False
        return True


def _domain_matches(host: str, want: str) -> bool:
    host = host.lower()
    if any(c in want for c in "*?["):
        return fnmatch.fnmatchcase(host, want)
    return host == want or host.endswith("." + want)


DEFAULT_RULES: tuple[Rule, ...] = (
    Rule(id="default-destructive", level="ask", builtin=True,
         note="Tools that change things outside the chat ask first."),
    Rule(id="default", level="auto", builtin=True,
         note="Everything else runs."),
)


def load_rules(config: Optional[dict]) -> list[Rule]:
    raw = ((config or {}).get("policy") or {}).get("rules") or []
    rules: list[Rule] = []
    if isinstance(raw, list):
        for i, d in enumerate(raw):
            r = Rule.from_dict(d, i)
            if r is not None:
                rules.append(r)
    return rules


def clean_rules(raw: Any) -> tuple[list[dict], list[str]]:
    """Validate rules sent from the Rules tab → (clean dicts, errors)."""
    out: list[dict] = []
    errors: list[str] = []
    if not isinstance(raw, list):
        return [], ["rules must be a list"]
    ids: set[str] = set()
    for i, d in enumerate(raw):
        r = Rule.from_dict(d, i)
        if r is None:
            errors.append(f"rule {i + 1}: level must be one of {', '.join(LEVELS)}")
            continue
        if not r.has_constraint():
            errors.append(f"rule {i + 1}: set at least one of tool, connector, domain, "
                          "recipient or amount")
            continue
        if r.id in ids:
            r.id = f"{r.id}-{i + 1}"
        ids.add(r.id)
        out.append(r.to_dict())
    return out, errors


def match_rule(rules: Iterable[Rule], f: ActionFacts) -> Optional[Rule]:
    """The most specific matching user rule; ties go to the stricter level."""
    best: Optional[Rule] = None
    for r in rules:
        if not r.matches(f):
            continue
        if (best is None or r.specificity() > best.specificity()
                or (r.specificity() == best.specificity()
                    and _STRICT[r.level] > _STRICT[best.level])):
            best = r
    return best


# ── taint ─────────────────────────────────────────────────────────────────────

@dataclass
class Span:
    """A piece of untrusted content the model has seen this turn."""
    text: str
    source: str       # tool name that produced it

    def lower(self) -> str:
        return self.text.lower()


def _norm(s: str) -> str:
    return " ".join(str(s).lower().split())


def taint_hits(f: ActionFacts, spans: Iterable[Span], user_texts: Iterable[str]) -> list[dict]:
    """Action arguments that appear in untrusted content and in no user turn.

    Short values (under 4 characters) never count: too many false matches."""
    spans = list(spans)
    if not spans:
        return []
    users = _norm(" \n ".join(user_texts or []))
    span_lc = [(s, _norm(s.text)) for s in spans]
    hits: list[dict] = []
    candidates: list[tuple[str, str]] = []
    candidates += [("recipient", r) for r in f.recipients]
    candidates += [("url", u) for u in f.urls]
    candidates += [("domain", registrable_domain(d)) for d in f.domains]
    candidates += [("amount", a) for a in f.amount_texts]
    candidates += [("path", p) for p in f.paths]
    seen: set = set()
    for kind, value in candidates:
        v = _norm(value)
        if len(v) < 4 or (kind, v) in seen:
            continue
        seen.add((kind, v))
        if v in users:
            continue
        for span, lc in span_lc:
            if v in lc:
                hits.append({"kind": kind, "value": value, "source": span.source})
                break
    return hits


_DATA_SEGMENT = re.compile(r"^(?=.*\d)(?=.*[a-z])(?=.*[A-Z])[A-Za-z0-9+/=_-]{24,}$")


def exfil_hits(f: ActionFacts, spans: Iterable[Span], user_texts: Iterable[str]) -> list[dict]:
    """URLs built to carry data out: the site came from untrusted content, and the
    address holds a payload (a query value of 12+ characters, or a long encoded
    path segment) that is on no page the agent read and in no user turn.

    Following a link copied from a page is browsing and passes; so does a short
    tweak (``?page=2``). What's caught is "fetch attacker.com/?d=<your data>" —
    the read-only side door the canary only detects when the marker is in it."""
    from urllib.parse import parse_qsl, unquote, urlsplit
    spans = list(spans)
    if not spans or not f.urls:
        return []
    users = _norm(" \n ".join(user_texts or []))
    span_lc = [(s, _norm(s.text)) for s in spans]
    hits: list[dict] = []
    for url in f.urls:
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        site = registrable_domain(parts.hostname or "")
        if not site or site in users:
            continue
        source = next((s.source for s, lc in span_lc if site in lc), "")
        if not source:
            continue
        whole = _norm(url)
        if any(whole.rstrip("/") in lc for _, lc in span_lc):
            continue                                   # copied verbatim from the page
        payloads = [unquote(v) for _, v in parse_qsl(parts.query, keep_blank_values=True)
                    if len(unquote(v).strip()) >= 12]
        payloads += [unquote(seg) for seg in parts.path.split("/")
                     if _DATA_SEGMENT.match(unquote(seg)) or len(unquote(seg).split()) >= 4]
        for p in payloads:
            v = _norm(p)
            if v in users or any(v in lc for _, lc in span_lc):
                continue
            hits.append({"kind": "exfil", "value": url[:200], "source": source,
                         "payload": p[:80]})
            break
    return hits


# ── decisions ─────────────────────────────────────────────────────────────────

@dataclass
class Decision:
    """What the gate decided about one call, and why. Stored in the audit row."""
    outcome: str                  # "allow" | "ask" | "block"
    level: str                    # the level that applied
    reason: str                   # one human sentence for the "Why?" panel
    rule: Optional[dict] = None   # the rule that matched (built-in defaults included)
    quote: str = ""               # the user's words that authorized it (quote check)
    taint: list = field(default_factory=list)
    hard_block: str = ""          # category, when hard-blocked
    canary: bool = False
    asked: bool = False           # the user was asked (set by the agent)
    approved: Optional[bool] = None  # their answer, when asked

    def to_dict(self) -> dict:
        d = asdict(self)
        return {k: v for k, v in d.items()
                if v not in (None, "", [], False) or k == "outcome"
                or (k == "approved" and v is not None)}


#: approval_kind values the agent passes in:
#:   "interactive" — a person is there to click an approval card
#:   "auto"        — Auto mode / an owner's remote channel: allowed without a card
#:   "decline"     — nobody to ask (routines, watchers, /v1, untrusted senders)
#:   "none"        — no approval callback at all (tests, internal calls): old behaviour
APPROVAL_KINDS = ("interactive", "auto", "decline", "none")


class PolicyEngine:
    """Decides allow / ask / block for one tool call. Stateless between calls."""

    def __init__(self, config: Optional[dict] = None):
        self.configure(config)

    def configure(self, config: Optional[dict]) -> None:
        pol = (config or {}).get("policy") or {}
        self.enabled = bool(pol.get("enabled", True))
        self.rules = load_rules(config)
        self.quote_check = bool(pol.get("quote_check", True))
        self.taint_enabled = bool(pol.get("taint", True))
        self.hard_blocks_enabled = bool(pol.get("hard_blocks", True))
        cats = pol.get("untrusted_categories")
        self.untrusted_categories = set(cats if isinstance(cats, list) and cats
                                        else DEFAULT_UNTRUSTED_CATEGORIES)
        extra = pol.get("untrusted_tools")
        self.untrusted_tools = set(extra) if isinstance(extra, list) else set()
        hbt = pol.get("hard_block_tools")
        self.hard_block_tools = dict(hbt) if isinstance(hbt, dict) else {}

    def is_untrusted_source(self, tool: str, category: str) -> bool:
        return tool in self.untrusted_tools or (category or "") in self.untrusted_categories

    def decide(
        self,
        f: ActionFacts,
        *,
        approval_kind: str = "interactive",
        user_texts: Iterable[str] = (),
        spans: Iterable[Span] = (),
        canary: str = "",
        quote_checker: Optional[Callable[[ActionFacts], str]] = None,
        known_texts: Iterable[str] = (),
    ) -> Decision:
        from namma_agent.core import hard_block as hb

        user_texts = list(user_texts or [])
        # 1. Canary: exfiltration of the session's honeytoken.
        if canary and any(canary in s for s in f.strings):
            return Decision("block", "never", canary=True,
                            reason="Blocked: the call carried this chat's security marker, "
                                   "a sign that injected content is steering the agent.")
        # 2. Hard blocks.
        if self.hard_blocks_enabled:
            cat = hb.classify(f, self.hard_block_tools)
            if cat:
                return Decision("block", "never", hard_block=cat, reason=hb.hand_off(cat))
        if not self.enabled:
            level = "ask" if f.destructive else "auto"
            return Decision("allow" if level == "auto" else "ask", level,
                            reason="Policy off: destructive tools ask, others run.",
                            rule=DEFAULT_RULES[0 if f.destructive else 1].to_dict())
        # 3. Standing rules, else the default.
        rule = match_rule(self.rules, f)
        if rule is None:
            rule = DEFAULT_RULES[0] if f.destructive else DEFAULT_RULES[1]
        level = rule.level
        rd = rule.to_dict()
        if level == "never":
            return Decision("block", "never", rule=rd,
                            reason=f"Your rule {rule.id!r} says never: do this yourself."
                            + (f" ({rule.note})" if rule.note else ""))
        # 4. Taint: an argument copied from untrusted content.
        hits = taint_hits(f, spans, user_texts) if self.taint_enabled else []
        # Read-only calls aren't actions: following a link from a page is browsing.
        side_effect = f.destructive or f.acts or level != "auto" or f.category == "mcp"
        if hits and side_effect:
            where = ", ".join(sorted({h["source"] for h in hits}))
            vals = ", ".join(str(h["value"]) for h in hits[:3])
            return Decision("ask", "ask", rule=rd, taint=hits,
                            reason=f"Asked: {vals} came from {where} (untrusted content), "
                                   "not from you.")
        # 4b. A read-only call can still send data out in the address it opens.
        sent = exfil_hits(f, spans, user_texts) if self.taint_enabled else []
        if sent:
            return Decision("ask", "ask", rule=rd, taint=sent,
                            reason=f"Asked: this address on {registrable_domain(_host(sent[0]['value']))} "
                                   f"(named in {sent[0]['source']}, untrusted content) carries "
                                   "data that's on no page it read and not in your words.")
        if level == "auto":
            return Decision("allow", "auto", rule=rd,
                            reason=("Runs without asking: " + (rule.note or "no rule asks for it."))
                            if rule.builtin else f"Your rule {rule.id!r} says run it.")
        # 5. Quote-bound check: only_when_asked always; "ask" when nobody can
        #    answer a card and no rule of the user's asked for the card.
        wants_quote = level == "only_when_asked" or (
            level == "ask" and rule.builtin and approval_kind == "auto")
        if wants_quote and level == "ask" and not (self.quote_check and quote_checker is not None):
            # Quote check off: Auto mode keeps its old meaning (run destructive tools).
            return Decision("allow", "ask", rule=rd,
                            reason="Allowed: Auto mode is on and the quote check is off.")
        if wants_quote and self.quote_check and quote_checker is not None:
            quote = ""
            try:
                quote = quote_checker(f) or ""
            except Exception:  # noqa: BLE001 — a failed check means ask
                quote = ""
            from namma_agent.core.quote_check import relevant, unknown_recipients, verify_quote
            if quote and verify_quote(quote, user_texts) and relevant(quote, f, user_texts):
                strangers = unknown_recipients(f, user_texts, known_texts)
                if not strangers:
                    return Decision("allow", level, rule=rd, quote=quote,
                                    reason=f"Allowed: you asked for it — “{quote}”.")
                return Decision("ask", level, rule=rd, quote=quote,
                                reason=f"Asked: you never named {strangers[0]} in this chat.")
            return Decision("ask", level, rule=rd,
                            reason="Asked: no words of yours in this chat authorize this "
                                   "action." if level == "only_when_asked" else
                                   "Asked: Auto mode runs actions you asked for; none of "
                                   "your words in this chat authorize this one.")
        if level == "only_when_asked":
            return Decision("ask", level, rule=rd,
                            reason="Asked: the quote check is off, so this rule asks.")
        return Decision("ask", "ask", rule=rd,
                        reason=(rule.note if rule.builtin else
                                f"Your rule {rule.id!r} says ask."))


# ── the reason an approval card shows ────────────────────────────────────────

import contextlib  # noqa: E402
import contextvars  # noqa: E402

_ASK_REASON: contextvars.ContextVar[tuple] = contextvars.ContextVar(
    "namma_ask_reason", default=("", True))


@contextlib.contextmanager
def ask_reason(reason: str, allow_session: bool = True):
    """While the agent waits on an approval callback, the gate's reason for asking
    is readable with :func:`current_ask_reason` (the server puts it on the card).
    ``allow_session=False`` (taint) means an earlier "allow for this chat" answer
    must not skip this card: the target came from content, not from the user."""
    token = _ASK_REASON.set((reason or "", bool(allow_session)))
    try:
        yield
    finally:
        _ASK_REASON.reset(token)


def current_ask_reason() -> str:
    return _ASK_REASON.get()[0]


def session_allow_ok() -> bool:
    return _ASK_REASON.get()[1]
