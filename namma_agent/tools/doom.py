"""Phase 26.7: Doom's tools — look, do a batch, note, done.

* ``doom_look``: the screen now with numbered marks on the window's controls (26.4's look);
  ``zoom`` returns part of it at full detail.
* ``doom_do``: up to 8 steps in one call (click #N or x,y, double, right, move, drag, scroll,
  type, press, hold, release, open, wait, point). It stops at the first failure and **before** a
  risky step (send, delete, pay, close…), which must come alone in its own call: that call asks
  the user (``destructive_if``). It answers with one settled look and says plainly when nothing
  changed, so the model never assumes a step worked.
* ``doom_note``: one line for the panel. ``doom_done``: the run's one-sentence summary.

The run's mode limits every step (core/doom.py): Guide only points; Background acts only
through UI Automation (no ``SendInput``); Drive uses the real mouse and keyboard.
"""
from __future__ import annotations

from typing import Optional

from namma_agent.core import desktop_screen as ds
from namma_agent.core import doom, screen_feed
from namma_agent.core.tools import ToolRegistry, ToolResult

MAX_STEPS = 8
VERBS = ("click", "double", "right", "move", "drag", "scroll", "type", "press", "hold", "release",
         "open", "wait", "point")
#: What each mode may do (Background: through UI Automation only; points need a mark).
ALLOWED = {
    "guide": {"point", "wait"},
    "background": {"click", "type", "scroll", "open", "wait", "point"},
    "drive": set(VERBS),
}
REAL_INPUT = {"double", "right", "move", "drag", "press", "hold", "release"}
WAIT_MAX_MS = 5000


class StepError(RuntimeError):
    pass


def _tdc():
    from namma_agent.tools import desktop_control as tdc
    return tdc


def _mode() -> str:
    run = doom.current()
    return run.mode if run else doom.settings()["mode"]


# ── 26.11: a hosted brain acts through the linked PC's hands ─────────────────

def _hands():
    """The hands bridge when a desktop is linked to this server (and this isn't the desktop)."""
    from namma_agent.core import hands_bridge
    b = hands_bridge.active()
    return b if b is not None and b.connected else None


def _mark_app(m: dict) -> str:
    """The app a mark belongs to: the hands name it (26.11); here, ask Windows."""
    if m.get("remote"):
        return str(m.get("app") or "")
    try:
        return _tdc()._seen(m.get("handle"))[1]
    except Exception:  # noqa: BLE001
        return ""


def _front_title() -> str:
    """The title of the window in front (26.14: does it name a file Doom would save over?)."""
    b = _hands()
    if b is not None:
        return str(getattr(b, "front_title", "") or "")
    try:
        return _tdc()._seen(ds.user_window())[0]
    except Exception:  # noqa: BLE001
        return ""


_UNNAMED = ("untitled", "new ", "*untitled")


def names_a_file(title: str) -> str:
    """The file a window's title names ("Sripa FB.txt - Notepad" → "Sripa FB.txt"); "" for an
    unsaved one ("Untitled - Notepad") or a window that isn't a document."""
    t = str(title or "").strip().lstrip("*•● ").strip()
    if " - " not in t and " — " not in t:
        return ""
    stem = t.replace(" — ", " - ").rsplit(" - ", 1)[0].strip().lstrip("*").strip()
    if not stem or stem.lower().startswith(_UNNAMED):
        return ""
    ext = stem.rsplit(".", 1)[-1] if "." in stem else ""
    return stem if 1 <= len(ext) <= 5 and ext.isalnum() else ""


def _norm_key(key) -> str:
    return str(key or "").lower().replace(" ", "").replace("control", "ctrl")


def _replaces_all(step: dict, prev: Optional[dict]) -> bool:
    """26.14: typing or deleting right after Ctrl+A replaces everything in the document."""
    do = str(step.get("do") or "")
    if not (do == "type" or (do == "press" and _norm_key(step.get("key")) in ("delete", "del", "backspace"))):
        return False
    if isinstance(prev, dict):
        return str(prev.get("do") or "") == "press" and _norm_key(prev.get("key")) == "ctrl+a"
    run = doom.current()
    if run is None or not run.selected_all:
        return False
    if run.selected_all == -1:
        return True
    try:
        return run.selected_all == ds.user_window()
    except Exception:  # noqa: BLE001
        return True


