"""Phase 26.7: the Doom loop (backend).

A Doom run is an ordinary agent turn (``core/agent.py``) in a session of its own kind
(``kind: "doom"``), with:

* **a mode**, kept in the session's ``meta``:
  - ``guide``: it looks and points things out with ink; it never acts;
  - ``background`` (the default): only UI Automation actions (no real mouse or keyboard), so
    the user can keep working in another window;
  - ``drive``: real mouse and keyboard; needs "Allow Drive mode" once (``doom.allow_drive``,
    Freefall's rule);
* **Doom's tools always sent** (``doom_look``, ``doom_do``, ``doom_note``, ``doom_done``; never
  deferred behind ``tool_search``), and the older desktop action tools left out, so the mode
  can't be stepped around;
* **a Doom block in the system prompt** (:func:`prompt_block`, ``{name}`` = the assistant's
  name, from ``core/persona.py``'s ``DOOM_PROMPT``);
* **budgets** per run: actions (``doom.max_steps``), minutes (``doom.max_minutes``) and ₹
  (``doom.max_cost_inr``): a notice at 50 %, a pause-and-ask at 80 % (Skydive's pattern: the
  panel's Resume carries on), and at 100 % no more actions.

Before the model is called, :func:`check_start` refuses a model that can't see images or
that failed Doom's coordinate check (``core/doom_grid.py``), and instant commands
(``core/doom_instant.py``) run with no model call at all.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

MODES = ("guide", "background", "drive")
SPEEDS = ("deliberate", "balanced", "fast")
DEFAULTS = {"mode": "background", "allow_drive": False, "max_steps": 60, "max_minutes": 15,
            "max_cost_inr": 25.0, "grids": {},
            "listen": True,     # 26.8: the shortcut opens the mic (off = muted: it opens for typing)
            "speak": False,     # 26.8: short spoken status phrases (off by default, Freefall)
            "blocked_apps": [],  # 26.9: apps Doom never acts in (process names, e.g. "excel")
            "only_apps": [],     # 26.9: when set, the only apps Doom may act in
            "private": False,    # 26.9: only the target window is sent; the rest is blacked out
            "action_speed": "balanced",   # 26.12: deliberate | balanced | fast (the cursor's glide)
            "model": "",         # 26.12: a model profile id for Doom's runs ("" = the chat's model)
            "consent": {}}       # 26.10: providers allowed to get pictures of the screen {key: date}
#: 26.9: close/quit chords (and steps "Allow for this chat" covers) run after this countdown.
COUNTDOWN_S = 3.0
MAX_APPS = 50
#: 26.8: an ask started early from stable partial speech waits this long for the final words.
CONFIRM_WAIT_S = 30.0
DOOM_TOOLS = ("doom_look", "doom_do", "doom_note", "doom_done")
#: Desktop tools a Doom run doesn't get: doom_look / doom_do replace them, and they would let
#: the model act outside the run's mode (desktop_point is real input even in Background).
REPLACED = ("screen_look", "desktop_point", "desktop_ui_act", "screen_ink", "desktop_screenshot")
FALLBACK_INR_PER_USD = 85.0     # only for the budget, when pricing.inr_per_usd isn't set
KIND = "doom"

_cfg_cache: dict = {"at": 0.0, "value": {}}
#: 26.11: the settings a hosted brain sends its hands with each call (its own Settings → Doom).
SHARED = ("mode", "allow_drive", "max_steps", "max_minutes", "blocked_apps", "only_apps", "private")
_brain: dict = {}


def shared_settings() -> dict:
    """What the brain sends with each call to the PC's hands."""
    s = settings()
    return {k: s[k] for k in SHARED}


def use_brain_settings(values: Optional[dict]) -> None:
    """On the hands: follow the brain's settings (None: this PC's own again). The ₹ budget is the
    brain's to check (it sees the model's spend), so it's off here."""
    _brain.clear()
    if isinstance(values, dict):
        _brain.update({k: v for k, v in values.items() if k in SHARED})
        _brain["max_cost_inr"] = 0.0
        for k in ("blocked_apps", "only_apps"):
            if k in _brain:
                try:
                    _brain[k] = app_list(_brain[k])
                except ValueError:
                    _brain[k] = []


