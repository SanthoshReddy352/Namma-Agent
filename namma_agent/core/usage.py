"""Per-request token accounting (PROGRESS.md Phase 2).

Every model call — the chat loop's steps AND the background calls nobody used to
count (context compaction, the Engram memory writer, chat titles, session
summaries, the watcher gate, skill capture, the weekly self-review, sub-agents)
— is recorded as one row in the ``usage_log`` table with its input, output,
cache-read and cache-write tokens.

How a call gets recorded without touching every caller:

* :class:`~namma_agent.core.providers.base.Provider` wraps each concrete
  provider's ``generate`` (``__init_subclass__``) so the response's normalized
  usage reaches :func:`record` after every call. Chains don't record — their
  member providers do — and nested calls are recorded once.
* **Attribution** comes from two context variables: the *kind* of work
  (``turn`` / ``compaction`` / ``memory`` / ``title`` / …; default
  ``background``) and the agent-loop *step*. The session id comes from the
  turn's current-session variable. :func:`usage_scope` sets them, and
  :func:`labeled` wraps a provider so every call through it carries a kind —
  the way the service tags the providers it hands to background subsystems.

The sink is a :class:`~namma_agent.core.memory.Database` installed with
:func:`set_sink`; with no sink (bare tests) recording is a no-op.
"""
from __future__ import annotations

import contextvars
import threading
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from namma_agent.core.logger import logger

#: What kind of work the current model call is for.
_KIND: contextvars.ContextVar[str] = contextvars.ContextVar("namma_usage_kind",
                                                            default="background")
#: The agent-loop step (1-based) of the current call; 0 outside the loop.
_STEP: contextvars.ContextVar[int] = contextvars.ContextVar("namma_usage_step", default=0)
#: True while a metered generate() is running — nested calls aren't re-counted.
_ACTIVE: contextvars.ContextVar[bool] = contextvars.ContextVar("namma_usage_active",
                                                               default=False)

#: Known kinds, in the order the usage panel lists them.
KINDS = ("turn", "delegate", "compaction", "memory", "title", "summary", "watcher",
         "skill_capture", "self_review", "routine", "background")

_sink: Any = None


class Ledger:
    """Everything one turn spent (Phase 15.4): every model call made while the
    turn runs — its own steps, in-turn compaction, and the sub-agents it waits on
    (they run in copied contexts, so they find this ledger too). A sub-agent's
    turn opens a child ledger that also adds into its parent's, so the parent's
    footer includes what its sub-agents cost."""

    def __init__(self, parent: Optional["Ledger"] = None):
        self.parent = parent
        self.turn_id = ""
        # Set once the turn's reply is saved (mark_saved): calls made after that —
        # the memory writer, the chat title, compaction, skill capture — are
        # background work the turn caused, added to the SAVED turn instead.
        self.saved_turn: Optional[int] = None
        self.session_id = ""
        self.inr_per_usd = 0.0
        self.db: Any = None  # where the reply was saved (defaults to the sink)
        self._lock = threading.Lock()
        self.calls = 0
        self.usage = {"input_tokens": 0, "output_tokens": 0,
                      "cache_read_tokens": 0, "cache_write_tokens": 0}
        self.by_kind: dict[str, dict] = {}
        self.cost: float = 0.0
        self.priced_calls = 0
        self.unpriced: set[str] = set()
        self.estimated = False
        # This turn's own calls only (BUG-27): a sub-agent's calls add into this
        # ledger too, but its own saved turn counts them, so the Usage page sums
        # the `own` share of every turn to count each call once.
        self.own_usage = dict(self.usage)
        self.own_cost: float = 0.0
        self.own_priced = 0

    def add(self, kind: str, model: str, usage: dict) -> None:
        from namma_agent.core.pricing import cost_usd

        cost = cost_usd(model, usage)
        node: Optional[Ledger] = self
        while node is not None:
            if node.saved_turn is not None:
                _add_to_saved_turn(node, kind, model, usage, cost, own=node is self)
            else:
                node._add(kind, model, usage, cost, own=node is self)
            node = node.parent

    def mark_saved(self, assistant_turn_id: Optional[int], session_id: str = "",
                   inr_per_usd: float = 0.0, db: Any = None) -> None:
        """The turn's reply is saved with this ledger's summary: later calls go to
        that saved turn (Phase 15.4, background calls a turn causes)."""
        if assistant_turn_id is None:
            return
        self.session_id = session_id or self.session_id
        self.inr_per_usd = float(inr_per_usd or 0.0)
        self.db = db
        self.saved_turn = int(assistant_turn_id)

    def _add(self, kind: str, model: str, usage: dict, cost: Optional[float],
             own: bool = True) -> None:
        with self._lock:
            if own:
                for k in self.own_usage:
                    self.own_usage[k] += int(usage.get(k) or 0)
                if cost is not None:
                    self.own_cost += cost
                    self.own_priced += 1
            self.calls += 1
            bucket = self.by_kind.setdefault(kind, {"calls": 0, "tokens": 0, "cost": 0.0})
            bucket["calls"] += 1
            for k in self.usage:
                v = int(usage.get(k) or 0)
                self.usage[k] += v
            bucket["tokens"] += sum(int(usage.get(k) or 0) for k in
                                    ("input_tokens", "output_tokens", "cache_write_tokens"))
            if cost is None:
                self.unpriced.add(model or "?")
            else:
                self.priced_calls += 1
                self.cost += cost
                bucket["cost"] += cost
            if usage.get("estimated"):
                self.estimated = True

    def summary(self) -> dict:
        """The footer's numbers. ``tokens`` is billable work (fresh input + cache
        writes + output); ``cached`` is cache reads, shown apart because they cost
        a tenth or less. ``cost`` is None when no call had a known price, and
        ``cost_partial`` says some calls were left out."""
        with self._lock:
            u = dict(self.usage)
            billable = u["input_tokens"] + u["cache_write_tokens"] + u["output_tokens"]
            priced_any = self.priced_calls > 0
            return {
                "tokens": billable,
                "cached": u["cache_read_tokens"],
                "usage": u,
                "calls": self.calls,
                "cost": round(self.cost, 6) if priced_any else None,
                "cost_partial": bool(self.unpriced) and priced_any,
                "unpriced": sorted(self.unpriced),
                "estimated": self.estimated,
                "by_kind": {k: {**v, "cost": round(v["cost"], 6)}
                            for k, v in self.by_kind.items()},
                "turn_id": self.turn_id,
                "own_tokens": (self.own_usage["input_tokens"]
                               + self.own_usage["cache_write_tokens"]
                               + self.own_usage["output_tokens"]),
                "own_cached": self.own_usage["cache_read_tokens"],
                "own_cost": round(self.own_cost, 6) if self.own_priced else None,
            }


