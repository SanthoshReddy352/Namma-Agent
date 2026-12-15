"""Task tools on the Tasks inbox (Phase 20.4) — the agent proposes and progresses
tasks; **only the user marks one done**.

  add_task(title, notes?, due?, proposed?, draft?)   list_tasks(status?, kind?)
  update_task(id, status?, notes?, draft?)            complete_task(id)  remove_task(id)
  propose_action(title, tool, args, category?, why?, draft?)   (Phase 20.8: draft first)

``complete_task`` and ``remove_task`` are destructive: the approval card *is* the
user marking it done (or deleting it). ``update_task`` refuses ``done`` outright.

The store is the main database's ``tasks`` table; the service binds it with
:func:`bind` (the same way the connector hub is bound). The old ``data/tasks.json``
list is moved in once, on the first bind.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Optional

from namma_agent.core.tools import ToolRegistry, ToolResult
from namma_agent.tools import _jsonstore as store

_FILE = "tasks.json"
_DB: Any = None
_ON_DRAFT: Optional[Callable[[dict], dict]] = None


def bind(db: Any, on_draft: Optional[Callable[[dict], dict]] = None) -> None:
    """Point the task tools at the main database; move ``tasks.json`` in once."""
    global _DB, _ON_DRAFT
    _DB, _ON_DRAFT = db, on_draft
    if db is not None:
        try:
            migrate_json(db)
        except Exception:  # noqa: BLE001 — an old list never blocks startup
            pass


def _path():
    return store.store_path("tasks", _FILE)


def migrate_json(db: Any) -> int:
    path = _path()
    if not path.exists():
        return 0
    items = store.load(path) or []
    moved = 0
    for t in items:
        if not isinstance(t, dict) or not t.get("title"):
            continue
        row = db.add_task(str(t["title"]), detail=str(t.get("notes") or ""),
                          status="in_progress", source="migrated",
                          source_ref=f"tasks.json:{t.get('id')}")
        if t.get("status") == "done":
            db.update_task(row["id"], by_user=True, status="done")
        moved += 1
    path.rename(path.with_suffix(".json.migrated"))
    return moved


def _db():
    if _DB is None:
        raise RuntimeError("the Tasks inbox isn't available here")
    return _DB


def parse_due(value: Any) -> Optional[float]:
    """An ISO date/time (``2026-12-20`` or ``2026-12-20T18:00``) → epoch seconds."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if len(s) <= 10:
        dt = dt.replace(hour=18)              # a bare date means "by that evening"
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.timestamp()


def fmt(t: dict) -> str:
    mark = {"done": "x", "dismissed": "-"}.get(t["status"], " ")
    due = ""
    if t.get("due_at"):
        due = " · due " + datetime.fromtimestamp(t["due_at"]).astimezone().strftime("%a %d %b %H:%M")
    kind = "" if t["kind"] == "task" else f" [{t['kind'].replace('_', ' ')}]"
    detail = f" — {t['detail'][:160]}" if t.get("detail") else ""
    return f"[{mark}] #{t['id']} ({t['status'].replace('_', ' ')}){kind}: {t['title']}{due}{detail}"


def _id(args: dict) -> Optional[int]:
    try:
        return int(args.get("id"))
    except (TypeError, ValueError):
        return None


def _add(args: dict) -> ToolResult:
    title = (args.get("title") or "").strip()
    if not title:
        return ToolResult(ok=False, content="", error="a task title is required")
    proposed = bool(args.get("proposed", False))
    try:
        t = _db().add_task(title, detail=(args.get("notes") or "").strip(),
                           status="proposed" if proposed else "in_progress",
                           source="agent" if proposed else "user",
                           due_at=parse_due(args.get("due")), draft=args.get("draft") or "")
    except (ValueError, RuntimeError) as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    verb = "Proposed" if proposed else "Added"
    return ToolResult(ok=True, content=f"{verb} task #{t['id']}: {t['title']}", data=t)


def _list(args: dict) -> ToolResult:
    status = (args.get("status") or "").strip().lower()
    kind = (args.get("kind") or "").strip().lower() or None
    try:
        if status in ("", "open"):
            items = _db().list_tasks(open_only=True, kind=kind)
        else:
            items = _db().list_tasks(status=status, kind=kind)
    except (ValueError, RuntimeError) as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    if not items:
        return ToolResult(ok=True, content="No tasks.", data=[])
    return ToolResult(ok=True, content="Tasks:\n" + "\n".join(fmt(t) for t in items), data=items)


def _update(args: dict) -> ToolResult:
    tid = _id(args)
    if tid is None:
        return ToolResult(ok=False, content="", error="a numeric task id is required")
    fields: dict = {}
    if args.get("status"):
        fields["status"] = str(args["status"]).strip().lower()
    if args.get("notes") is not None:
        fields["detail"] = str(args["notes"])
    if args.get("draft") is not None:
        fields["draft"] = str(args["draft"])
    if "due" in args:
        fields["due_at"] = parse_due(args.get("due"))
    from namma_agent.core.proactive_store import TaskDoneByAgent
    try:
        t = _db().update_task(tid, by_user=False, **fields)
    except TaskDoneByAgent:
        return ToolResult(ok=False, content="", error=(
            "Only the user marks a task done. Ask them, or use complete_task — it asks "
            "them to approve."))
    except (LookupError, ValueError, RuntimeError) as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    return ToolResult(ok=True, content="Updated " + fmt(t), data=t)