def _saves_over(step: dict, m: Optional[dict]) -> str:
    """26.14: Ctrl+S or a Save click in a window whose title names a file: it overwrites that file."""
    do = str(step.get("do") or "")
    save = (do == "press" and _norm_key(step.get("key")) == "ctrl+s") or \
           (do == "click" and m is not None and str(m.get("name") or "").strip().lower() == "save")
    return names_a_file(_front_title()) if save else ""


def _note_select_all(run, step: dict) -> None:
    """Remember a Ctrl+A (the next typing or Delete replaces everything); anything else forgets it."""
    do = str(step.get("do") or "")
    if do == "press" and _norm_key(step.get("key")) == "ctrl+a":
        try:
            run.selected_all = ds.user_window() or -1
        except Exception:  # noqa: BLE001
            run.selected_all = -1
    elif do not in ("wait", "point", "move", "scroll"):
        run.selected_all = 0


def _front_app() -> str:
    """The app in front (keys and text go there)."""
    b = _hands()
    if b is not None:
        return b.front_app
    try:
        return _tdc()._seen(ds.user_window())[1]
    except Exception:  # noqa: BLE001
        return ""


def _remote(name: str, args: dict) -> ToolResult:
    """Run ``look`` / ``do`` on the linked hands. Their events reach this turn's panel; their
    picture is kept in RAM here like a local look; their marks let the gate judge the next step."""
    from namma_agent.core import hands_bridge
    from namma_agent.core.interactive import get_current_cancel, get_current_session, get_event_sink
    b = _hands()
    if b is None:
        return ToolResult(ok=False, content="", error="The desktop app isn't linked to this server right now.")
    sid = get_current_session() or ""
    sink = get_event_sink()
    cancel = get_current_cancel()
    audit_sink = doom._audit_sink[0]

    def on_event(msg: dict) -> None:
        kind = msg.get("kind")
        if kind == "emit" and sink is not None and isinstance(msg.get("payload"), dict):
            sink(str(msg.get("event") or "doom_notice"), {**msg["payload"], "session_id": sid})
        elif kind == "audit" and audit_sink is not None and isinstance(msg.get("record"), dict):
            audit_sink(sid, msg["record"], str(msg.get("summary") or "")[:300], bool(msg.get("ok")))

    run = doom.current()
    note = ""
    if name == "do" and run is not None:
        # The model's spend is counted here, not on the hands: the budget is checked before acting.
        state, why = doom.check_budget(run)
        if state in ("over", "ask"):
            if state == "ask":
                _tell(why)
            return ToolResult(ok=False, content="", error=why + ("" if state == "over" else
                              " Ask the user whether to carry on before doing more."))
        if state == "notice":
            note = f"({why})\n"
            _tell(why)
    try:
        reply = b.call(name, args, mode=_mode(), session_id=sid, on_event=on_event,
                       should_cancel=cancel if callable(cancel) else None, settings=doom.shared_settings())
    except hands_bridge.HandsError as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    marks = hands_bridge.clean_marks(reply.get("marks"))
    jpeg = hands_bridge.picture(reply)
    ref = screen_feed.adopt(jpeg, marks) if (jpeg or marks) else ""
    if run is not None and reply.get("handle"):
        run.handle = int(reply.get("handle") or 0)
        if name == "do":
            run.steps += int(reply.get("done") or 0)
            for s in (args.get("steps") or [])[:int(reply.get("done") or 0)]:
                if isinstance(s, dict):                 # 26.14: the brain's gate needs to know about Ctrl+A
                    _note_select_all(run, s)
            if run.selected_all:
                run.selected_all = -1
    content = note + str(reply.get("content") or "")
    error = str(reply.get("error") or "")
    data = {"look": ref, "handle": int(reply.get("handle") or 0)} if ref else None
    if reply.get("ok"):
        return ToolResult(ok=True, content=content or "Done.", data=data, error=error)
    if ref:
        return ToolResult(ok=False, content=content, data=data, error=error or content)
    return ToolResult(ok=False, content=content, error=error or content or "The desktop couldn't do that.")


# ── looking ──────────────────────────────────────────────────────────────────