def settings(fresh: bool = False) -> dict:
    """Doom's settings: ``config.yaml``'s ``doom:`` block over :data:`DEFAULTS` (re-read every 10 s)."""
    now = time.time()
    if fresh or now - _cfg_cache["at"] > 10:
        value: dict = {}
        try:
            from namma_agent.config import load_config
            cfg = load_config() or {}
            value = dict(cfg.get("doom") or {})
            value["_inr_per_usd"] = float((cfg.get("pricing") or {}).get("inr_per_usd") or 0)
        except Exception:  # noqa: BLE001
            pass
        _cfg_cache.update(at=now, value=value)
    out = {**DEFAULTS, **{k: v for k, v in _cfg_cache["value"].items() if v is not None}, **_brain}
    if out.get("mode") not in MODES:
        out["mode"] = DEFAULTS["mode"]
    return out


def save_settings(updates: dict) -> dict:
    """Write some of Doom's settings to the user's config (Settings → Doom, 26.12)."""
    from namma_agent.config import update_config
    clean = {k: v for k, v in (updates or {}).items() if k in DEFAULTS and k not in ("grids", "consent")}
    if "mode" in clean and clean["mode"] not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    if "action_speed" in clean:
        clean["action_speed"] = str(clean["action_speed"] or "").lower()
        if clean["action_speed"] not in SPEEDS:
            raise ValueError(f"action_speed must be one of {', '.join(SPEEDS)}")
    if "model" in clean:
        clean["model"] = str(clean["model"] or "").strip()[:120]
    for key in ("blocked_apps", "only_apps"):
        if key in clean:
            clean[key] = app_list(clean[key])
    for flag in ("allow_drive", "listen", "speak", "private"):
        if flag in clean:
            clean[flag] = clean[flag] is True or str(clean[flag]).lower() == "true"
    for key, lo, hi, kind in (("max_steps", 1, 500, int), ("max_minutes", 1, 240, float),
                              ("max_cost_inr", 0, 10000, float)):
        if key in clean:
            try:
                clean[key] = max(lo, min(hi, kind(clean[key])))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} must be a number") from exc
    if clean:
        update_config({"doom": clean})
    _cfg_cache["at"] = 0.0
    return settings(fresh=True)


def norm_app(name: str) -> str:
    """An app as Doom's lists hold it: the process name, lower case, without ".exe"."""
    a = str(name or "").strip().lower()
    return a[:-4] if a.endswith(".exe") else a


def app_list(value) -> list:
    """A list of apps from Settings (a list, or text split by commas / new lines)."""
    if isinstance(value, str):
        value = value.replace("\n", ",").split(",")
    if not isinstance(value, (list, tuple)):
        raise ValueError("an app list is a list of app names")
    out: list = []
    for v in value:
        a = norm_app(v)
        if a and len(a) <= 80 and a not in out:
            out.append(a)
    return out[:MAX_APPS]


def app_refused(app: str) -> str:
    """Why the user's own lists keep Doom out of this app ("" when they don't)."""
    a = norm_app(app)
    if not a:
        return ""
    cfg = settings()
    if a in (cfg.get("blocked_apps") or []):
        return f"You blocked {a} for Doom (Settings → Doom): do that part yourself."
    only = cfg.get("only_apps") or []
    if only and a not in only:
        return (f"Doom only acts in {', '.join(only)} (Settings → Doom), and this is {a}: "
                "do that part yourself or add it there.")
    return ""


def mode_allowed(mode: str) -> Optional[str]:
    """Why this mode can't be used now ("" / None when it can)."""
    if mode not in MODES:
        return f"Doom's modes are {', '.join(MODES)}."
    if mode == "drive" and not settings().get("allow_drive"):
        return ("Drive mode uses your real mouse and keyboard. Turn on \"Allow Drive mode\" in "
                "Settings → Doom first.")
    return None


# ── one run ──────────────────────────────────────────────────────────────────

@dataclass
class Run:
    session_id: str
    mode: str = "background"
    started: float = field(default_factory=time.monotonic)
    steps: int = 0
    warned: set = field(default_factory=set)     # "50", "80": the notices already given
    stopped: str = ""                             # why the budget stopped it
    last_batch: list = field(default_factory=list)
    handle: int = 0                               # the window of the last look
    gate: Optional["Provisional"] = None          # 26.8: started early from partial speech
    selected_all: int = 0                         # 26.14: Ctrl+A just ran in this window (-1: hosted, unknown)
    last_fail: str = ""                           # 26.14: the last batch that failed, and how many
    fail_repeats: int = 0                         # times in a row the same one failed