_LEDGER: contextvars.ContextVar[Optional[Ledger]] = contextvars.ContextVar(
    "namma_usage_ledger", default=None)


#: The sub-agent run the current call belongs to ('' for the main agent).
_RUN: contextvars.ContextVar[str] = contextvars.ContextVar("namma_usage_run", default="")


def open_ledger() -> tuple[Ledger, contextvars.Token]:
    """Start a turn's ledger (nested under the current one, if any). A nested
    ledger (a sub-agent's turn) keeps its parent's ``turn_id``, so every usage
    row of one user prompt shares it."""
    import uuid
    parent = _LEDGER.get()
    ledger = Ledger(parent=parent)
    ledger.turn_id = parent.turn_id if parent is not None else uuid.uuid4().hex[:16]
    return ledger, _LEDGER.set(ledger)


@contextmanager
def run_scope(run_id: str) -> Iterator[None]:
    """Tag every model call inside the block with a sub-agent run id."""
    tok = _RUN.set(str(run_id or ""))
    try:
        yield
    finally:
        _RUN.reset(tok)


def close_ledger(token: contextvars.Token) -> None:
    _LEDGER.reset(token)


#: Called with {"session_id", "assistant_turn_id", "stats"} after background
#: usage was added to a saved turn, so open chats can refresh that footer. One
#: slot, set by the service alongside the sink.
_turn_listener: Any = None


def set_turn_listener(callback: Any) -> None:
    """Install the saved-turn footer listener (``None`` disables)."""
    global _turn_listener
    _turn_listener = callback


def _add_to_saved_turn(ledger: "Ledger", kind: str, model: str, usage: dict,
                       cost: Optional[float], own: bool = True) -> None:
    db = ledger.db if ledger.db is not None else _sink
    if db is None or not hasattr(db, "add_turn_usage"):
        return
    try:
        stats = db.add_turn_usage(ledger.saved_turn, kind=kind, model=model, usage=usage,
                                  cost=cost, inr_per_usd=ledger.inr_per_usd, own=own)
    except Exception as exc:  # noqa: BLE001 — accounting never breaks the work
        logger.debug("[usage] saved-turn add failed: %s", exc)
        return
    if not stats:
        return
    cb = _turn_listener
    if cb is None:
        return
    try:
        cb({"session_id": ledger.session_id, "assistant_turn_id": ledger.saved_turn,
            "stats": stats})
    except Exception as exc:  # noqa: BLE001
        logger.debug("[usage] turn listener failed: %s", exc)