def _look_tool(args: dict) -> ToolResult:
    if _hands() is not None:                      # 26.11: a hosted brain looks through the linked PC
        return _remote("look", args)
    if args.get("zoom"):
        return _zoom(args.get("zoom"))
    from namma_agent.core import doom_safety
    full = doom_safety.fullscreen_refused()       # 26.13: nothing to see or do over a game
    if full:
        return ToolResult(ok=False, content="", error=full)
    res = _tdc()._look({"handle": args.get("handle")})
    if res.ok and isinstance(res.data, dict):
        run = doom.current()
        if run is not None:
            run.handle = int(res.data.get("handle") or 0)
    from namma_agent.core import doom_safety
    secure = doom_safety.secure_prompt()          # 26.9: never the model's to answer
    if secure and res.ok:
        res = ToolResult(ok=True, data=res.data, content=(
            f"{doom_safety.hand_off(secure)} Don't act and don't guess what it says: tell the user, "
            "and wait.\n\n" + res.content))
    return res


def _zoom(region) -> ToolResult:
    """Part of the screen at full detail: [x, y, w, h] in the last look's picture."""
    try:
        x, y, w, h = (float(v) for v in region)
    except (TypeError, ValueError):
        return ToolResult(ok=False, content="", error="zoom is [x, y, width, height] in the last look's picture")
    frame = screen_feed.latest()
    if frame is None:
        return ToolResult(ok=False, content="", error="Look first (doom_look); zoom is in that picture.")
    x0, y0 = frame.to_screen(x, y)
    x1, y1 = frame.to_screen(x + w, y + h)
    from namma_agent.core import doom_safety
    if doom_safety.private_on():                  # 26.9: only the target window leaves the PC
        run = doom.current()
        rect = ds.window_rect(run.handle) if run and run.handle else None
        box = doom_safety.clip_to((x0, y0, x1, y1), rect)
        if box is None:
            return ToolResult(ok=False, content="", error="Private mode: you can only zoom into the window "
                              "you're working in.")
        x0, y0, x1, y1 = box
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab(bbox=(x0, y0, max(x1, x0 + 8), max(y1, y0 + 8)), all_screens=True)
    except Exception as exc:  # noqa: BLE001
        return ToolResult(ok=False, content="", error=f"Couldn't zoom: {exc}")
    jpeg, _scale, pw, ph = screen_feed.encode(img, max_edge=1366)
    ref = screen_feed.keep_picture(jpeg)
    return ToolResult(ok=True, content=(f"Zoomed in on [{x:g}, {y:g}, {w:g}, {h:g}] ({pw}x{ph}). Only to "
                                        "look at: points for doom_do are still in the last look's picture."),
                      data={"look": ref, "width": pw, "height": ph})


# ── one step ─────────────────────────────────────────────────────────────────

def _target(step: dict, run: Optional[doom.Run]) -> dict:
    """Where a step acts: {handle, at (screen px), mark (dict) | None, picture (x, y)}."""
    if step.get("mark") not in (None, "", 0):
        m = screen_feed.mark(step["mark"])
        if not m:
            raise StepError(f"#{str(step['mark']).lstrip('#')} isn't a mark from your last look. Look again.")
        return {"handle": int(m["handle"]), "at": tuple(m["center"]), "mark": m}
    if step.get("x") is not None and step.get("y") is not None:
        handle = int((run.handle if run else 0) or step.get("handle") or 0)
        frame = screen_feed.latest()
        if not handle or frame is None:
            raise StepError("Look first (doom_look): x and y are in that picture.")
        from namma_agent.core import doom_grid
        from namma_agent.core.interactive import get_current_provider
        grid = doom_grid.grid_for(get_current_provider())
        px, py = doom_grid.place(float(step["x"]), float(step["y"]), grid, frame.width, frame.height)
        try:
            at = ds.to_screen(handle, px, py)
        except ds.ScreenError as exc:
            raise StepError(str(exc)) from exc
        return {"handle": handle, "at": at, "mark": None, "picture": (px, py)}
    return {"handle": int((run.handle if run else 0) or 0), "at": None, "mark": None}


def describe_step(step: dict) -> str:
    do = str(step.get("do") or "")
    where = f" #{step['mark']}" if step.get("mark") not in (None, "", 0) else (
        f" ({step.get('x')}, {step.get('y')})" if step.get("x") is not None else "")
    m = screen_feed.mark(step["mark"]) if step.get("mark") not in (None, "", 0) else None
    name = f' "{m["name"]}"' if m and m.get("name") else ""
    tail = ""
    if do == "type" and step.get("text"):
        t = str(step["text"])
        tail = f": {t[:40]!r}" + ("…" if len(t) > 40 else "")
    elif do in ("press", "hold", "release") and step.get("key"):
        tail = f" {step['key']}"
    elif do == "open":
        tail = f" {step.get('app')}"
    elif do == "wait":
        tail = f" {step.get('ms', 500)} ms"
    return f"{do}{where}{name}{tail}"