_runs: dict[str, Run] = {}
_lock = threading.Lock()
_last_batch: dict = {"actions": [], "mode": "background", "instant": False}   # for the instant command "again"


class Provisional:
    """26.8: an ask started from stable partial speech, before the user finished talking. The
    model may look and plan, but nothing on the screen happens until the final words match
    (:func:`confirm`); if they differ the run is stopped (:func:`cancel`) and the final ask runs."""

    def __init__(self):
        self.event = threading.Event()
        self.state = ""                               # "" waiting | "confirmed" | "cancelled"

    def wait(self, timeout: float = CONFIRM_WAIT_S, should_cancel=None) -> bool:
        end = time.monotonic() + timeout
        while not self.event.wait(0.05):
            if should_cancel is not None and should_cancel():
                self.state = self.state or "cancelled"
                return False
            if time.monotonic() >= end:
                self.state = self.state or "cancelled"
                return False
        return self.state == "confirmed"


_gates: dict[str, Provisional] = {}


def hold_until_confirmed(session_id: str) -> Provisional:
    """Mark a Doom session's next run as provisional (called before the turn starts)."""
    with _lock:
        gate = _gates.get(session_id) or Provisional()
        _gates[session_id] = gate
        while len(_gates) > 50:
            _gates.pop(next(iter(_gates)))
    return gate


def _settle(session_id: str, state: str) -> bool:
    with _lock:
        gate = _gates.get(session_id)
    if gate is None or gate.state:
        return False
    gate.state = state
    gate.event.set()
    return True


def confirm(session_id: str) -> bool:
    """The final words matched the early ask: let it act."""
    return _settle(session_id, "confirmed")


def cancel(session_id: str) -> bool:
    """The early ask is void (the words changed, or Stop): it never acts."""
    return _settle(session_id, "cancelled")


def wait_to_act(run: Optional["Run"]) -> str:
    """Before an action: "" to go on, or why not (the early ask was dropped)."""
    if run is None or run.gate is None or run.gate.state == "confirmed":
        return ""
    from namma_agent.core.interactive import get_current_cancel
    if run.gate.wait(should_cancel=get_current_cancel()):
        return ""
    return ("The user's words changed or they stopped before you acted, so this ask was dropped. "
            "Don't act; stop now.")


def begin(session_id: str, mode: Optional[str] = None) -> Run:
    """A turn starts in a Doom session: a fresh budget (each ask is its own run)."""
    with _lock:
        run = Run(session_id=session_id, mode=mode if mode in MODES else settings()["mode"],
                  gate=_gates.get(session_id))
        _runs[session_id] = run
        while len(_runs) > 50:
            _runs.pop(next(iter(_runs)))
    return run


def run_for(session_id: Optional[str]) -> Optional[Run]:
    if not session_id:
        return None
    with _lock:
        return _runs.get(session_id)


def current() -> Optional[Run]:
    """The Doom run of the turn this thread is serving (None outside a Doom session)."""
    from namma_agent.core.interactive import get_current_session
    return run_for(get_current_session())


def remember_batch(actions: list, mode: str, instant: bool = False) -> None:
    _last_batch.update(actions=list(actions), mode=mode, instant=instant)


def last_batch() -> dict:
    return dict(_last_batch)


def session_mode(db, session_id: str) -> Optional[str]:
    """The mode stored on a Doom session (None for any other session)."""
    try:
        sess = db.get_session(session_id) or {}
    except Exception:  # noqa: BLE001
        return None
    if (sess.get("kind") or "") != KIND:
        return None
    meta = sess.get("meta")
    if isinstance(meta, str):
        import json
        try:
            meta = json.loads(meta)
        except ValueError:
            meta = {}
    mode = (meta or {}).get("mode")
    return mode if mode in MODES else settings()["mode"]


def new_session(db, mode: Optional[str] = None) -> str:
    sid = db.create_session_in(kind=KIND)
    db.set_session_meta(sid, {"mode": mode if mode in MODES else settings()["mode"]})
    return sid


# ── budgets ──────────────────────────────────────────────────────────────────