@contextmanager
def use_ledger(ledger: Optional["Ledger"]) -> Iterator[None]:
    """Run the block under a captured turn ledger (work queued by a turn and done
    later on another thread, such as the memory writer)."""
    if ledger is None:
        yield
        return
    tok = _LEDGER.set(ledger)
    try:
        yield
    finally:
        _LEDGER.reset(tok)


@contextmanager
def for_saved_turn(session_id: str, assistant_turn_id: Optional[int], turn_id: str = "",
                   inr_per_usd: float = 0.0, db: Any = None) -> Iterator[None]:
    """Attribute every model call in the block to an already-saved reply: the
    chat title after the first reply, or a chat's summary for later recall."""
    if assistant_turn_id is None:
        yield
        return
    ledger = Ledger()
    ledger.turn_id = turn_id or ""
    ledger.mark_saved(assistant_turn_id, session_id, inr_per_usd, db=db)
    with use_ledger(ledger):
        yield


def current_ledger() -> Optional[Ledger]:
    return _LEDGER.get()


def set_sink(db: Any) -> None:
    """Install the Database that receives usage rows (``None`` disables)."""
    global _sink
    _sink = db


def get_sink() -> Any:
    return _sink


def current_kind() -> str:
    return _KIND.get()


@contextmanager
def usage_scope(kind: Optional[str] = None, step: Optional[int] = None) -> Iterator[None]:
    """Attribute every model call inside the block to ``kind`` (and ``step``)."""
    tokens = []
    if kind:
        tokens.append((_KIND, _KIND.set(kind)))
    if step is not None:
        tokens.append((_STEP, _STEP.set(int(step))))
    try:
        yield
    finally:
        for var, tok in reversed(tokens):
            var.reset(tok)


def set_step(step: int) -> contextvars.Token:
    return _STEP.set(int(step))


def reset_step(token: contextvars.Token) -> None:
    _STEP.reset(token)


def record(provider: Any, resp: Any) -> None:
    """Persist one call's usage. Never raises — accounting must not break a turn."""
    db = _sink
    usage = getattr(resp, "usage", None) or {}
    if not usage:
        return
    model = str(getattr(resp, "model", "") or getattr(provider, "model", "") or "")
    ledger = _LEDGER.get()
    if ledger is not None:
        try:
            ledger.add(_KIND.get(), model, usage)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[usage] ledger add failed: %s", exc)
    if db is None or not hasattr(db, "log_usage"):
        return
    try:
        from namma_agent.core.interactive import get_current_session

        session_id = get_current_session() or ""
    except Exception:  # noqa: BLE001
        session_id = ""
    if not session_id and ledger is not None:
        session_id = ledger.session_id
    try:
        db.log_usage(
            kind=_KIND.get(), session_id=session_id, step=_STEP.get(),
            provider=str(getattr(resp, "provider", "") or getattr(provider, "name", "")),
            model=model, usage=usage,
            turn_id=getattr(ledger, "turn_id", "") if ledger is not None else "",
            run_id=_RUN.get())
    except Exception as exc:  # noqa: BLE001
        logger.debug("[usage] record failed: %s", exc)


def metered(generate):
    """Decorator for a provider's ``generate``: record usage once per call."""
    import functools

    @functools.wraps(generate)
    def wrapper(self, *args, **kwargs):
        if _ACTIVE.get():
            return generate(self, *args, **kwargs)
        token = _ACTIVE.set(True)
        try:
            resp = generate(self, *args, **kwargs)
        finally:
            _ACTIVE.reset(token)
        record(self, resp)
        return resp

    wrapper.__namma_metered__ = True  # type: ignore[attr-defined]
    return wrapper


class _LabeledProvider:
    """A provider proxy whose calls are attributed to a fixed usage kind."""

    def __init__(self, provider: Any, kind: str):
        self.__dict__["_inner"] = provider
        self.__dict__["_kind"] = kind

    def generate(self, *args, **kwargs):
        with usage_scope(self._kind):
            return self._inner.generate(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._inner, name, value)


def labeled(provider: Any, kind: str) -> Any:
    """Wrap ``provider`` so every ``generate`` through it is logged as ``kind``.
    ``None`` passes through (callers often hold an optional provider)."""
    if provider is None:
        return None
    if isinstance(provider, _LabeledProvider):
        provider = provider._inner
    return _LabeledProvider(provider, kind)
