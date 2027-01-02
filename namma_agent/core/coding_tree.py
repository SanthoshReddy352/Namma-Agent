"""The Projects planner: a behaviour tree in front of Faber / Mensor (Phase 13),
the same hybrid as core/setup_tree.py and core/learning_tree.py.

Per turn it reads the live state — the workspace, the stack and its check
commands, git, AGENTS.md, the files changed this session, the last check run —
and decides the step:

* no workspace → ask for one (nothing else can work);
* slash commands do their fixed part themselves: ``/undo`` reverts the last file
  change (no model call needed to know what to do), ``/diff`` and ``/status``
  read git; ``/init``, ``/review``, ``/test`` hand the model a fixed procedure;
* edits without a passing check since → the note says verify before claiming;
* a failing check → its failures ride the note so "fix it" has the facts;
* off-topic requests → redirect to Agent mode;
* otherwise a compact facts note.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Callable, Optional

from namma_agent.core.behavior_tree import SUCCESS, Action, Condition, Selector, Sequence
from namma_agent.core.setup_tree import PlannerOutcome

LABELS = {
    "build.no_workspace": "no workspace folder yet",
    "build.answer": "you answered the question",
    "build.undo": "reverted the last change",
    "build.undo_none": "nothing to undo",
    "build.init": "writing AGENTS.md",
    "build.review": "reviewing the changes",
    "build.test": "running the checks",
    "build.diff": "showing the diff",
    "build.fix_checks": "fixing failing checks",
    "build.unverified": "changes not verified yet",
    "build.off_topic": "outside the project",
    "build.work": "working in the workspace",
    "build.repeated_call": "the same tool call three times in a row",
    "plan.work": "planning (read-only)",
    "plan.wants_build": "switch to Build to make changes",
}

_OFF_TOPIC = re.compile(r"\b(send (an? )?(e-?mail|message|whatsapp)|remind me|set (a|an) (reminder|alarm)|"
                        r"play (music|a song)|weather|book (a|an) (flight|table|ticket))\b", re.I)
_FIX = re.compile(r"\b(fix|failing|broken|error|red|doesn'?t (work|pass)|continue|go on|keep going)\b", re.I)
_DO_IT = re.compile(r"\b(implement|build it|do it|make (the|these) changes|apply (the )?plan|go ahead|"
                    r"write the code|start coding)\b", re.I)
_ANSWER = re.compile(r"^\s*\[answer q=(q[0-9a-f]{6,16})\]\s*(.*)$", re.S | re.I)


#: Identical tool calls in a row, in one turn, before the planner says so. The
#: next one is refused instead of run.
REPEAT_LIMIT = 3


class RepeatGuard:
    """Counts identical tool calls in a row within one turn. A model can get stuck on
    one call, such as re-running a failing check without changing anything, and every
    round costs another model call."""

    def __init__(self):
        self._last = ""
        self._count = 0

    def count(self, name: str, args) -> int:
        """How many times in a row this call has now been made, this one included."""
        key = f"{name} {json.dumps(args, sort_keys=True, default=str)}"
        self._count = self._count + 1 if key == self._last else 1
        self._last = key
        return self._count

    @staticmethod
    def note(name: str) -> str:
        return (f"You have called {name} with the same arguments {REPEAT_LIMIT} times in a row. Stop and "
                "change approach: read the last result again, then change something, try a different "
                "call, or tell the user what blocks you. The same call again will be refused.")

    @staticmethod
    def refusal(name: str) -> str:
        return (f"Not run: {name} was already called {REPEAT_LIMIT} times in a row with these arguments. "
                "Do something different, or tell the user what blocks you.")


def _out(bb, branch, note, tools=None, actions=None) -> str:
    bb["out"] = PlannerOutcome(branch=branch, note=note, tools=tools, fact=note,
                               actions=list(actions or []))
    return SUCCESS


def _facts(bb) -> str:
    from namma_agent.core.coding_tools import detect_stack, instructions_file, list_changes
    ws = bb["workspace"]
    info = detect_stack(ws)
    parts = [f"Workspace: {ws}.", f"Stack: {', '.join(info['stack']) or 'not detected'}."]
    checks = {**info["checks"], **(bb["agent"].get("checks") or {})}
    if checks:
        parts.append("Checks: " + "; ".join(f"{k}: `{v}`" for k, v in checks.items() if v) + ".")
    parts.append("AGENTS.md: " + ("present." if instructions_file(ws) else "missing (offer /init)."))
    if info["git"]:
        branch, dirty = _git_brief(ws)
        parts.append(f"Git: branch {branch}, {dirty} changed file(s).")
    else:
        parts.append("Not a git repository.")
    changed = [c["path"] for c in list_changes(bb["session_id"]) if not c.get("reverted")]
    if changed:
        parts.append(f"Changed this session: {', '.join(changed[:12])}.")
    return " ".join(parts)


def _git_brief(ws: str) -> tuple[str, int]:
    import shutil
    import subprocess
    git = shutil.which("git")
    if not git:
        return "?", 0
    try:
        proc = subprocess.run([git, "status", "--porcelain", "--branch"], cwd=ws, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=10)
    except Exception:  # noqa: BLE001
        return "?", 0
    lines = (proc.stdout or "").splitlines()
    branch = lines[0][3:].split("...")[0] if lines and lines[0].startswith("##") else "?"
    return branch, max(0, len(lines) - 1)


# ── conditions / actions ────────────────────────────────────────────────────

def _no_workspace(bb) -> bool:
    ws = bb["workspace"]
    return not ws or not Path(ws).is_dir()


def _ask_workspace(bb):
    return _out(bb, "build.no_workspace",
                "This project has no workspace folder yet, so no code tool can run. Ask the user to set "
                "it on the project page (Workspace → choose the folder, e.g. D:\\code\\myapp). Until "
                "then you can discuss the design, answer questions and save decisions with "
                "remember_project_note.",
                tools={"remember_project_note", "search_project_history", "web_search", "web_extract",
                       "ask_question", "render_diagram"})


def _cmd(name: str) -> Callable[[dict], bool]:
    rx = re.compile(rf"^\s*/{name}\b", re.I)
    return lambda bb: bool(rx.search(bb["text"]))


def _undo(bb):
    from namma_agent.core.coding_tools import list_changes, revert_change
    live = [c for c in list_changes(bb["session_id"]) if not c.get("reverted")]
    if not live:
        return _out(bb, "build.undo_none", "The user typed /undo but nothing was changed in this chat. "
                    "Say so in one line.", tools=set())
    last = max(live, key=lambda c: c.get("at") or 0)
    res = revert_change(bb["session_id"], last["path"])
    bb["emit"]("tool_started", {"session_id": bb["session_id"], "tool": "revert_change",
                                "args": {"path": last["path"]}})
    bb["emit"]("tool_finished", {"session_id": bb["session_id"], "tool": "revert_change",
                                 "ok": res["ok"], "summary": res.get("error") or f"reverted {last['path']}"})
    bb["emit"]("code_changed", {"session_id": bb["session_id"], "path": last["path"]})
    if not res["ok"]:
        return _out(bb, "build.undo", f"/undo failed for {last['path']}: {res['error']}. Explain briefly.",
                    tools=set(), actions=["revert_change"])
    what = "deleted the new file" if last.get("before") is None else "restored the previous content of"
    return _out(bb, "build.undo", f"The app already handled /undo: it {what} {last['path']}. Confirm in one "
                "line and say /undo again reverts the next most recent change.", tools=set(),
                actions=["revert_change"])


def _init(bb):
    return _out(bb, "build.init",
                "/init: create AGENTS.md for this project. Explore with code_tree, project_instructions, "
                "code_glob and code_read (package manifests, README, CI config, a few core modules); or "
                "dispatch the explorator. Then code_write AGENTS.md (under ~150 lines): Overview, Layout "
                "(key folders), Commands (install / build / test / lint — exact commands), Conventions "
                "(style, naming, patterns actually used), Gotchas. Only facts you verified in the code.")


def _review(bb):
    return _out(bb, "build.review",
                "/review: review the current changes. Read git_diff (and the session's changes), then "
                "dispatch_crew member \"censor\" with the diff summary and what the change is meant to do. "
                "Report its findings ranked by severity with file:line, and offer to fix them.",
                tools={"git_diff", "git_status", "code_read", "code_grep", "dispatch_crew"})


def _test(bb):
    return _out(bb, "build.test",
                "/test: run code_check (kind all), then summarise PASS/FAIL per check; for failures, read "
                "the failing code and give the likely cause. Don't edit unless the user asks.",
                tools={"code_check", "code_read", "code_grep", "dispatch_crew"})


def _diff(bb):
    return _out(bb, "build.diff", "/diff: show git_diff and summarise what changed per file in a few "
                "bullets.", tools={"git_diff", "git_status"})


def _is_answer(bb) -> bool:
    return bool(_ANSWER.match(bb["text"]))


def _answered(bb):
    m = _ANSWER.match(bb["text"])
    return _out(bb, "build.answer", f"The user answered your question card: {m.group(2)[:400]}. Act on it.")


def _checks_failing(bb) -> bool:
    from namma_agent.core.coding_tools import LAST_CHECK
    last = LAST_CHECK.get(bb["session_id"])
    bb["last_check"] = last
    return bool(last and not last.get("ok") and _FIX.search(bb["text"]))


def _fix_checks(bb):
    failed = ", ".join(bb["last_check"].get("failed") or []) or "a check"
    return _out(bb, "build.fix_checks",
                f"The last code_check failed ({failed}). {_facts(bb)} Re-run code_check to see the current "
                "failures, fix the root cause with code_edit (never weaken a test to pass), then run "
                "code_check again until it passes.")


def _unverified(bb) -> bool:
    from namma_agent.core.coding_tools import LAST_CHECK, list_changes
    changes = [c for c in list_changes(bb["session_id"]) if not c.get("reverted")]
    if not changes:
        return False
    last_change = max(c.get("at") or 0 for c in changes)
    last = LAST_CHECK.get(bb["session_id"]) or {}
    return (last.get("at") or 0) < last_change


def _remind_verify(bb):
    return _out(bb, "build.unverified",
                f"{_facts(bb)} Files changed in this chat haven't been verified by a passing check since "
                "the last edit. Do what the user asks, then run code_check (or the relevant command) "
                "before you say it works.")


def _off_topic(bb) -> bool:
    return bool(_OFF_TOPIC.search(bb["text"]))


def _redirect(bb):
    return _out(bb, "build.off_topic", "That's outside this project. In one sentence say Agent mode "
                "(Imperator) handles it, and offer to continue the project work.", tools=set())


def _work(bb):
    return _out(bb, "build.work", _facts(bb) + " Read before you edit; plan multi-step work with "
                "update_todos; verify with code_check.")


def _plan_wants_build(bb) -> bool:
    return bool(_DO_IT.search(bb["text"]))


def _plan_redirect(bb):
    return _out(bb, "plan.wants_build", "The user wants the plan carried out. Mensor is read-only: "
                "make sure the plan is saved (save_plan), summarise it in a few bullets, and tell them to "
                "switch the composer to Build (Faber) to implement it.",
                tools={"save_plan", "update_todos", "code_read"})


def _plan_work(bb):
    return _out(bb, "plan.work", _facts(bb) + " Read-only: explore, then write the plan (goal, findings "
                "with file:line, approach + alternatives, ordered steps, risks, verification) and "
                "save_plan it.")


def build_tree(agent_id: str) -> Selector:
    common = [
        Sequence("no_workspace", Condition("no_workspace", _no_workspace), Action("ask_workspace", _ask_workspace)),
        Sequence("answer", Condition("is_answer", _is_answer), Action("answered", _answered)),
        Sequence("off_topic", Condition("off_topic", _off_topic), Action("redirect", _redirect)),
    ]
    if agent_id == "mensor":
        return Selector("plan_planner", *common,
                        Sequence("wants_build", Condition("wants_build", _plan_wants_build),
                                 Action("plan_redirect", _plan_redirect)),
                        Action("plan_work", _plan_work))
    return Selector(
        "build_planner", *common,
        Sequence("undo", Condition("/undo", _cmd("undo")), Action("undo", _undo)),
        Sequence("init", Condition("/init", _cmd("init")), Action("init", _init)),
        Sequence("review", Condition("/review", _cmd("review")), Action("review", _review)),
        Sequence("test", Condition("/test", _cmd("test")), Action("test", _test)),
        Sequence("diff", Condition("/diff", _cmd("diff")), Action("diff", _diff)),
        Sequence("fix", Condition("checks_failing", _checks_failing), Action("fix_checks", _fix_checks)),
        Sequence("verify", Condition("unverified", _unverified), Action("remind_verify", _remind_verify)),
        Action("work", _work),
    )


_TREES = {"faber": build_tree("faber"), "mensor": build_tree("mensor")}


def plan_turn(*, agent_id: str, text: str, session_id: str, db, registry=None,
              emit: Optional[Callable[[str, dict], None]] = None) -> Optional[PlannerOutcome]:
    from namma_agent.core.coding_tools import project_for_session
    from namma_agent.core.interactive import set_current_workspace
    proj = project_for_session(db, session_id)
    if not proj:
        return None
    agent = db.project_agent(proj["id"])
    ws = agent.get("workspace") or ""
    set_current_workspace(ws if ws and Path(ws).is_dir() else None)
    bb = {"text": text or "", "session_id": session_id, "db": db, "project": proj, "agent": agent,
          "workspace": ws, "emit": emit or (lambda *_a: None)}
    status = _TREES.get(agent_id, _TREES["faber"]).tick(bb)
    out: Optional[PlannerOutcome] = bb.get("out")
    if status != SUCCESS or out is None:
        return None
    out.trace = list(bb.get("trace") or [])
    return out


def after_turn(db, session_id: str, tools_used: list[str]) -> None:
    """Nothing to persist yet beyond the change log and LAST_CHECK (written by the
    tools themselves); kept as the hook point the agent calls."""
    _ = (db, session_id, tools_used, time)


def workspace_block(db, project_id: str) -> list[str]:
    """Prompt lines for a Faber / Mensor turn: workspace, AGENTS.md, last plan."""
    from namma_agent.core.coding_tools import _clip, _read, instructions_file
    agent = db.project_agent(project_id)
    ws = agent.get("workspace") or ""
    if not ws:
        return ["WORKSPACE: not set yet — the code tools can't run until the user sets the "
                "project's folder on the project page."]
    lines = [f"WORKSPACE: {ws} (all code tool paths are relative to it)."]
    f = instructions_file(ws) if Path(ws).is_dir() else None
    if f is not None:
        lines.append(f"PROJECT INSTRUCTIONS ({f.name}) — follow them:\n" + _clip(_read(f), 8000))
    if agent.get("last_plan"):
        lp = agent["last_plan"]
        lines.append(f"Latest saved plan: \"{lp.get('title')}\" at {lp.get('path')} (read it before "
                     "implementing).")
    return lines