def _complete(args: dict) -> ToolResult:
    tid = _id(args)
    if tid is None:
        return ToolResult(ok=False, content="", error="a numeric task id is required")
    try:
        # Destructive: this only runs once the user approved it — their say-so.
        t = _db().update_task(tid, by_user=True, status="done")
    except (LookupError, ValueError, RuntimeError) as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    return ToolResult(ok=True, content=f"Completed task #{tid}: {t['title']}", data=t)


def _remove(args: dict) -> ToolResult:
    tid = _id(args)
    if tid is None:
        return ToolResult(ok=False, content="", error="a numeric task id is required")
    try:
        ok = _db().delete_task(tid)
    except RuntimeError as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    if not ok:
        return ToolResult(ok=False, content="", error=f"no task with id {tid}")
    return ToolResult(ok=True, content=f"Removed task #{tid}.")


def _propose_action(args: dict) -> ToolResult:
    title = (args.get("title") or "").strip()
    tool = (args.get("tool") or "").strip()
    if not title or not tool:
        return ToolResult(ok=False, content="", error="title and tool are required")
    action = {"tool": tool, "args": args.get("args") or {}}
    try:
        t = _db().add_task(title, detail=(args.get("why") or "").strip(), kind="draft",
                           status="waiting", source="agent",
                           category=(args.get("category") or "").strip().lower(),
                           draft=args.get("draft") or "", action=action)
    except (ValueError, RuntimeError) as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    note = "It waits in Tasks for the user's one-tap approve."
    if _ON_DRAFT is not None:
        try:
            out = _ON_DRAFT(t) or {}
            if out.get("ran"):
                note = f"Its category is set to run on its own: {out.get('result', 'done')}"
        except Exception as exc:  # noqa: BLE001 — the draft stays for the user
            note += f" (auto-run failed: {exc})"
    return ToolResult(ok=True, content=f"Drafted #{t['id']}: {title}. {note}", data=t)


def _undo_task(params: dict) -> dict:
    out = _remove({"id": params["id"]})
    return {"ok": out.ok, "message": out.content if out.ok else out.error}


def register(registry: ToolRegistry) -> None:
    # Phase 23.6: a task the agent added can be taken back for a day.
    from namma_agent.core import undo
    undo.undoer("task_remove", _undo_task)
    undo.compensate("add_task", lambda args, data: {
        "label": f"Remove task #{data['id']}: {str(data.get('title') or '')[:60]}",
        "kind": "task_remove", "params": {"id": int(data["id"])}, "window_s": 24 * 3600}
        if isinstance(data, dict) and data.get("id") else None)
    registry.register("add_task", (
        "Add a task to the user's Tasks inbox. Set proposed=true when you are "
        "suggesting it yourself (the user accepts or dismisses it); leave it false "
        "when the user asked for the task."), {
        "type": "object",
        "properties": {"title": {"type": "string"}, "notes": {"type": "string"},
                       "due": {"type": "string", "description": "ISO date or date-time"},
                       "proposed": {"type": "boolean"},
                       "draft": {"type": "string", "description": "a ready-to-send draft"}},
        "required": ["title"],
    }, _add)
    registry.register("list_tasks", "List tasks (default: open ones). status: open | proposed | "
                      "in_progress | waiting | done | dismissed; kind: task | follow_up | "
                      "commitment | draft.", {
        "type": "object",
        "properties": {"status": {"type": "string"}, "kind": {"type": "string"}},
    }, _list)
    registry.register("update_task", (
        "Progress a task: status proposed | in_progress | waiting | dismissed, notes, "
        "draft, due. You can't mark a task done — only the user can (complete_task asks "
        "them)."), {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "status": {"type": "string"},
                       "notes": {"type": "string"}, "draft": {"type": "string"},
                       "due": {"type": "string"}},
        "required": ["id"],
    }, _update)
    registry.register("complete_task", "Mark a task done. Asks the user to approve — only "
                      "they mark tasks done.", {
        "type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"],
    }, _complete, destructive=True)
    registry.register("remove_task", "Delete a task by id (asks the user first).", {
        "type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"],
    }, _remove, destructive=True)
    registry.register("propose_action", (
        "Draft an action for the user to approve with one tap instead of doing it: "
        "e.g. a reply email (tool gmail_send with its args). It waits in Tasks; nothing "
        "runs until the user approves, unless they set its category to run on its own."), {
        "type": "object",
        "properties": {"title": {"type": "string"},
                       "tool": {"type": "string", "description": "the tool to run on approve"},
                       "args": {"type": "object"},
                       "category": {"type": "string", "description": "e.g. receipts, replies"},
                       "why": {"type": "string"},
                       "draft": {"type": "string", "description": "human-readable preview"}},
        "required": ["title", "tool"],
    }, _propose_action)
