"""Phase 21.8 (desktop): recorded skills — show a flow once, replay it with no model calls.

* ``start_recording`` — in the agent's browser (``where="browser"``, optional ``url``) or in a
  Windows app (``where="app"``, ``app`` = its window title or process name). The owner then
  does the task themself; Namma only watches.
* ``stop_recording`` — turns what happened into steps with semantic selectors and saves v1.
* ``recorded_skills`` — the list, or one skill's steps and versions.
* ``replay_recorded_skill`` — runs the steps (``{placeholders}`` filled from ``inputs``). A step
  whose target is gone stops the run and shows the screen's clickable things.
* ``repair_recorded_step`` — points that one step at what's there now; saved as the next
  version, older versions kept. Then replay from that step.

Replays and repairs act on the owner's apps, so they're destructive (approval card); replay
results quote other people's page text, so they're untrusted.
"""
from __future__ import annotations

import threading

from namma_agent.core.recorded_skills import RecordedSkill, default_store, fill, placeholders
from namma_agent.core.tools import ToolRegistry, ToolResult

_lock = threading.Lock()
_session: dict = {}   # {"kind": "browser"|"desktop", "recorder": …, "name": str, "app": str}


def _browser_run():
    from namma_agent.tools.browser import _get_controller
    ctl = _get_controller()
    return lambda fn: ctl._call(fn, timeout=120)


def _start(args: dict) -> ToolResult:
    name = str(args.get("name") or "").strip()
    where = str(args.get("where") or "browser").strip().lower()
    if not name:
        return ToolResult(False, "", error="Give the skill a short name, e.g. 'order usual groceries'.")
    with _lock:
        if _session:
            return ToolResult(False, "", error=f'Already recording "{_session["name"]}". Stop it first with stop_recording.')
        try:
            if where in ("app", "desktop", "windows"):
                from namma_agent.core.uia_recorder import UiaRecorder
                rec = UiaRecorder()
                rec.start(name, str(args.get("app") or ""))
                _session.update(kind="desktop", recorder=rec, name=name, app=rec.app)
                where_text = f"in {rec.app}"
            else:
                from namma_agent.core.browser_recorder import BrowserRecorder
                rec = BrowserRecorder(_browser_run())
                url = rec.start(name, str(args.get("url") or ""))
                _session.update(kind="browser", recorder=rec, name=name, app="")
                where_text = f"in the agent's browser ({url[:100]})" if url else "in the agent's browser"
        except Exception as exc:  # noqa: BLE001
            _session.clear()
            return ToolResult(False, "", error=f"Couldn't start recording: {exc}")
    return ToolResult(True, f'Recording "{name}" {where_text}. Ask the owner to do the task now, step by step; '
                            "nothing typed into password fields is recorded. When they say they're done, call stop_recording.")


def _stop(args: dict) -> ToolResult:
    with _lock:
        if not _session:
            return ToolResult(False, "", error="Nothing is being recorded.")
        s = dict(_session)
        _session.clear()
    steps, skipped = s["recorder"].stop()
    if not steps or (s["kind"] == "browser" and all(st.action == "goto" for st in steps)):
        return ToolResult(False, "", error="Nothing was recorded: no clicks or typing reached the recorder.")
    note = str(args.get("note") or "")
    skill = default_store().save(RecordedSkill(name=s["name"], kind=s["kind"], steps=steps, app=s["app"], note=note))
    tail = f"\n({skipped} password field{'s' if skipped != 1 else ''} left out.)" if skipped else ""
    ph = placeholders(skill)
    hint = ("\nTo make a value fill in at replay time, repair that step with value '{name}'."
            if not ph else f"\nInputs: {', '.join(ph)}.")
    return ToolResult(True, "Saved " + skill.describe() + tail + hint)