def step_class(step: dict, prev: Optional[dict] = None) -> str:
    """26.9: "ask" — a send, delete, payment, purchase, post, share, submit, sign-out, uninstall,
    or Enter / a new line in a messaging app (judged by the target's name, the step's label, the
    text and the key): the user is asked, Allow / Cancel, never on a timer. "countdown" — a
    close/quit chord (Alt+F4, Ctrl+W, Ctrl+Q, Ctrl+Shift+W, Win+R): it runs after a 3-second pill
    the user can cancel. "" — anything else.

    26.14 (found live: Notepad reopened the user's file, and Ctrl+A, typing and Ctrl+S overwrote it)
    also asks before replacing all of a document's text (typing or Delete right after Ctrl+A; ``prev``
    is the step before in the batch) and before saving over a named file."""
    tdc = _tdc()
    do = str(step.get("do") or "")
    if do in ("wait", "point", "move", "scroll"):
        return ""
    if do == "open":
        return "ask" if tdc.RISKY.search(str(step.get("app") or "")) else ""
    m = screen_feed.mark(step["mark"]) if step.get("mark") not in (None, "", 0) else None
    if _replaces_all(step, prev) or _saves_over(step, m):
        return "ask"
    app = ""
    if m:
        app = _mark_app(m)
    elif do in ("press", "type"):
        app = _front_app()                     # keys and text go to the window in front
    action = {"double": "click", "right": "click"}.get(do, do)
    key = str(step.get("key") or "")
    words = [str((m or {}).get("name") or ""), str(step.get("label") or ""), str(step.get("text") or ""), key]
    if tdc._risky(app, action, *words):        # without key=: the words and the messaging rule
        return "ask"
    if action in ("press", "hold") and key and tdc._key_asks(key):
        return "countdown"
    return ""


def risky(step: dict) -> bool:
    """A step the user must approve (Allow / Cancel): :func:`step_class` is "ask"."""
    return step_class(step) == "ask"


def _check_app(handle: int) -> None:
    if not handle:
        return
    tdc = _tdc()
    title, app = tdc._seen(handle)
    from namma_agent.core import doom_safety
    secure = doom_safety.classify_prompt(app, title)
    if secure:
        raise StepError(doom_safety.hand_off(secure))
    why = tdc._app_rule(app, title)
    # Doom may use the user's own browser (the owner's decision, 26.0); password managers,
    # terminals and this app itself stay off limits.
    if why and (app or "").lower().strip() not in tdc.BROWSERS:
        raise StepError(why)
    why = doom.app_refused(app)                 # 26.9: the user's blocked / only-these lists
    if why:
        raise StepError(why)


