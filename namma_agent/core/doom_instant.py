"""Phase 26.7: Doom's instant commands — said or typed, done with no model call.

"scroll down", "page up", "next tab", "zoom in", "go back", "press ctrl+s", "type hello",
"click", "open notepad", "again", "stop": recognised here (English first; Hindi and Kannada
come later through ``indic_voice``) and run straight away (the target is under 100 ms from
the end of speech to the input).

They are the user's own commands, one key or scroll each, so they use real input in
Background mode too; Guide mode never acts. The key rules still hold (Win+L is never sent;
a key that would ask, such as Alt+F4, is refused here: say it as a normal Doom request).
"""
from __future__ import annotations

import re
import time
from typing import Optional

_WORDS = r"(?:please\s+)?"
_N = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "a bit": 3, "a lot": 10, "more": 5}

# (pattern, builder) — the first match wins. Builders return an action list.
_KEYS = {
    "page down": "pagedown", "page up": "pageup", "next tab": "ctrl+tab", "previous tab": "ctrl+shift+tab",
    "prev tab": "ctrl+shift+tab", "last tab": "ctrl+shift+tab", "zoom in": "ctrl+=", "zoom out": "ctrl+-",
    "go back": "alt+left", "back": "alt+left", "go forward": "alt+right", "forward": "alt+right",
    "undo": "ctrl+z", "redo": "ctrl+y", "new tab": "ctrl+t", "refresh": "f5", "reload": "f5",
    "top": "ctrl+home", "go to top": "ctrl+home", "bottom": "ctrl+end", "go to bottom": "ctrl+end",
    "escape": "esc", "enter": "enter",
}
_SAY = {"pagedown": "Page down.", "pageup": "Page up.", "ctrl+tab": "Next tab.",
        "ctrl+shift+tab": "Previous tab.", "ctrl+=": "Zoomed in.", "ctrl+-": "Zoomed out.",
        "alt+left": "Went back.", "alt+right": "Went forward.", "ctrl+z": "Undone.", "ctrl+y": "Redone.",
        "ctrl+t": "New tab.", "f5": "Refreshed.", "ctrl+home": "To the top.", "ctrl+end": "To the bottom."}


def _clean(text: str) -> str:
    t = str(text or "").strip().lower()
    t = re.sub(r"[.!?]+$", "", t).strip()
    return re.sub(r"\s+", " ", t)


def parse(text: str) -> Optional[dict]:
    """An instant command, or None (the text goes to the model).

    Returns ``{"kind": "actions", "actions": [...], "say": str}``, ``{"kind": "again"}`` or
    ``{"kind": "stop"}``."""
    raw = str(text or "").strip()
    t = _clean(raw)
    if not t or len(t) > 200:
        return None
    t = re.sub(r"^(?:ok(?:ay)?|hey)[, ]+", "", t)
    t = re.sub(r"^please\s+", "", t)
    if t in ("stop", "stop it", "cancel"):
        return {"kind": "stop"}
    if t in ("again", "do it again", "repeat", "once more", "same again"):
        return {"kind": "again"}
    m = re.fullmatch(r"scroll\s+(down|up|left|right)(?:\s+(\d+|one|two|three|four|five|a bit|a lot|more))?", t)
    if m:
        n = m.group(2)
        amount = int(n) if n and n.isdigit() else _N.get(n or "", 5)
        amount = max(1, min(amount, 30))
        d = m.group(1)
        return {"kind": "actions", "say": f"Scrolled {d}.",
                "actions": [{"do": "scroll", "amount": amount if d in ("down", "right") else -amount,
                             "horizontal": d in ("left", "right"), "at": "cursor"}]}
    if t in _KEYS:
        key = _KEYS[t]
        return {"kind": "actions", "say": _SAY.get(key, f"Pressed {key}."), "actions": [{"do": "press", "key": key}]}
    m = re.fullmatch(r"(?:press|hit)\s+(.+)", t)
    if m:
        key = m.group(1).replace(" plus ", "+").replace(" and ", "+").replace(" ", "+")
        key = re.sub(r"\++", "+", key).strip("+")
        return {"kind": "actions", "say": f"Pressed {key}.", "actions": [{"do": "press", "key": key}]}
    m = re.fullmatch(r"(?:type|write)\s+(.+)", raw.strip(), flags=re.I | re.S)
    if m and _clean(raw).startswith(("type ", "write ")):
        body = m.group(1).strip()
        if len(body) >= 2 and body[0] == body[-1] and body[0] in "\"'“”":
            body = body[1:-1]
        return {"kind": "actions", "say": "Typed it.", "actions": [{"do": "type", "text": body}]}
    if t in ("click", "click here", "click it", "left click"):
        return {"kind": "actions", "say": "Clicked.", "actions": [{"do": "click", "at": "cursor"}]}
    if t in ("double click", "double-click", "double click here"):
        return {"kind": "actions", "say": "Double-clicked.", "actions": [{"do": "double", "at": "cursor"}]}
    if t in ("right click", "right-click", "right click here"):
        return {"kind": "actions", "say": "Right-clicked.", "actions": [{"do": "right", "at": "cursor"}]}
    m = re.fullmatch(r"(?:open|launch|start)\s+(?:the\s+)?([a-z0-9 .+\-]{2,40}?)(?:\s+app)?", t)
    if m and not re.search(r"\b(and|then|with|to|in|on|for|that|which)\b", m.group(1)):
        app = m.group(1).strip()
        return {"kind": "actions", "say": f"Opened {app}.", "actions": [{"do": "open", "app": app}]}
    return None