def _cost_inr() -> float:
    try:
        from namma_agent.core.usage import current_ledger
        led = current_ledger()
        usd = (led.summary().get("cost") if led else None) or 0.0
    except Exception:  # noqa: BLE001
        usd = 0.0
    rate = float(settings().get("_inr_per_usd") or 0) or FALLBACK_INR_PER_USD
    return float(usd) * rate


def budget(run: Run) -> dict:
    """How much of each budget the run has used (0–1) and the largest share."""
    s = settings()
    parts = {
        "steps": run.steps / max(1, int(s["max_steps"])),
        "minutes": (time.monotonic() - run.started) / 60.0 / max(0.1, float(s["max_minutes"])),
        "cost": _cost_inr() / max(0.01, float(s["max_cost_inr"])) if float(s["max_cost_inr"] or 0) > 0 else 0.0,
    }
    worst = max(parts, key=lambda k: parts[k])
    return {"parts": parts, "worst": worst, "share": parts[worst]}


_WHAT = {"steps": "actions", "minutes": "time", "cost": "₹ budget"}


def check_budget(run: Run) -> tuple[str, str]:
    """Before an action: ("ok"|"notice"|"ask"|"over", text for the model and panel).

    ``ask`` pauses the run (the panel's Resume carries on); ``over`` refuses further actions."""
    if run.stopped:
        return "over", run.stopped
    b = budget(run)
    share, what = b["share"], _WHAT[b["worst"]]
    if share >= 1.0:
        run.stopped = (f"This run used its whole {what} (Settings → Doom). Stop acting now and tell "
                       "the user what you did and what's left.")
        return "over", run.stopped
    if share >= 0.8 and "80" not in run.warned:
        run.warned.add("80")
        return "ask", f"This run has used 80% of its {what}."
    if share >= 0.5 and "50" not in run.warned:
        run.warned.add("50")
        return "notice", f"This run has used half of its {what}."
    return "ok", ""


# ── the prompt ───────────────────────────────────────────────────────────────

_MODE_LINES = {
    "guide": ("MODE: Guide. You never act on the screen. Look (doom_look), then show the user "
              "where to click or what to do with doom_do's point steps (ink) and explain in "
              "words. Any other step is refused."),
    "background": ("MODE: Background. Act only through the apps' own controls: doom_do with "
                   "mark=N for click, type (sets the field's text), scroll, toggle-like clicks, "
                   "and open. The real mouse and keyboard are off, so the user can keep working: "
                   "x,y points, press, drag, move, hold and release are refused. If something "
                   "needs a real click or key, say so and suggest Drive mode."),
    "drive": ("MODE: Drive. You use the real mouse and keyboard on the user's screen. Prefer "
              "marks (mark=N) over x,y. The user can take over at any moment: their mouse or "
              "keys pause you, Esc twice stops you."),
}


def prompt_block(mode: str, name: str = "") -> str:
    from namma_agent.core.persona import DOOM_PROMPT
    text = DOOM_PROMPT.replace("{name}", name or "the assistant")
    return text + "\n" + _MODE_LINES.get(mode, _MODE_LINES["background"])


# ── starting a turn ──────────────────────────────────────────────────────────

NO_VISION = ("This model can't see images, so it can't see your screen. Pick a model that can see "
             "images in Settings → Doom.")
CANT_SEE = ("This model can't see the screen well enough: it missed a button in Doom's test "
            "picture. Pick another model in Settings → Doom.")


def check_start(provider, tell=None) -> str:
    """"" when ``provider`` may run Doom; otherwise why not. The first run with a model checks it
    once against a synthetic picture (core/doom_grid.py) and remembers the answer."""
    from namma_agent.core import doom_grid
    grid = doom_grid.known(provider)
    if grid is None:
        if tell:
            try:
                tell("Checking once that this model can see the screen…")
            except Exception:  # noqa: BLE001
                pass
        grid = doom_grid.learn(provider).get("grid")
    if grid == "no_vision":
        return NO_VISION
    if grid == "fail":
        return CANT_SEE
    return ""


def _result(db, text: str, session_id: str, reply: str, meta: dict):
    """Save a turn that needed no agent loop (an instant command, a refusal) and answer it."""
    from namma_agent.core.agent import AgentResult
    user_id = assistant_id = None
    try:
        user_id = db.add_turn(session_id, "user", text)
        assistant_id = db.add_turn(session_id, "assistant", reply, meta={"doom": meta})
    except Exception as exc:  # noqa: BLE001
        logger.warning("[doom] couldn't save the turn: %s", exc)
    return AgentResult(content=reply, session_id=session_id, exit_reason=meta.get("exit", "completed"),
                       user_turn_id=user_id, assistant_turn_id=assistant_id)