def _do_step(step: dict, mode: str, run: Optional[doom.Run]) -> str:
    """Run one step; returns what happened in a few words. Raises StepError."""
    do = str(step.get("do") or "")
    if do not in VERBS:
        raise StepError(f"unknown step {do!r}: use one of {', '.join(VERBS)}")
    if do not in ALLOWED[mode]:
        if mode == "guide":
            raise StepError("Guide mode never acts: point it out (do: point) and tell the user.")
        raise StepError(f"{do} needs the real mouse or keyboard, which Background mode doesn't use. "
                        "Say so and suggest Drive mode, or do it through a mark.")
    if do == "wait":
        ds.sleep_unless_stopped(min(WAIT_MAX_MS, max(0, int(step.get("ms") or 500))) / 1000)
        return f"waited {int(step.get('ms') or 500)} ms"
    if do == "open":
        why = doom.app_refused(str(step.get("app") or ""))
        if why:
            raise StepError(why)
        from namma_agent.tools.apps import _open_app
        res = _open_app({"target": str(step.get("app") or "")})
        if not res.ok:
            raise StepError(res.error or "couldn't open it")
        return res.content or f"opened {step.get('app')}"

    if mode == "background" and do != "point" and step.get("mark") in (None, "", 0):
        raise StepError(f"In Background mode {do} needs a mark (mark=N): x, y would need the real mouse.")
    tgt = _target(step, run)
    if do == "point":
        if tgt["at"] is None:
            raise StepError("point needs mark=N or x, y")
        from namma_agent.core import doom_layer
        kind = str(step.get("kind") or "pointer")
        if kind not in doom_layer.INK_KINDS:
            kind = "pointer"
        doom_layer.ink(kind, tgt["at"][0], tgt["at"][1], text=str(step.get("label") or step.get("text") or ""))
        return "pointed it out"
    _check_app(tgt["handle"])
    m = tgt["mark"]
    if do == "type" and m and m.get("password"):
        raise StepError("That's a password field: Doom never types into one. Sign-ins go through the vault.")

    if mode == "background":
        # UI Automation only: a mark, its own pattern; never SendInput.
        if not m:
            raise StepError(f"In Background mode {do} needs a mark (mark=N): x, y would need the real mouse.")
        from namma_agent.core import desktop_control as dc
        ds.check_in_charge_quiet(acting=True)
        ds.driving()
        action = {"click": "click", "type": "set_value", "scroll": "scroll"}[do]
        text = str(step.get("text") or "")
        if do == "scroll":
            amount = int(step.get("amount") or 3)
            text = ("left" if amount < 0 else "right") if step.get("horizontal") else ("up" if amount < 0 else "down")
        if do == "type":
            ds._no_secrets(text)
        try:
            out = dc.act(int(m["handle"]), str(m["path"]), str(m["role"]), str(m["name"]), action, text, "")
        except (dc.DesktopControlError, ds.ScreenError, ValueError) as exc:
            raise StepError(str(exc)) from exc
        if out.get("need_point"):
            raise StepError(f'#{m["n"]} has no accessibility action for {do}: it needs a real click, '
                            "which Background mode doesn't use. Suggest Drive mode.")
        return str(out.get("done") or do)

    # Drive: the real mouse and keyboard.
    handle = tgt["handle"] or ds.user_window()
    at = tgt["at"]
    point_action = {"click": "click", "double": "double_click", "right": "right_click", "move": "move",
                    "drag": "drag", "scroll": "scroll", "type": "type", "press": "press",
                    "hold": "hold", "release": "release"}[do]
    if do in ("hold", "release", "press") and at is None:
        at = (0, 0) if do != "press" else ds.cursor() or (0, 0)
    if do == "type" and at is None:
        at = None                                   # type into what has focus
    elif at is None:
        raise StepError(f"{do} needs mark=N or x, y")
    to = None
    if do == "drag":
        dest = step.get("to") or {}
        dt = _target(dest if isinstance(dest, dict) else {}, run)
        if dt["at"] is None:
            raise StepError("drag needs to: {mark: N} or {x, y}")
        frame = screen_feed.latest()
        to = list(frame.to_picture(*dt["at"])) if frame else None
    if do == "type" and at is None:
        from namma_agent.core import win_input as wi
        text = str(step.get("text") or "")
        ds._no_secrets(text)
        from namma_agent.core import doom_safety
        why = doom_safety.front_refused()
        if why:
            raise StepError(why)
        if doom_safety.focused_password():
            raise StepError("That's a password field: Doom never types into one. Sign-ins go through the vault.")
        ds.check_in_charge()
        ds.driving()
        try:
            wi.check_uipi(wi.foreground())
            n = wi.type_text(text, target_root=wi.foreground())
        except wi.Interrupted as exc:
            ds.interrupted(str(exc))
            raise StepError(str(exc)) from exc
        except wi.InputError as exc:
            raise StepError(str(exc)) from exc
        return f"typed {n} characters"
    try:
        out = ds.point(handle, 0, 0, point_action, str(step.get("text") or ""), str(step.get("key") or ""),
                       int(step.get("amount") or 3), to, label=str((m or {}).get("name") or step.get("label") or ""),
                       at=tuple(at))
    except (ds.ScreenError, ValueError, TypeError) as exc:
        raise StepError(str(exc)) from exc
    line = str(out.get("done") or do)
    rb = str(out.get("readback") or "")
    if rb.startswith("mismatch"):
        line += " — but the field shows " + rb.split(":", 1)[1].strip()
    return line


# ── the batch ────────────────────────────────────────────────────────────────

def _focused() -> str:
    from namma_agent.core import desktop_control as dc
    try:
        out = dc._native("focused", limit=80) or {}
    except Exception:  # noqa: BLE001
        return ""
    n = out.get("node") or {}
    return f'{n.get("role", "")}|{n.get("name", "")}|{n.get("value", "")}' if n else ""


def _controls() -> frozenset:
    """The last look's marked controls with their values and states: a field's text or a box's
    tick can change without moving the coarse thumbnail (seen live, 26.7)."""
    with screen_feed._cond:
        marks = list(screen_feed._marks.values())
    return frozenset((str(m.get("role")), str(m.get("name")), str(m.get("value")), str(m.get("state")))
                     for m in marks)