def run(cmd: dict, mode: str) -> dict:
    """Do an instant command now. Returns {ok, say, error, ms}."""
    from namma_agent.core import desktop_screen as ds
    from namma_agent.core import doom
    t0 = time.perf_counter()
    if cmd.get("kind") == "stop":
        ds.stop("stop", hooks=True)
        return {"ok": True, "say": "Stopped.", "ms": 0.0}
    actions = cmd.get("actions") or []
    say = cmd.get("say") or "Done."
    if cmd.get("kind") == "again":
        last = doom.last_batch()
        if not last.get("actions"):
            return {"ok": False, "error": "There's nothing to do again yet.", "ms": 0.0}
        if mode == "guide":
            return {"ok": False, "error": "Guide mode never acts: switch to Background or Drive.", "ms": 0.0}
        if not last.get("instant"):
            # A batch the model ran: again, under the stricter of its mode and this run's.
            then = last.get("mode") or mode
            use = "background" if "background" in (then, mode) else then
            from namma_agent.tools import doom as doom_tools
            if any(isinstance(a, dict) and doom_tools.risky(a) for a in last["actions"]):
                return {"ok": False, "error": "That included a risky step, so it isn't repeated without "
                        "your OK: ask for it again in words.", "ms": 0.0}
            out = doom_tools.run_batch(last["actions"], use, look_after=False)
            return {"ok": out["ok"], "say": "Did it again." if out["ok"] else "",
                    "error": out.get("error", ""), "ms": round((time.perf_counter() - t0) * 1000, 1)}
        actions, say = last["actions"], "Did it again."
    if mode == "guide":
        return {"ok": False, "error": "Guide mode never acts: switch to Background or Drive.", "ms": 0.0}
    try:
        for a in actions:
            _one(a)
    except Exception as exc:  # noqa: BLE001 — every failure is a message, never a crash
        return {"ok": False, "error": str(exc), "ms": round((time.perf_counter() - t0) * 1000, 1)}
    doom.remember_batch(actions, mode, instant=True)
    return {"ok": True, "say": say, "ms": round((time.perf_counter() - t0) * 1000, 1)}


def _one(a: dict) -> None:
    from namma_agent.core import desktop_screen as ds
    do = a.get("do")
    from namma_agent.core import doom, doom_safety
    if do == "open":
        why = doom.app_refused(str(a.get("app") or ""))          # 26.9: the user's own lists
        if why:
            raise RuntimeError(why)
        from namma_agent.tools.apps import _open_app
        res = _open_app({"target": a.get("app")})
        if not res.ok:
            raise RuntimeError(res.error or f"Couldn't open {a.get('app')}.")
        return
    if not ds.IS_WIN:
        raise RuntimeError("Instant commands need the Windows app for now.")
    from namma_agent.core import win_input as wi
    ds.check_in_charge()
    why = doom_safety.front_refused()       # 26.9: secure prompts, password managers, your lists
    if why:
        raise RuntimeError(why)
    ds.driving()
    if do == "press":
        kind, why = wi.key_rule(str(a.get("key") or ""))
        if kind == "block":
            raise RuntimeError(why)
        if kind == "confirm":
            raise RuntimeError(f"{a.get('key')} needs your OK: ask for it as a normal Doom request.")
        wi.press(str(a.get("key")))
    elif do == "type":
        text = str(a.get("text") or "")
        ds._no_secrets(text)
        if doom_safety.focused_password():
            raise RuntimeError("That's a password field: sign-ins go through the vault, not typing.")
        wi.check_uipi(wi.foreground())
        wi.type_text(text, target_root=wi.root_of(wi.foreground()))
    elif do in ("click", "double", "right"):
        x, y = wi.cursor()
        wi.check_uipi(wi.window_at(x, y))
        wi.click(x, y, "right" if do == "right" else "left", 2 if do == "double" else 1, "fast")
    elif do == "scroll":
        x, y = wi.cursor()
        wi.scroll(x, y, int(a.get("amount") or 5), horizontal=bool(a.get("horizontal")), name="fast")
    else:
        raise RuntimeError(f"unknown instant step {do!r}")
    ds._note_cursor()
