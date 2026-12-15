"""Phase 21.8 (desktop): recorded skills that heal themselves — the store and step model.

The owner *shows* a flow once, in the controlled browser (``core/browser_recorder.py``)
or in a Windows app (``core/uia_recorder.py``). Each step keeps **semantic selectors**
(role and accessible name, label, placeholder, test id, UI Automation id), never
screen coordinates, and never what was typed into a password field.

Replay runs the steps with no model call. When a step's target can't be found, the
run stops and returns what is on screen; the model repairs only that step
(``repair``), which saves a new version — older versions are kept
(``<data>/recorded_skills/<slug>/v<n>.json``), the same layout as the phone's
``SkillStore``.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

#: The selector fields a step may carry. Browser: role/name/text/label/placeholder/
#: test_id/id/input_name/tag. Windows UI Automation: name/automation_id/control_type/
#: class_name, with the app's process and window title on the step.
SELECTOR_KEYS = ("role", "name", "text", "label", "placeholder", "test_id", "id", "input_name", "tag",
                 "automation_id", "control_type", "class_name")

BROWSER_ACTIONS = {"goto", "click", "fill", "select", "press"}
DESKTOP_ACTIONS = {"invoke", "set_value"}


@dataclass
class Step:
    action: str
    target: dict = field(default_factory=dict)
    value: str = ""
    #: Windows: the app's process name and window title (browser steps leave these empty).
    process: str = ""
    window: str = ""

    def describe(self) -> str:
        t = self.target or {}
        what = t.get("name") or t.get("label") or t.get("placeholder") or t.get("text") or t.get("automation_id") \
            or t.get("test_id") or t.get("id") or ""
        kind = t.get("role") or t.get("control_type") or ""
        label = f'{kind} "{what}"'.strip() if what else (kind or "element")
        if self.action == "goto":
            return f"open {self.value}"
        if self.action in ("fill", "set_value"):
            return f'type "{self.value}" into {label}'
        if self.action == "select":
            return f'choose "{self.value}" in {label}'
        if self.action == "press":
            return f"press {self.value} in {label}"
        return f"{'click' if self.action == 'click' else 'press'} {label}"


@dataclass
class RecordedSkill:
    name: str
    kind: str                      # "browser" | "desktop"
    steps: list[Step]
    version: int = 1
    created_at: float = 0.0
    note: str = ""
    app: str = ""                  # desktop: the app it was recorded in

    def to_json(self) -> dict:
        d = asdict(self)
        d["steps"] = [asdict(s) for s in self.steps]
        return d

    @staticmethod
    def from_json(d: dict) -> "RecordedSkill":
        steps = [Step(action=str(s.get("action", "")), target=dict(s.get("target") or {}),
                      value=str(s.get("value", "")), process=str(s.get("process", "")),
                      window=str(s.get("window", ""))) for s in d.get("steps") or []]
        return RecordedSkill(name=str(d.get("name", "")), kind=str(d.get("kind", "browser")), steps=steps,
                             version=int(d.get("version", 1)), created_at=float(d.get("created_at", 0.0)),
                             note=str(d.get("note", "")), app=str(d.get("app", "")))

    def describe(self) -> str:
        where = f" in {self.app}" if self.app else (" in the browser" if self.kind == "browser" else "")
        head = f'"{self.name}" v{self.version}: {len(self.steps)} steps{where}.'
        return head + "\n" + "\n".join(f"{i + 1}. {s.describe()}" for i, s in enumerate(self.steps))


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return s[:60] or "skill"


PLACEHOLDER = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def fill(value: str, inputs: dict) -> tuple[str, list[str]]:
    """``{city}`` → inputs["city"]; returns (filled, placeholders with no input)."""
    missing: list[str] = []

    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key in inputs and inputs[key] is not None:
            return str(inputs[key])
        missing.append(key)
        return m.group(0)
    return PLACEHOLDER.sub(sub, value or ""), missing


def placeholders(skill: RecordedSkill) -> list[str]:
    seen: list[str] = []
    for s in skill.steps:
        for k in PLACEHOLDER.findall(s.value or ""):
            if k not in seen:
                seen.append(k)
    return seen


def clean_target(t: dict) -> dict:
    """Only known selector keys, as short strings, empty ones dropped."""
    out = {}
    for k in SELECTOR_KEYS:
        v = (t or {}).get(k)
        if v is None:
            continue
        v = re.sub(r"\s+", " ", str(v)).strip()[:120]
        if v:
            out[k] = v
    return out


def compile_events(events: list[dict], kind: str, start_url: str = "") -> tuple[list[Step], int]:
    """Raw recorder events → steps. Merges typing into one step per field, drops a
    repeat of the same value, keeps password fields out. Returns (steps, passwords skipped)."""
    steps: list[Step] = []
    skipped = 0
    if kind == "browser" and start_url:
        steps.append(Step("goto", value=start_url))
    for e in events:
        action = str(e.get("action", ""))
        if action == "skip":
            skipped += 1
            continue
        allowed = BROWSER_ACTIONS if kind == "browser" else DESKTOP_ACTIONS
        if action not in allowed or action == "goto":
            continue
        tgt = clean_target(e.get("target") or {})
        if not tgt:
            continue
        step = Step(action, tgt, str(e.get("value", "") or ""), str(e.get("process", "") or ""),
                    str(e.get("window", "") or ""))
        typing = ("fill", "set_value")
        if action in typing:
            # The same field typed again: keep the last value, in the first one's place.
            for prev in reversed(steps):
                if prev.action in typing and prev.target == tgt:
                    if steps[-1] is prev or (steps[-1].action == "press" and steps[-1].target == tgt):
                        prev.value = step.value
                        step = None  # type: ignore[assignment]
                    break
            if step is None:
                continue
        steps.append(step)
    return steps, skipped


class RecordedSkillStore:
    """``<root>/<slug>/v<n>.json`` — every version kept."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def _dir(self, name: str) -> Path:
        return self.root / slug(name)

    def names(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(p.name for p in self.root.iterdir() if p.is_dir() and any(p.glob("v*.json")))

    def versions(self, name: str) -> list[int]:
        d = self._dir(name)
        if not d.is_dir():
            return []
        out = []
        for p in d.glob("v*.json"):
            m = re.fullmatch(r"v(\d+)\.json", p.name)
            if m:
                out.append(int(m.group(1)))
        return sorted(out)

    def load(self, name: str, version: Optional[int] = None) -> Optional[RecordedSkill]:
        vs = self.versions(name)
        if not vs:
            return None
        v = version if version in vs else vs[-1]
        try:
            return RecordedSkill.from_json(json.loads((self._dir(name) / f"v{v}.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return None

    def save(self, skill: RecordedSkill) -> RecordedSkill:
        d = self._dir(skill.name)
        d.mkdir(parents=True, exist_ok=True)
        skill.name = slug(skill.name)
        skill.version = (self.versions(skill.name) or [0])[-1] + 1
        skill.created_at = skill.created_at or time.time()
        (d / f"v{skill.version}.json").write_text(json.dumps(skill.to_json(), indent=1), encoding="utf-8")
        return skill

    def repair(self, name: str, index: int, target: dict, note: str = "", value: Optional[str] = None) -> RecordedSkill:
        """Step ``index`` (0-based) gets a new target (and value); saved as the next version."""
        cur = self.load(name)
        if cur is None:
            raise KeyError(f'No recorded skill "{name}".')
        if not 0 <= index < len(cur.steps):
            raise IndexError(f"Step {index + 1} doesn't exist (the skill has {len(cur.steps)}).")
        tgt = clean_target(target)
        if not tgt and value is None:
            raise ValueError("Give the step's new selectors (name, role, label, automation_id…).")
        step = cur.steps[index]
        if tgt:
            step.target = tgt
        if value is not None:
            step.value = value
        cur.note = note or f"step {index + 1} repaired"
        cur.created_at = time.time()
        return self.save(cur)

    def delete(self, name: str) -> bool:
        d = self._dir(name)
        if not d.is_dir():
            return False
        for p in d.glob("v*.json"):
            p.unlink()
        try:
            d.rmdir()
        except OSError:
            pass
        return True


def default_store() -> RecordedSkillStore:
    from namma_agent.config import data_dir
    return RecordedSkillStore(data_dir() / "recorded_skills")