def before_turn(db, text: str, session_id: str, provider, emit=None):
    """Called by the service before a turn in any session. None = run the agent loop as usual;
    otherwise the turn's whole answer (an instant command ran, or the model can't run Doom)."""
    mode = session_mode(db, session_id) if session_id else None
    if mode is None:
        return None
    from namma_agent.core import doom_instant
    cmd = doom_instant.parse(text)
    if cmd is not None:
        with _lock:
            gate = _gates.get(session_id)
        if gate is not None and gate.state != "confirmed" and not gate.wait():
            return _result(db, text, session_id, "Dropped: you said something else.",
                           {"instant": True, "ok": False, "exit": "cancelled"})
        out = doom_instant.run(cmd, mode)
        reply = out.get("say") if out.get("ok") else (out.get("error") or "That didn't work.")
        return _result(db, text, session_id, reply,
                       {"instant": True, "ok": bool(out.get("ok")), "ms": out.get("ms"),
                        "exit": "completed" if out.get("ok") else "error"})
    why = mode_allowed(mode)
    if not why:
        from namma_agent.core import doom_safety
        why = doom_safety.fullscreen_refused()     # 26.13: an exclusive full-screen game is in front
    if not why:
        dest = screen_dest(provider)
        if not has_consent(dest["key"]):
            # 26.10: the first Doom run per provider asks once before any picture goes there.
            from namma_agent.config import assistant_name
            why = consent_text(assistant_name(), dest["label"])
            if emit:
                emit("doom_consent", {"session_id": session_id, "provider": dest["key"], "label": dest["label"],
                                      "text": why})
            return _result(db, text, session_id, why, {"refused": True, "consent": dest["key"], "exit": "refused"})
    if not why:
        why = check_start(provider, (lambda t: emit("doom_notice", {"session_id": session_id, "text": t}))
                          if emit else None)
    if why:
        return _result(db, text, session_id, why, {"refused": True, "exit": "refused"})
    begin(session_id, mode)
    return None


# ── 26.10: where the pictures go ─────────────────────────────────────────────
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0")


def only_one(provider):
    """A Doom turn talks to one provider: a legacy fallback chain's first link only, so pictures
    of the screen never move on to a provider the user didn't pick."""
    return getattr(provider, "active", None) or provider if getattr(provider, "name", "") == "chain" else provider


def screen_dest(provider) -> dict:
    """{key, label, local} for where Doom's pictures go: "local" ("this PC") for a model on this
    computer (Ollama, LM Studio…), else the provider (and host, for an OpenAI-compatible one)."""
    from urllib.parse import urlparse
    p = only_one(provider)
    name = str(getattr(p, "name", "") or "")
    base = str(getattr(p, "base_url", "") or "")
    host = (urlparse(base).hostname or "").lower() if base else ""
    if host and (host in _LOCAL_HOSTS or host.endswith(".localhost")):
        return {"key": "local", "label": "this PC", "local": True}
    label = name
    try:
        from namma_agent.core.providers.catalog import CATALOG, get_entry
        entry = None
        if host:
            entry = next((e for e in CATALOG if e.get("base_url") and
                          (urlparse(e["base_url"]).hostname or "").lower() == host), None)
        if entry is None and not (host and name in ("openai_compat", "cloud_compat")):
            entry = get_entry(name)
        label = (entry or {}).get("label") or host or name
    except Exception:  # noqa: BLE001
        label = host or name
    key = f"{name}@{host}" if host and name in ("openai_compat", "cloud_compat") else name
    return {"key": key or "unknown", "label": label or "the model's provider", "local": False}


def has_consent(key: str) -> bool:
    return key == "local" or key in (settings().get("consent") or {})


def consent_text(name: str, label: str) -> str:
    return (f"{name} will send pictures of your screen to {label} while Doom works, so the model "
            "can see what it's doing. Nothing is saved: the pictures stay in memory and are dropped "
            "when each run ends. Allow it once for this provider to go on.")