def run_batch(steps: list, mode: str, look_after: bool = True) -> dict:
    """Run up to :data:`MAX_STEPS` steps in order. Stops at the first failure and before a risky
    step that isn't the first. Returns {ok, lines, error, held, look (ToolResult|None)}."""
    run = doom.current()
    lines: list[str] = []
    focus_before = _focused() if look_after else ""
    controls_before = _controls() if look_after else frozenset()
    error, held = "", None
    done = 0
    for i, step in enumerate(steps[:MAX_STEPS]):
        if not isinstance(step, dict):
            error = f"step {i + 1} isn't an object"
            break
        kind = step_class(step, steps[i - 1] if i > 0 and isinstance(steps[i - 1], dict) else None)
        if i > 0 and kind:
            held = i
            break
        acting = str(step.get("do") or "") not in ("wait", "point")
        if acting:
            why = _secure_wait()
            if why:
                error = why
                break
        if kind == "countdown" and not doom.countdown(f"{describe_step(step)} in 3 s"):
            error = f"Cancelled: {describe_step(step)} didn't run (the user pressed Cancel)."
            break
        if run is not None:
            state, why = doom.check_budget(run)
            if state == "over":
                error = why
                break
            if state == "notice":
                lines.append(f"({why})")
                _tell(why)
            elif state == "ask":
                _tell(why + " Paused: press Resume to carry on.")
                ds.pause(why.rstrip(".").lower() + ": Resume to carry on")
                try:
                    ds.wait_if_paused()
                except ds.ScreenError as exc:
                    error = str(exc)
                    break
        record = _audit_record(step, mode) if acting else None
        try:
            line = _do_step(step, mode, run)
        except (StepError, ds.ScreenError) as exc:
            error = f"Step {i + 1} ({describe_step(step)}) failed: {exc}"
            if record:
                doom.audit(record, str(exc)[:300], False)
            break
        if record:
            doom.audit(record, line[:300], True)
        lines.append(f"{i + 1}. {describe_step(step)}: {line}")
        done += 1
        if run is not None:
            run.steps += 1
            _note_select_all(run, step)
    if done:
        doom.remember_batch(steps[:done], mode)
    out = {"ok": not error, "lines": lines, "error": error, "held": held, "done": done, "look": None}
    if look_after and done:
        look = _tdc()._look({"handle": (run.handle if run else 0) or 0})
        out["look"] = look
        if look.ok and isinstance(look.data, dict) and run is not None:
            run.handle = int(look.data.get("handle") or run.handle)
        if (look.ok and "nothing visible changed" in look.content and _focused() == focus_before
                and _controls() == controls_before):
            out["nothing"] = True
    return out


def _secure_wait() -> str:
    """26.9: a Windows security prompt is in front: pause and hand it to the user; once they
    resume, carry on if it's gone. Returns an error for the model, or ""."""
    from namma_agent.core import doom_safety
    what = doom_safety.secure_prompt()
    if not what:
        return ""
    msg = doom_safety.hand_off(what)
    _tell(msg)
    ds.pause(what.lower() + " is open: answer it, then Resume")
    try:
        ds.wait_if_paused()
    except ds.ScreenError as exc:
        return f"{msg} ({exc})"
    still = doom_safety.secure_prompt()
    return (doom_safety.hand_off(still) + " Doom stopped; tell the user.") if still else ""


def _audit_record(step: dict, mode: str) -> dict:
    """What memory.audit keeps for one action: app, element, action, the frame's hash (no picture)."""
    from namma_agent.core import doom_safety
    m = screen_feed.mark(step["mark"]) if step.get("mark") not in (None, "", 0) else None
    app = ""
    try:
        handle = int((m or {}).get("handle") or 0) or ds.user_window()
        _title, app = _tdc()._seen(handle)
    except Exception:  # noqa: BLE001
        pass
    if str(step.get("do")) == "open":
        app = str(step.get("app") or "")
    frame = screen_feed.peek_latest()
    element = f'{m.get("role", "")} "{m.get("name", "")}"'.strip() if m else str(step.get("label") or "")
    return {"app": app, "element": element[:120], "action": describe_step(step)[:200], "mode": mode,
            "frame": doom_safety.frame_hash(frame.jpeg if frame else None)}