def _list(args: dict) -> ToolResult:
    store = default_store()
    name = str(args.get("name") or "").strip()
    if name:
        sk = store.load(name)
        if sk is None:
            return ToolResult(False, "", error=f'No recorded skill "{name}".')
        vs = store.versions(name)
        return ToolResult(True, sk.describe() + f"\nVersions: {', '.join(f'v{v}' for v in vs)}"
                          + (f"\nLast change: {sk.note}" if sk.note else ""))
    names = store.names()
    if not names:
        return ToolResult(True, "No recorded skills yet. start_recording records one.")
    lines = []
    for n in names:
        sk = store.load(n)
        if sk:
            lines.append(f"- {sk.name} v{sk.version}: {len(sk.steps)} steps "
                         + (f"in {sk.app}" if sk.app else "in the browser"))
    return ToolResult(True, "\n".join(lines))


def _replay(args: dict) -> ToolResult:
    store = default_store()
    name = str(args.get("name") or "").strip()
    sk = store.load(name)
    if sk is None:
        return ToolResult(False, "", error=f'No recorded skill "{name}".')
    inputs = args.get("inputs") if isinstance(args.get("inputs"), dict) else {}
    start = max(0, int(args.get("from_step") or 1) - 1)
    if start >= len(sk.steps):
        return ToolResult(False, "", error=f"Step {start + 1} doesn't exist ({len(sk.steps)} steps).")
    if sk.kind == "browser":
        from namma_agent.core.browser_recorder import BrowserRecorder
        res = BrowserRecorder(_browser_run()).replay(sk, inputs, start)
        if res.ok:
            return ToolResult(True, f'Replayed "{sk.name}" v{sk.version}: {res.message} Check the page before saying it worked.',
                              provenance="untrusted")
        return ToolResult(True, f'"{sk.name}" v{sk.version} stopped. {res.message}', provenance="untrusted")
    return _replay_desktop(sk, inputs, start)


def _replay_desktop(sk: RecordedSkill, inputs: dict, start: int) -> ToolResult:
    import time

    from namma_agent.core.uia_recorder import UiaRunner
    missing = sorted({k for s in sk.steps for k in fill(s.value, inputs)[1]})
    if missing:
        return ToolResult(False, "", error="Give values for: " + ", ".join(missing) + ".")
    done = start
    try:
        with UiaRunner() as r:
            for i, step in enumerate(sk.steps[start:], start=start):
                out = r.run(step, fill(step.value, inputs)[0])
                if out == "ok":
                    done = i + 1
                    time.sleep(0.25)
                    continue
                if out == "nowindow":
                    return ToolResult(True, f'"{sk.name}" stopped at step {i + 1}: no "{step.window or step.process}" window is open. '
                                            f"Open {sk.app or 'the app'} and replay from step {i + 1}.")
                head, _, rest = out.partition("\n")
                return ToolResult(True, f'"{sk.name}" v{sk.version} stopped at step {i + 1} ({step.describe()}): {head}.\n'
                                        f"Clickable things in the window now:\n{rest}\n"
                                        f"Fix it with repair_recorded_step (step {i + 1}, the new name and/or automation_id), "
                                        f"then replay from step {i + 1}.", provenance="untrusted")
    except Exception as exc:  # noqa: BLE001
        return ToolResult(False, "", error=f"Replay failed after {done} steps: {exc}")
    return ToolResult(True, f'Replayed "{sk.name}" v{sk.version}: all {len(sk.steps)} steps in {sk.app or "the app"}. '
                            "Check the result before saying it worked.")


def _repair(args: dict) -> ToolResult:
    name = str(args.get("name") or "").strip()
    try:
        index = int(args.get("step") or 0) - 1
    except (TypeError, ValueError):
        return ToolResult(False, "", error="step must be a number.")
    target = {k: args.get(k) for k in ("role", "label", "placeholder", "text", "test_id", "automation_id", "control_type")
              if args.get(k)}
    if args.get("element_name"):
        target["name"] = args["element_name"]
    value = args.get("value")
    store = default_store()
    cur = store.load(name)
    if cur is not None and 0 <= index < len(cur.steps) and target:
        # Keep the selector kinds that weren't replaced (a new name keeps the role, say).
        merged = dict(cur.steps[index].target)
        if "name" in target or "automation_id" in target:
            merged.pop("automation_id", None)
            merged.pop("test_id", None)
            merged.pop("text", None)
        merged.update(target)
        target = merged
    try:
        sk = store.repair(name, index, target, note=str(args.get("why") or ""),
                          value=None if value is None else str(value))
    except (KeyError, IndexError, ValueError) as exc:
        return ToolResult(False, "", error=str(exc).strip("'\""))
    return ToolResult(True, f"Saved v{sk.version} (older versions kept). Step {index + 1} is now: "
                            f"{sk.steps[index].describe()}. Replay from step {index + 1} to continue.")