def give_consent(key: str) -> dict:
    from datetime import date

    from namma_agent.config import update_config
    key = str(key or "").strip()[:200]
    if not key:
        raise ValueError("provider is required")
    if key != "local":
        update_config({"doom": {"consent": {key: date.today().isoformat()}}})
    _cfg_cache["at"] = 0.0
    return settings(fresh=True)


def forget_consent(key: str) -> dict:
    """Settings → Privacy's "Forget": the next run with this provider asks again."""
    from namma_agent.config import update_config
    cur = dict(settings(fresh=True).get("consent") or {})
    cur.pop(str(key or ""), None)
    update_config({"doom": {"consent": None}})
    if cur:
        update_config({"doom": {"consent": cur}})
    _cfg_cache["at"] = 0.0
    return settings(fresh=True)


def end(session_id: Optional[str]) -> bool:
    """The run is over (its turn ended): drop every picture, look and mark from RAM, and the run.
    True when a run ended."""
    with _lock:
        run = _runs.pop(session_id, None) if session_id else None   # (an early-start gate stays: it may be the next ask's)
    if run is None:
        return False
    try:
        from namma_agent.core import hands_bridge
        b = hands_bridge.active()
        if b is not None and b.connected:      # 26.11: the linked PC drops its pictures too
            b.control("end", session_id=session_id)
    except Exception:  # noqa: BLE001
        pass
    try:
        from namma_agent.core import screen_feed
        screen_feed.clear()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[doom] couldn't drop the pictures: %s", exc)
    return True


# ── 26.9: the countdown pill ─────────────────────────────────────────────────
# Close/quit chords (Alt+F4, Ctrl+W, Ctrl+Q…) and steps "Allow for this chat" already covers run
# after a 3-second countdown the panel shows with Cancel / Now. Risky steps never use it: they
# always ask (Allow / Cancel) and never run on a timer.

@dataclass
class Countdown:
    id: str
    session_id: str
    text: str
    event: threading.Event = field(default_factory=threading.Event)
    answer: str = ""          # "cancel" | "now"


_countdowns: dict = {}
_cd_seq = [0]


def countdown(text: str, sid: Optional[str] = None, seconds: float = COUNTDOWN_S,
              should_cancel=None) -> bool:
    """Show the pill and wait. True: go (the time ran out, or Now); False: Cancel or the run stopped."""
    from namma_agent.core.interactive import emit_event, get_current_cancel, get_current_session
    sid = sid or get_current_session() or ""
    should_cancel = should_cancel or get_current_cancel() or (lambda: False)
    with _lock:
        _cd_seq[0] += 1
        cd = Countdown(id=f"cd{_cd_seq[0]}", session_id=sid, text=text)
        _countdowns[cd.id] = cd
    emit_event("doom_countdown", {"session_id": sid, "id": cd.id, "text": text, "seconds": seconds})
    deadline = time.monotonic() + seconds
    try:
        while time.monotonic() < deadline:
            if cd.event.wait(timeout=min(0.1, max(0.0, deadline - time.monotonic()))):
                break
            try:
                if should_cancel():
                    cd.answer = "cancel"
                    break
            except Exception:  # noqa: BLE001
                pass
        return cd.answer != "cancel"
    finally:
        with _lock:
            _countdowns.pop(cd.id, None)
        emit_event("doom_countdown_done", {"session_id": sid, "id": cd.id, "answer": cd.answer or "ran"})


def answer_countdown(cid: str, answer: str) -> bool:
    """The panel's Cancel / Now. False when that countdown is already over."""
    if answer not in ("cancel", "now"):
        return False
    with _lock:
        cd = _countdowns.get(str(cid))
    if cd is None:
        return False
    cd.answer = answer
    cd.event.set()
    return True


# ── 26.9: the audit trail ────────────────────────────────────────────────────
_audit_sink: list = [None]


def set_audit_sink(fn) -> None:
    """``fn(session_id, record: dict, summary: str, ok: bool)``: the service writes it to memory.audit."""
    _audit_sink[0] = fn


def audit(record: dict, summary: str, ok: bool) -> None:
    """One Doom action: app, element, action and the frame's hash (never the picture)."""
    fn = _audit_sink[0]
    if fn is None:
        return
    from namma_agent.core.interactive import get_current_session
    try:
        fn(get_current_session(), record, summary, ok)
    except Exception as exc:  # noqa: BLE001 — the action already happened; never fail it here
        logger.warning("[doom] audit failed: %s", exc)