def _tell(text: str) -> None:
    from namma_agent.core.interactive import emit_event, get_current_session
    emit_event("doom_notice", {"session_id": get_current_session(), "text": text})


def _do_tool(args: dict) -> ToolResult:
    steps = args.get("steps")
    if not isinstance(steps, list) or not steps:
        return ToolResult(ok=False, content="", error="steps: a list of 1–8 steps, e.g. [{\"do\": \"click\", \"mark\": 4}]")
    if len(steps) > MAX_STEPS:
        return ToolResult(ok=False, content="", error=f"At most {MAX_STEPS} steps per call; split it.")
    held = doom.wait_to_act(doom.current())       # 26.8: an early ask acts only once confirmed
    if held:
        return ToolResult(ok=False, content="", error=held)
    run = doom.current()
    sig = _batch_sig(steps)
    if run is not None and run.last_fail == sig and run.fail_repeats >= REFUSE_REPEATS - 1:
        return ToolResult(ok=False, content="", error=REPEAT_REFUSED)
    if _hands() is not None:                      # 26.11: the linked PC acts; the gate already ran here
        res = _remote("do", args)
    else:
        res = do_here(steps, _mode())
    return _count_repeat(run, sig, res)


# 26.14 (found live: a model clicked a control that was gone eleven times in a row)
WARN_REPEATS = 3
REFUSE_REPEATS = 5
REPEAT_WARNING = ("You've now tried this same batch {n} times and it failed every time. Don't send it "
                  "again: look again (doom_look) and try a different way, or finish with doom_done and "
                  "tell the user what's in the way.")
REPEAT_REFUSED = ("Not run: this same batch already failed several times in a row. Look again and do "
                  "something different, or finish with doom_done and tell the user what's in the way.")