def _delete(args: dict) -> ToolResult:
    name = str(args.get("name") or "").strip()
    return (ToolResult(True, f'Deleted the recorded skill "{name}" and its versions.') if default_store().delete(name)
            else ToolResult(False, "", error=f'No recorded skill "{name}".'))


def _selectors() -> dict:
    return {
        "element_name": {"type": "string", "description": "The element's visible name / accessible name"},
        "role": {"type": "string", "description": "Browser role: button, link, textbox, checkbox, combobox…"},
        "label": {"type": "string", "description": "Browser: the field's label"},
        "placeholder": {"type": "string", "description": "Browser: the field's placeholder"},
        "text": {"type": "string", "description": "Browser: the element's exact visible text"},
        "test_id": {"type": "string", "description": "Browser: data-testid"},
        "automation_id": {"type": "string", "description": "Windows app: the AutomationId shown in [brackets]"},
        "control_type": {"type": "string", "description": "Windows app: Button, Edit, MenuItem…"},
    }


def register(registry: ToolRegistry) -> None:
    registry.register(
        "start_recording",
        "Record a task the owner shows once, to replay it later with no model calls: in the agent's browser "
        "(where='browser', optional url to open first) or in a Windows app (where='app', app = its window title "
        "or process name, e.g. 'Calculator'). Only that app is watched; password fields are never recorded.",
        {"type": "object", "properties": {
            "name": {"type": "string", "description": "Short name, e.g. 'order usual groceries'"},
            "where": {"type": "string", "enum": ["browser", "app"]},
            "url": {"type": "string", "description": "Browser: page to open first"},
            "app": {"type": "string", "description": "App: window title or process name"}},
         "required": ["name"]},
        _start, category="recorded_skills")
    registry.register(
        "stop_recording", "Stop the recording and save it as a recorded skill (v1).",
        {"type": "object", "properties": {"note": {"type": "string"}}}, _stop, category="recorded_skills")
    registry.register(
        "recorded_skills", "List recorded skills, or show one's steps and versions.",
        {"type": "object", "properties": {"name": {"type": "string"}}}, _list, category="recorded_skills")
    registry.register(
        "replay_recorded_skill",
        "Run a recorded skill's steps with no model calls. inputs fill {placeholders}. If a step no longer "
        "matches, it stops and shows what's on screen: repair that step, then replay from it.",
        {"type": "object", "properties": {
            "name": {"type": "string"},
            "inputs": {"type": "object", "description": "Values for {placeholders}"},
            "from_step": {"type": "integer", "description": "Start at this step (1-based), after a repair"}},
         "required": ["name"]},
        _replay, destructive=True, category="recorded_skills")
    registry.register(
        "repair_recorded_step",
        "Point one step of a recorded skill at what's on screen now (from the replay's list), or change its "
        "typed value (use '{name}' to make it an input). Saves a new version; older ones are kept.",
        {"type": "object", "properties": {
            "name": {"type": "string"}, "step": {"type": "integer", "description": "1-based step number"},
            **_selectors(),
            "value": {"type": "string", "description": "New typed value, or {placeholder}"},
            "why": {"type": "string", "description": "What changed"}},
         "required": ["name", "step"]},
        _repair, destructive=True, category="recorded_skills")
    registry.register(
        "delete_recorded_skill", "Delete a recorded skill and all its versions.",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        _delete, destructive=True, category="recorded_skills")