def _batch_sig(steps: list) -> str:
    import json
    try:
        return json.dumps(steps, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return repr(steps)


def _count_repeat(run, sig: str, res: ToolResult) -> ToolResult:
    """Count the same failing batch in a row; from the third, tell the model to stop repeating it."""
    if run is None:
        return res
    if res.ok:
        run.last_fail, run.fail_repeats = "", 0
        return res
    run.fail_repeats = run.fail_repeats + 1 if run.last_fail == sig else 1
    run.last_fail = sig
    if run.fail_repeats >= WARN_REPEATS:
        note = REPEAT_WARNING.format(n=run.fail_repeats)
        return ToolResult(ok=False, content=(res.content + "\n\n" + note).strip(), data=res.data,
                          error=((res.error or "") + " " + note).strip())
    return res


def do_here(steps: list, mode: str) -> ToolResult:
    """Run a batch on this computer and answer like doom_do (also what linked hands run, 26.11)."""
    from namma_agent.core import doom_safety
    full = doom_safety.fullscreen_refused()       # 26.13
    if full:
        return ToolResult(ok=False, content="", error=full)
    out = run_batch(steps, mode)
    parts = []
    if out["lines"]:
        parts.append("Did:\n" + "\n".join(out["lines"]))
    if out["error"]:
        parts.append(out["error"])
    if out["held"] is not None:
        parts.append(f"Stopped before step {out['held'] + 1} ({describe_step(steps[out['held']])}): it's risky "
                     "(or closes something), so it goes alone. Call doom_do with just that step: the user "
                     "will be asked, or will see a 3-second countdown they can cancel.")
    if out.get("nothing"):
        parts.append("NOTHING CHANGED on the screen or in the focused control after these steps: they "
                     "probably didn't work. Don't assume they did; look closer or try another way.")
    head = "\n".join(parts)
    look = out.get("look")
    if look is not None and look.ok:
        return ToolResult(ok=out["ok"] or bool(out["done"]), content=head + "\n\n" + look.content,
                          data=look.data, error="" if out["ok"] else out["error"])
    if not out["ok"]:
        return ToolResult(ok=False, content=head, error=out["error"] or head)
    return ToolResult(ok=True, content=head or "Done.")


def _first_risky(args: dict) -> bool:
    steps = args.get("steps")
    return bool(isinstance(steps, list) and steps and isinstance(steps[0], dict) and risky(steps[0]))


def _scope(args: dict) -> str:
    """26.9: "Allow for this chat" covers one app's ordinary steps; a risky step ("" here) is never
    covered — it asks every time."""
    steps = args.get("steps") if isinstance(args.get("steps"), list) else []
    if any(isinstance(s, dict) and risky(s) for s in steps):
        return ""
    first = steps[0] if steps and isinstance(steps[0], dict) else {}
    m = screen_feed.mark(first["mark"]) if first.get("mark") not in (None, "", 0) else None
    app = _mark_app(m) if m else _front_app()
    return app or "the screen"


def _preview(args: dict):
    steps = args.get("steps") if isinstance(args.get("steps"), list) else []
    return {"kind": "desktop", "text": describe_step(steps[0]) if steps and isinstance(steps[0], dict) else "a step",
            "window": ""}


def _note(args: dict) -> ToolResult:
    text = " ".join(str(args.get("text") or "").split())[:160]
    if not text:
        return ToolResult(ok=False, content="", error="text: one short line for the user")
    return ToolResult(ok=True, content=text)


def _done(args: dict) -> ToolResult:
    summary = " ".join(str(args.get("summary") or "").split())[:400]
    from namma_agent.core import doom_layer
    try:
        doom_layer.clear("ink") if _mode() != "guide" else None
    except Exception:  # noqa: BLE001
        pass
    return ToolResult(ok=True, content=(summary or "Done.") + "\n\nThe run is finished: now answer the "
                      "user in one or two sentences. Don't act again unless they ask.")


_STEP_SCHEMA = {
    "type": "object",
    "properties": {
        "do": {"type": "string", "enum": list(VERBS)},
        "mark": {"type": "integer", "description": "#N from your last doom_look (preferred)."},
        "x": {"type": "number", "description": "Instead of mark: a point in the last look's picture."},
        "y": {"type": "number"},
        "to": {"type": "object", "description": "drag: where to drop, {mark: N} or {x, y}.",
               "properties": {"mark": {"type": "integer"}, "x": {"type": "number"}, "y": {"type": "number"}}},
        "text": {"type": "string", "description": "type: the text (≤ 1,000 characters)."},
        "key": {"type": "string", "description": "press / hold / release: enter, tab, ctrl+s, alt+left…"},
        "amount": {"type": "integer", "description": "scroll: notches, + down / − up (default 3)."},
        "horizontal": {"type": "boolean", "description": "scroll sideways."},
        "app": {"type": "string", "description": "open: the app's name (notepad, calculator, settings)."},
        "ms": {"type": "integer", "description": "wait: milliseconds (≤ 5,000)."},
        "kind": {"type": "string", "description": "point: pointer, circle, note or text."},
        "label": {"type": "string", "description": "What you're acting on, in a few words (shown to the user)."},
    },
    "required": ["do"],
}


def register(registry: ToolRegistry) -> None:
    def needs() -> str:
        return "" if _hands() is not None else ds.available()   # 26.11: or the linked PC's hands

    registry.register(
        "doom_look",
        "Doom: look at the user's screen now. Returns the picture with numbered marks on the front "
        "window's controls, the list of marks, the mouse and what changed since your last look. Give "
        "zoom=[x, y, w, h] (in the last picture) to see part of it at full detail.",
        {"type": "object", "properties": {
            "handle": {"type": "integer", "description": "Optional: look at this window (from desktop_windows)."},
            "zoom": {"type": "array", "items": {"type": "number"}, "description": "[x, y, width, height]"}}},
        _look_tool, category="doom", requires=needs)
    do = registry.register(
        "doom_do",
        "Doom: do up to 8 steps on the screen in order, e.g. [{do: click, mark: 4}, {do: type, mark: 6, "
        "text: \"hello\"}, {do: press, key: enter}]. Stops at the first step that fails, and before a "
        "risky step (send, delete, pay, close…), which must be sent alone so the user is asked. Answers "
        "with one settled look and says if nothing changed. What the run's mode allows: Guide only "
        "points; Background acts through marks only; Drive uses the real mouse and keyboard.",
        {"type": "object", "properties": {
            "steps": {"type": "array", "items": _STEP_SCHEMA, "minItems": 1, "maxItems": MAX_STEPS}},
         "required": ["steps"]},
        _do_tool, destructive=True, category="doom", requires=needs)
    do.destructive_if = _first_risky        # only a risky first step asks; later ones end the batch
    do.session_scope = _scope               # 26.9: never covers a risky step
    do.preview = _preview
    registry.register(
        "doom_note",
        "Doom: one short line for the user's panel (what you're doing now, on longer tasks).",
        {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        _note, category="doom", requires=needs)
    registry.register(
        "doom_done",
        "Doom: the task is finished (or can't be): a one-sentence summary for the user.",
        {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]},
        _done, category="doom", requires=needs)
