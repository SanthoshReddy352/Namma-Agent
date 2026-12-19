"""Single-database memory for Namma Agent.

One SQLite file replaces v1's 8 stores + ChromaDB + Mem0. Four tables:

  * ``sessions`` — conversation sessions
  * ``turns``    — per-role messages (user/assistant) = conversation history
  * ``facts``    — key/value facts about the user (+ ``facts_fts`` FTS5 search)
  * ``audit``    — tool execution log

The model's context window handles relevance; FTS5 covers keyword recall. No
embeddings, no vector DB, no separate stores.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

# one strictly-increasing clock for every table (see memory_rooms._now)
from namma_agent.core.automation_store import AUTOMATION_SCHEMA, AutomationRunsMixin
from namma_agent.core.memory_rooms import ROOMS_MIGRATIONS, ROOMS_SCHEMA, RoomsStoreMixin, _now
from namma_agent.core.proactive_store import PROACTIVE_SCHEMA, ProactiveStoreMixin

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id          TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    persona     TEXT DEFAULT 'core',
    summary     TEXT
);

CREATE TABLE IF NOT EXISTS turns (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    role        TEXT NOT NULL,            -- 'user' | 'assistant'
    content     TEXT NOT NULL,
    tools_used  TEXT,                     -- JSON array of tool names
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS facts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    key         TEXT UNIQUE NOT NULL,
    value       TEXT NOT NULL,
    category    TEXT DEFAULT 'general',
    confidence  REAL DEFAULT 1.0,
    updated_at  TEXT NOT NULL
);

-- Standalone FTS5 index (rowid mirrors facts.id; synced manually in save_fact).
CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(key, value);

-- Standalone FTS5 index over turns (rowid mirrors turns.id; synced in add_turn)
-- for cross-session keyword recall. Backfilled on init if empty.
CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(content);

CREATE TABLE IF NOT EXISTS audit (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      TEXT,
    tool_name       TEXT NOT NULL,
    args            TEXT,
    result_summary  TEXT,
    success         INTEGER DEFAULT 1,
    created_at      TEXT NOT NULL
);

-- Projects: named workspaces with their own dedicated (layered) memory.
CREATE TABLE IF NOT EXISTS projects (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    description  TEXT DEFAULT '',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    archived     INTEGER DEFAULT 0
);

-- Learning Room topics. The teacher agent owns a learning path (plan = modules);
-- each module gets its own kind='learning' session (its chat thread). `insights`
-- holds the model's running analysis of the learner (score + analytical prompt).
CREATE TABLE IF NOT EXISTS learning_topics (
    id           TEXT PRIMARY KEY,
    session_id   TEXT NOT NULL,           -- the topic's "overview" session
    title        TEXT NOT NULL,
    depth        TEXT DEFAULT 'solid',
    plan         TEXT,                    -- JSON array of modules [{id,title,summary,status,session_id}]
    progress     TEXT,                    -- JSON {done, total, current_module}
    insights     TEXT,                    -- JSON {understanding, analysis, strengths, gaps}
    status       TEXT DEFAULT 'active',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

-- Quiz results (feed the insights / understanding score).
CREATE TABLE IF NOT EXISTS learning_quizzes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id     TEXT NOT NULL,
    module_id    TEXT,
    question     TEXT NOT NULL,
    correct      INTEGER DEFAULT 0,       -- 1 if answered correctly
    user_answer  TEXT,
    created_at   TEXT NOT NULL
);

-- Artifacts produced while teaching (diagrams / images / simulations) per topic.
CREATE TABLE IF NOT EXISTS learning_artifacts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id     TEXT NOT NULL,
    module_id    TEXT,
    kind         TEXT NOT NULL,           -- 'diagram' | 'image' | 'simulation'
    title        TEXT,
    url          TEXT NOT NULL,
    created_at   TEXT NOT NULL
);

-- Project documents (multi-document RAG): per-file metadata + screening status.
-- status: 'ready' (indexed, retrievable) | 'flagged' (indexed, quarantined out of
-- retrieval until trusted) | 'trusted' (user overrode a flag) | 'error'.
CREATE TABLE IF NOT EXISTS project_documents (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL,
    name         TEXT NOT NULL,
    path         TEXT NOT NULL,
    bytes        INTEGER DEFAULT 0,
    status       TEXT DEFAULT 'ready',
    flag_reasons TEXT,                    -- JSON array of screening hits
    chunk_count  INTEGER DEFAULT 0,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_project_documents ON project_documents(project_id);

-- Retrieval chunks: structure-aware slices of each document, indexed for BM25
-- keyword retrieval (doc_chunks_fts rowid mirrors doc_chunks.id).
CREATE TABLE IF NOT EXISTS doc_chunks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id      TEXT NOT NULL,
    project_id  TEXT NOT NULL,
    position    INTEGER NOT NULL,
    section     TEXT DEFAULT '',
    content     TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS doc_chunks_fts USING fts5(content, section);
CREATE INDEX IF NOT EXISTS idx_doc_chunks_doc ON doc_chunks(doc_id, position);

-- Dedicated memory for a project or learning topic (scope_type + scope_id).
CREATE TABLE IF NOT EXISTS scope_memory (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_type   TEXT NOT NULL,           -- 'project' | 'learning'
    scope_id     TEXT NOT NULL,
    content      TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS scope_memory_fts USING fts5(content);

-- One row per model call (core/usage.py): chat-loop steps AND background work
-- (compaction, memory writer, titles, summaries, watcher gate, ...).
CREATE TABLE IF NOT EXISTS usage_log (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at         TEXT NOT NULL,
    session_id         TEXT,
    kind               TEXT NOT NULL,
    step               INTEGER DEFAULT 0,
    provider           TEXT,
    model              TEXT,
    input_tokens       INTEGER DEFAULT 0,
    output_tokens      INTEGER DEFAULT 0,
    cache_read_tokens  INTEGER DEFAULT 0,
    cache_write_tokens INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_usage_created ON usage_log(created_at);

-- Delegation runtime (core/delegation.py): one row per sub-agent run —
-- delegate_task children (incl. fan-out and nested orchestrator children) and
-- background tasks. ``meta`` holds the spec (toolsets, skills, budget, context).
CREATE TABLE IF NOT EXISTS subagent_runs (
    id               TEXT PRIMARY KEY,
    parent_id        TEXT,
    root_id          TEXT,
    kind             TEXT NOT NULL,            -- 'delegate' | 'background'
    role             TEXT NOT NULL,            -- 'leaf' | 'orchestrator'
    depth            INTEGER NOT NULL DEFAULT 1,
    name             TEXT,
    goal             TEXT NOT NULL,
    status           TEXT NOT NULL,
    exit_reason      TEXT,
    summary          TEXT,
    truncated        INTEGER DEFAULT 0,
    error            TEXT,
    session_id       TEXT,                     -- the parent chat
    child_session_id TEXT,                     -- the run's own hidden transcript
    tools_used       TEXT,
    steps            INTEGER DEFAULT 0,
    meta             TEXT,
    created_at       TEXT NOT NULL,
    started_at       TEXT,
    finished_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_session ON subagent_runs(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_runs_parent ON subagent_runs(parent_id);
CREATE INDEX IF NOT EXISTS idx_usage_session ON usage_log(session_id, id);

CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id, id);
CREATE INDEX IF NOT EXISTS idx_audit_tool ON audit(tool_name);
CREATE INDEX IF NOT EXISTS idx_scope_memory ON scope_memory(scope_type, scope_id);
"""

# Columns added to `sessions` after its original release (v2). Applied idempotently
# on every open so older databases pick them up (sqlite errors if already present).
_SESSION_MIGRATIONS = [
    "ALTER TABLE sessions ADD COLUMN title TEXT",
    "ALTER TABLE sessions ADD COLUMN project_id TEXT",
    "ALTER TABLE sessions ADD COLUMN kind TEXT DEFAULT 'chat'",
    "ALTER TABLE sessions ADD COLUMN meta TEXT",
    # The model profile id this session is bound to (model switching = new session).
    "ALTER TABLE sessions ADD COLUMN model TEXT",
    # Rolling context compaction: a running summary of the turns that have fallen
    # off the history window, and the highest turn id it covers.
    "ALTER TABLE sessions ADD COLUMN compact_summary TEXT",
    "ALTER TABLE sessions ADD COLUMN compact_upto INTEGER DEFAULT 0",
    "ALTER TABLE learning_topics ADD COLUMN insights TEXT",
    "ALTER TABLE learning_topics ADD COLUMN preferences TEXT",
    # Full quiz payloads (not just question + right/wrong) so the dashboard can
    # show options/answer/explanation, and answered cards survive a reload.
    "ALTER TABLE learning_quizzes ADD COLUMN quiz_uid TEXT",
    "ALTER TABLE learning_quizzes ADD COLUMN options TEXT",
    "ALTER TABLE learning_quizzes ADD COLUMN answer_index INTEGER",
    "ALTER TABLE learning_quizzes ADD COLUMN picked_index INTEGER",
    "ALTER TABLE learning_quizzes ADD COLUMN explanation TEXT",
    # Per-turn stats (time-to-first-token + token count) so they persist across
    # reloads, shown in the message footer. JSON: {"ttft": float, "tokens": int}.
    "ALTER TABLE turns ADD COLUMN meta TEXT",
    # Phase 15.4: every model call of one user prompt (sub-agents included) shares
    # a turn id; a sub-agent's calls also carry its run id.
    "ALTER TABLE usage_log ADD COLUMN turn_id TEXT",
    "ALTER TABLE usage_log ADD COLUMN run_id TEXT",
    # Phase 17.7: why the action gate allowed, asked about or blocked each call —
    # outcome, level, matched rule, the user's authorizing quote, taint hits —
    # and the automation run (Phase 16) it happened in.
    "ALTER TABLE audit ADD COLUMN decision TEXT",
    "ALTER TABLE audit ADD COLUMN run_id TEXT",
]


def _json_or_none(text):
    if not text:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


#: Tools whose calls are bookkeeping, not actions worth recalling next turn.
_TRACE_SKIP = {"update_todos", "use_skill", "tool_search", "tool_describe", "ui_guide"}
#: Argument keys that identify WHAT a tool acted on, in priority order.
_TRACE_KEYS = ("path", "src", "dst", "dest", "name", "title", "query", "url", "command",
               "text", "to", "id", "when", "goal")


def action_record(steps: list) -> str:
    """One compact line per real tool call: ``tool(key=value) → ok: summary``."""
    lines = []
    for st in steps:
        if not isinstance(st, dict) or st.get("kind") != "tool":
            continue
        tool = st.get("tool") or "?"
        if tool in _TRACE_SKIP:
            continue
        args = st.get("args") if isinstance(st.get("args"), dict) else {}
        shown = []
        for k in _TRACE_KEYS:
            v = args.get(k)
            if v in (None, "", [], {}):
                continue
            v = str(v).replace("\n", " ")
            shown.append(f"{k}={v[:100] + '…' if len(v) > 100 else v}")
            if len(shown) == 2:
                break
        summary = str(st.get("summary") or "").replace("\n", " ")[:120]
        state = st.get("state") or "?"
        lines.append(f"- {tool}({', '.join(shown)}) → {state}" + (f": {summary}" if summary else ""))
        if len(lines) >= 12:
            lines.append("- …")
            break
    if not lines:
        return ""
    return "[actions: tools that really ran in this turn]\n" + "\n".join(lines)


#: Argument keys that name a local file, checked for changes when a saved tool
#: result is replayed on a later turn (Phase 15.3).
_CARRY_PATH_KEYS = ("path", "file_path", "file")


def _carry_label(entry: dict) -> str:
    args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
    shown = []
    for k in _TRACE_KEYS:
        v = args.get(k)
        if v in (None, "", [], {}):
            continue
        v = str(v).replace("\n", " ")
        shown.append(f"{k}={v[:160] + '…' if len(v) > 160 else v}")
        if len(shown) == 2:
            break
    return f"{entry.get('tool') or '?'}({', '.join(shown)})"


def _carry_freshness(entry: dict) -> str:
    """'' when the file a saved result came from is unchanged (or unknown), else a
    short marker telling the model to re-read it."""
    mtime = entry.get("mtime")
    args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
    path = next((args.get(k) for k in _CARRY_PATH_KEYS if args.get(k)), None)
    if mtime is None or not path:
        return ""
    try:
        now = os.path.getmtime(os.path.expanduser(str(path)))
    except OSError:
        return " — NOTE: this file no longer exists at that path"
    if abs(now - float(mtime)) > 1e-6:
        return " — NOTE: the file CHANGED after this was read; re-read it before relying on it"
    return ""


def _has_subagents(meta: dict) -> bool:
    """A saved turn whose footer includes sub-agent calls (its by_kind has more than
    the turn's own loop and the background work it caused)."""
    by_kind = meta.get("by_kind") or {}
    return "delegate" in by_kind


def carry_block(carry: list, budget: int, kept: Optional[list] = None) -> tuple[str, int]:
    """Render one turn's saved tool results (Phase 15.3) within ``budget`` chars.

    Returns ``(text, chars_used)``. Entries are kept in the order they ran until one
    no longer fits; the rest are counted so the model knows to re-run them if it
    needs them. Results of files that changed since are flagged, never hidden."""
    if not carry or budget <= 0:
        return "", 0
    parts: list[str] = []
    used = 0
    dropped: list[dict] = []
    for entry in carry:
        if not isinstance(entry, dict):
            continue
        output = str(entry.get("output") or "")
        if not output:
            continue
        piece = f"### {_carry_label(entry)}{_carry_freshness(entry)}\n{output}"
        if dropped or used + len(piece) > budget:
            dropped.append(entry)
            continue
        parts.append(piece)
        used += len(piece)
        if kept is not None:
            kept.append(entry)
    if not parts:
        return "", 0
    head = ("[tool results from this turn — still in your context. Reuse them instead of "
            "running the same tools again; re-run one only if it is marked CHANGED, was "
            "cut off, or you need something it doesn't contain]")
    tail = "\n" + carry_evicted_note(dropped, partial=True) if dropped else ""
    text = head + "\n" + "\n\n".join(parts) + tail
    return text, used


#: How many dropped results a note names before it just counts the rest.
_EVICTED_NAMED = 12


def carry_evicted_note(entries: list, partial: bool = False) -> str:
    """Name the tool results of a turn that no longer fit the carry budget (BUG-26).

    A bare count ("3 more results were not kept — re-run them") pushed the model
    to read everything again. Naming what was read, and pointing at the answer that
    already summarises it, lets it re-run only what the new question needs."""
    entries = [e for e in (entries or []) if isinstance(e, dict) and e.get("output")]
    if not entries:
        return ""
    named = [_carry_label(e) + _carry_freshness(e) for e in entries[:_EVICTED_NAMED]]
    more = len(entries) - len(named)
    listing = "; ".join(named) + (f"; and {more} more" if more else "")
    lead = ("[also ran this turn, results no longer in your context" if partial else
            "[this turn's tool results are no longer in your context")
    return (f"{lead}: {listing}. The reply above is what you concluded from them: "
            "answer from it when it covers the question, and re-run only the ones "
            "whose exact content this question needs]")


def changed_since_read(entries: list) -> list[str]:
    """Paths among replayed results whose file changed or vanished since it was
    read; the turn's new message names them, since the replayed copy itself stays
    byte-identical for the prompt cache."""
    out: list[str] = []
    for e in entries:
        if not e.get("verbatim") or not _carry_freshness(e):
            continue
        args = e.get("args") if isinstance(e.get("args"), dict) else {}
        path = next((str(args[k]) for k in _CARRY_PATH_KEYS if args.get(k)), "")
        if path and path not in out:
            out.append(path)
    return out


def _wire_messages(wire: list) -> list[dict]:
    """Saved turn messages back in the agent's own message shape."""
    from namma_agent.core.providers.base import ToolCall
    out = []
    for m in wire:
        msg = {k: v for k, v in m.items() if k != "tool_calls"}
        if m.get("tool_calls"):
            msg["tool_calls"] = [ToolCall(id=tc.get("id", ""), name=tc.get("name", ""),
                                          args=tc.get("args") or {})
                                 for tc in m["tool_calls"]]
        out.append(msg)
    return out


def study_block(notes: list) -> str:
    """The "files you already studied" block (Phase 15.3) from saved notes, oldest
    first. Each note is ``{"files": [...], "when": "...", "summary": "..."}``."""
    lines = []
    for n in notes:
        files = [str(f) for f in (n.get("files") or []) if f][:40]
        if not files:
            continue
        more = len(n.get("files") or []) - len(files)
        lines.append(f"- {n.get('when') or 'earlier'}: read {len(files) + max(more, 0)} file(s): "
                     + ", ".join(files) + (f" (+{more} more)" if more > 0 else ""))
        if n.get("summary"):
            lines.append(f"  What you concluded then: {str(n['summary'])[:600]}")
    if not lines:
        return ""
    return ("FILES YOU ALREADY STUDIED IN THIS CHAT (kept even when older messages are "
            "summarised). Answer from what you learned; re-read a file only if the "
            "question needs a detail you no longer have, or it may have changed:\n"
            + "\n".join(lines))


# Sidebar label for a chat that has started but has no reply (or title) yet.
UNTITLED_SESSION = "Untitled session"

class Database(RoomsStoreMixin, AutomationRunsMixin, ProactiveStoreMixin):
    """Thread-safe single-connection SQLite store."""

    def __init__(self, path: str = "data/namma_agent.db"):
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self.conn.executescript(_SCHEMA)
            self.conn.executescript(ROOMS_SCHEMA)
            self.conn.executescript(AUTOMATION_SCHEMA)
            self.conn.executescript(PROACTIVE_SCHEMA)
            self.conn.commit()
            self.migrate_proactive()
            self._migrate_sessions()
            self._backfill_turns_fts()

    def _migrate_sessions(self) -> None:
        """Add post-release `sessions` columns idempotently (projects/learning)."""
        for stmt in [*_SESSION_MIGRATIONS, *ROOMS_MIGRATIONS]:
            try:
                self.conn.execute(stmt)
            except sqlite3.OperationalError:
                pass  # column already exists
        # Index on the newly-added project_id (created after the column exists).
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_project ON sessions(project_id)")
        self.conn.commit()

    def _backfill_turns_fts(self) -> None:
        """Populate turns_fts from existing turns the first time it appears
        (e.g. on a database created before the index existed)."""
        n_fts = self.conn.execute("SELECT count(*) AS c FROM turns_fts").fetchone()["c"]
        n_turns = self.conn.execute("SELECT count(*) AS c FROM turns").fetchone()["c"]
        if n_fts == 0 and n_turns > 0:
            rows = self.conn.execute("SELECT id, content FROM turns").fetchall()
            self.conn.executemany(
                "INSERT INTO turns_fts (rowid, content) VALUES (?,?)",
                [(r["id"], r["content"]) for r in rows],
            )
            self.conn.commit()

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # -- sessions ----------------------------------------------------------

    def create_session(self, persona: str = "core",
                        model: Optional[str] = None) -> str:
        sid = str(uuid.uuid4())
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT INTO sessions (id, created_at, updated_at, persona, model) "
                "VALUES (?,?,?,?,?)",
                (sid, now, now, persona, model or None),
            )
            self.conn.commit()
        return sid

    def set_session_model(self, session_id: str, model: Optional[str]) -> None:
        """Bind a session to a model profile id (its 'brain' for every turn)."""
        with self._lock:
            self.conn.execute(
                "UPDATE sessions SET model=? WHERE id=?", (model or None, session_id)
            )
            self.conn.commit()

    def touch_session(self, session_id: str) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE sessions SET updated_at=? WHERE id=?", (_now(), session_id)
            )
            self.conn.commit()

    # -- turns -------------------------------------------------------------

    def add_turn(self, session_id: str, role: str, content: str,
                 tools_used: Optional[list[str]] = None,
                 meta: Optional[dict] = None) -> int:
        """Append a turn; returns its row id (message actions address turns by it)."""
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO turns (session_id, role, content, tools_used, meta, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (session_id, role, content, json.dumps(tools_used or []),
                 json.dumps(meta) if meta else None, _now()),
            )
            # Only real conversation enters the search index — UI-only turns
            # (persisted quiz cards) would surface as JSON noise in recall.
            if role in ("user", "assistant"):
                self.conn.execute(
                    "INSERT INTO turns_fts (rowid, content) VALUES (?,?)",
                    (cur.lastrowid, content),
                )
            self.conn.commit()
            turn_id = int(cur.lastrowid)
        self.touch_session(session_id)
        return turn_id

    # -- message actions (Phase 4: regenerate / edit / branch / delete) ---------

    def turn_exists(self, session_id: str, turn_id: int) -> bool:
        """Whether a turn row is still there (a regenerate / edit may have rewound
        the chat past it while its turn was still winding down)."""
        with self._lock:
            row = self.conn.execute("SELECT 1 FROM turns WHERE session_id=? AND id=?",
                                    (session_id, int(turn_id))).fetchone()
        return row is not None

    def delete_turn(self, session_id: str, turn_id: int) -> bool:
        with self._lock:
            cur = self.conn.execute("DELETE FROM turns WHERE session_id=? AND id=?",
                                    (session_id, int(turn_id)))
            if cur.rowcount:
                self.conn.execute("DELETE FROM turns_fts WHERE rowid=?", (int(turn_id),))
            self.conn.commit()
        return cur.rowcount > 0

    def delete_turns_from(self, session_id: str, turn_id: int) -> int:
        """Delete ``turn_id`` and every later turn of the session (regenerate /
        edit-and-resend rewind the chat to that point). A rolling-compaction
        summary that covered the removed turns is dropped too."""
        with self._lock:
            ids = [r["id"] for r in self.conn.execute(
                "SELECT id FROM turns WHERE session_id=? AND id>=?",
                (session_id, int(turn_id))).fetchall()]
            if ids:
                self.conn.executemany("DELETE FROM turns_fts WHERE rowid=?", [(i,) for i in ids])
                self.conn.execute("DELETE FROM turns WHERE session_id=? AND id>=?",
                                  (session_id, int(turn_id)))
                self.conn.execute(
                    "UPDATE sessions SET compact_summary=NULL, compact_upto=0 "
                    "WHERE id=? AND compact_upto>=?", (session_id, int(turn_id)))
            self.conn.commit()
        return len(ids)

    def branch_session(self, session_id: str, upto_turn_id: int) -> Optional[str]:
        """A new chat holding a copy of this one up to (and including)
        ``upto_turn_id`` — same kind, project, model and persona."""
        src = self.get_session(session_id)
        if not src:
            return None
        with self._lock:
            rows = self.conn.execute(
                "SELECT role, content, tools_used, meta, created_at FROM turns "
                "WHERE session_id=? AND id<=? ORDER BY id",
                (session_id, int(upto_turn_id))).fetchall()
        if not rows:
            return None
        new_id = self.create_session_in(project_id=src.get("project_id"),
                                        kind=src.get("kind") or "chat",
                                        persona=src.get("persona") or "core")
        if src.get("model"):
            self.set_session_model(new_id, src["model"])
        title = (src.get("title") or "").strip()
        with self._lock:
            self.conn.execute("UPDATE sessions SET title=? WHERE id=?",
                              (f"↳ {title}" if title else "↳ Branch", new_id))
            for r in rows:
                cur = self.conn.execute(
                    "INSERT INTO turns (session_id, role, content, tools_used, meta, created_at) "
                    "VALUES (?,?,?,?,?,?)",
                    (new_id, r["role"], r["content"], r["tools_used"], r["meta"], r["created_at"]))
                if r["role"] in ("user", "assistant"):
                    self.conn.execute("INSERT INTO turns_fts (rowid, content) VALUES (?,?)",
                                      (cur.lastrowid, r["content"]))
            self.conn.commit()
        return new_id

    def recent_turns(self, session_id: str, limit: int = 12,
                     with_actions: bool = False, carry_chars: int = 0,
                     working_set: Optional[list] = None,
                     verbatim: bool = False) -> list[dict]:
        """Return the last ``limit`` turns in chronological order. Only real
        conversation roles — UI-only turns (e.g. persisted 'quiz' cards) never
        enter the model's message history.

        Empty assistant turns are dropped: a row with no content and no tool
        calls (the trace of an interrupted/failed turn) would translate into an
        assistant message the providers reject ("content or tool_calls must be
        set").

        ``with_actions`` appends an ``[actions: …]`` record of the tools each
        assistant turn really ran (from its persisted steps), so a follow-up
        ("undo that", "delete the folder") knows WHAT was done and WHERE — the
        final text alone often omits paths, and the honesty rule otherwise makes
        the model distrust its own earlier claims.

        ``carry_chars`` (Phase 15.3) replays the saved tool RESULTS of the newest
        assistant turns, newest first, within that many characters. Without it a
        follow-up question had only the previous reply's summary and re-read every
        file it had just read (owner report, 2026-12-12).

        ``working_set``, when given, receives every replayed entry with a
        ``replies_ago`` count, so the agent can answer a repeat read from it.

        ``verbatim`` replays a turn's saved messages exactly as they were sent
        (its user message, tool calls and tool results) when they fit the carry
        budget, so the provider's prompt cache still holds them. Callers pass it
        only when the model is given tools (tool messages need them)."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT role, content, meta FROM turns WHERE session_id=? "
                "AND role IN ('user','assistant') ORDER BY id DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        # Carry budget is spent newest turn first (rows are newest-first here).
        carried: dict[int, str] = {}
        replayed: dict[int, list] = {}
        if with_actions and carry_chars > 0:
            left = int(carry_chars)
            for i, r in enumerate(rows):
                if r["role"] != "assistant" or not r["meta"]:
                    continue
                try:
                    meta = json.loads(r["meta"]) or {}
                    carry = meta.get("carry") or []
                    wire = meta.get("wire") or []
                except (ValueError, TypeError, AttributeError):
                    carry, wire = [], []
                replies_ago = sum(1 for x in rows[:i + 1] if x["role"] == "assistant")
                size = sum(len(str(m.get("content") or "")) for m in wire)
                if verbatim and wire and size <= left and (r["content"] or "").strip():
                    replayed[i] = wire
                    left -= size
                    if working_set is not None:
                        working_set.extend({**e, "replies_ago": replies_ago,
                                            "verbatim": True} for e in carry)
                    continue
                kept: list = []
                text, used = carry_block(carry, left, kept)
                if working_set is not None:
                    working_set.extend({**e, "replies_ago": replies_ago} for e in kept)
                if not text:
                    # Out of budget (BUG-26): name what was read instead of leaving
                    # only the [actions] record, which read as "go read it again".
                    text, used = carry_evicted_note(carry), 0
                if text:
                    carried[i] = text
                    left -= used
        turns = []
        for i in range(len(rows) - 1, -1, -1):
            r = rows[i]
            if r["role"] == "assistant" and not (r["content"] or "").strip():
                continue
            content = r["content"]
            if i in replayed:
                if turns and turns[-1]["role"] == "user":
                    turns.pop()          # replaced by the message as it was sent
                turns.extend(_wire_messages(replayed[i]))
                turns.append({"role": "assistant", "content": content})
                continue
            if with_actions and r["role"] == "assistant" and r["meta"]:
                try:
                    steps = (json.loads(r["meta"]) or {}).get("steps") or []
                except (ValueError, TypeError, AttributeError):
                    steps = []
                record = action_record(steps)
                if record:
                    content = f"{content}\n\n{record}"
                if i in carried:
                    content = f"{content}\n\n{carried[i]}"
            turns.append({"role": r["role"], "content": content})
        return turns

    # -- rolling context compaction -----------------------------------------

    def get_compaction(self, session_id: str) -> dict:
        """The session's rolling summary of evicted history: {summary, upto}."""
        with self._lock:
            row = self.conn.execute(
                "SELECT compact_summary, compact_upto FROM sessions WHERE id=?",
                (session_id,)).fetchone()
        if not row:
            return {"summary": "", "upto": 0}
        return {"summary": row["compact_summary"] or "",
                "upto": int(row["compact_upto"] or 0)}

    def set_compaction(self, session_id: str, summary: str, upto: int) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE sessions SET compact_summary=?, compact_upto=? WHERE id=?",
                (summary.strip(), int(upto), session_id))
            self.conn.commit()

    def evicted_turns(self, session_id: str, window: int,
                      after_id: int = 0) -> list[dict]:
        """Conversation turns that have fallen OFF the recent-history window (the
        newest ``window`` rows) and are newer than ``after_id`` — i.e. what the
        rolling summary hasn't covered yet. Chronological order, with ids."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, role, content FROM turns WHERE session_id=? "
                "AND role IN ('user','assistant') AND id > ? "
                "ORDER BY id DESC LIMIT -1 OFFSET ?",
                (session_id, int(after_id), max(0, int(window)))).fetchall()
        return [{"id": r["id"], "role": r["role"], "content": r["content"]}
                for r in reversed(rows)]

    # -- facts -------------------------------------------------------------

    def save_fact(self, key: str, value: str, category: str = "general") -> None:
        key = key.strip().lower()
        with self._lock:
            self.conn.execute(
                "INSERT INTO facts (key, value, category, updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
                "category=excluded.category, updated_at=excluded.updated_at",
                (key, value, category, _now()),
            )
            row = self.conn.execute("SELECT id FROM facts WHERE key=?", (key,)).fetchone()
            # Keep the FTS mirror in sync.
            self.conn.execute("DELETE FROM facts_fts WHERE rowid=?", (row["id"],))
            self.conn.execute(
                "INSERT INTO facts_fts (rowid, key, value) VALUES (?,?,?)",
                (row["id"], key, value),
            )
            self.conn.commit()

    def get_fact(self, key: str) -> Optional[str]:
        with self._lock:
            row = self.conn.execute(
                "SELECT value FROM facts WHERE key=?", (key.strip().lower(),)
            ).fetchone()
        return row["value"] if row else None

    def all_facts(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT key, value, category FROM facts ORDER BY key"
            ).fetchall()
        return [dict(r) for r in rows]

    def search_facts(self, query: str, limit: int = 10) -> list[dict]:
        query = (query or "").strip()
        if not query:
            return []
        with self._lock:
            try:
                rows = self.conn.execute(
                    "SELECT f.key, f.value, f.category FROM facts f "
                    "JOIN facts_fts ON f.id = facts_fts.rowid "
                    "WHERE facts_fts MATCH ? ORDER BY rank LIMIT ?",
                    (query, limit),
                ).fetchall()
            except sqlite3.OperationalError:
                # FTS rejects some punctuation; fall back to LIKE.
                like = f"%{query}%"
                rows = self.conn.execute(
                    "SELECT key, value, category FROM facts "
                    "WHERE key LIKE ? OR value LIKE ? LIMIT ?",
                    (like, like, limit),
                ).fetchall()
        return [dict(r) for r in rows]

    def delete_fact(self, key: str) -> bool:
        key = (key or "").strip().lower()
        with self._lock:
            row = self.conn.execute("SELECT id FROM facts WHERE key=?", (key,)).fetchone()
            if row is None:
                return False
            self.conn.execute("DELETE FROM facts_fts WHERE rowid=?", (row["id"],))
            self.conn.execute("DELETE FROM facts WHERE id=?", (row["id"],))
            self.conn.commit()
        return True

    def search_turns(self, query: str, limit: int = 10,
                     project_id: Optional[str] = None) -> list[dict]:
        """Cross-session keyword search over turns (FTS5, LIKE fallback). Pass
        ``project_id`` to search only the chats filed in one project."""
        query = (query or "").strip()
        if not query:
            return []
        scope_join, scope_where, scope_params = "", "", []
        if project_id:
            scope_join = "JOIN sessions s ON s.id = t.session_id "
            scope_where = "AND s.project_id=? "
            scope_params = [project_id]
        with self._lock:
            try:
                rows = self.conn.execute(
                    "SELECT t.session_id, t.role, t.content, t.created_at FROM turns t "
                    "JOIN turns_fts ON t.id = turns_fts.rowid "
                    f"{scope_join}"
                    f"WHERE turns_fts MATCH ? {scope_where}ORDER BY rank LIMIT ?",
                    (query, *scope_params, limit),
                ).fetchall()
            except sqlite3.OperationalError:
                like = f"%{query}%"
                rows = self.conn.execute(
                    "SELECT t.session_id, t.role, t.content, t.created_at FROM turns t "
                    f"{scope_join}"
                    f"WHERE t.content LIKE ? AND t.role IN ('user','assistant') "
                    f"{scope_where}ORDER BY t.id DESC LIMIT ?",
                    (like, *scope_params, limit),
                ).fetchall()
        return [dict(r) for r in rows]

    # -- session summaries (cross-session recall) --------------------------

    def count_turns(self, session_id: str) -> int:
        with self._lock:
            row = self.conn.execute(
                "SELECT count(*) AS c FROM turns WHERE session_id=?", (session_id,)
            ).fetchone()
        return int(row["c"])

    def study_notes(self, session_id: str, limit: int = 5) -> list[dict]:
        """The newest ``limit`` study notes of a chat (Phase 15.3), oldest first.
        Read from the turns table, so they outlive the message window and
        compaction."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT meta, created_at FROM turns WHERE session_id=? AND role='assistant' "
                "AND meta LIKE '%\"study\"%' ORDER BY id DESC LIMIT ?",
                (session_id, limit)).fetchall()
        notes = []
        for r in rows:
            try:
                note = (json.loads(r["meta"]) or {}).get("study")
            except (ValueError, TypeError, AttributeError):
                note = None
            if isinstance(note, dict) and note.get("files"):
                notes.append({**note, "when": note.get("when") or str(r["created_at"])[:16]})
        return list(reversed(notes))

    def session_turns(self, session_id: str, limit: int = 200) -> list[dict]:
        """All turns for a session in chronological order (for summarization and the
        UI history). Carries persisted per-turn stats (`meta`) and `tools_used` so a
        reloaded chat shows the same footer (time-to-first-token, tokens, tools used)."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, role, content, tools_used, meta, created_at FROM turns "
                "WHERE session_id=? ORDER BY id LIMIT ?",
                (session_id, limit),
            ).fetchall()
        out: list[dict] = []
        for r in rows:
            try:
                tools = json.loads(r["tools_used"]) if r["tools_used"] else []
            except (ValueError, TypeError):
                tools = []
            try:
                meta = json.loads(r["meta"]) if r["meta"] else None
            except (ValueError, TypeError):
                meta = None
            if isinstance(meta, dict) and meta.keys() & {"carry", "wire", "study"}:
                # Saved tool results are for the model's next turns, not the UI.
                meta = {k: v for k, v in meta.items()
                        if k not in ("carry", "wire", "study")} or None
            out.append({"id": r["id"], "role": r["role"], "content": r["content"], "tools_used": tools,
                        "meta": meta, "created_at": r["created_at"]})
        return out

    def turns_since(self, cutoff_iso: str, limit: int = 5000) -> list[dict]:
        """Every turn (all sessions) created at/after ``cutoff_iso``, in insert
        order — the self-review's mining window. Stored timestamps are ISO UTC,
        so the comparison is lexicographic."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT session_id, role, content, tools_used, created_at "
                "FROM turns WHERE created_at >= ? ORDER BY id LIMIT ?",
                (cutoff_iso, max(1, int(limit))),
            ).fetchall()
        out: list[dict] = []
        for r in rows:
            try:
                tools = json.loads(r["tools_used"]) if r["tools_used"] else []
            except (ValueError, TypeError):
                tools = []
            out.append({"session_id": r["session_id"], "role": r["role"],
                        "content": r["content"], "tools_used": tools,
                        "created_at": r["created_at"]})
        return out

    def set_session_summary(self, session_id: str, summary: str) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE sessions SET summary=?, updated_at=? WHERE id=?",
                (summary, _now(), session_id),
            )
            self.conn.commit()

    def get_session_summary(self, session_id: str) -> Optional[str]:
        with self._lock:
            row = self.conn.execute(
                "SELECT summary FROM sessions WHERE id=?", (session_id,)
            ).fetchone()
        return row["summary"] if row and row["summary"] else None

    def unsummarized_sessions(self, exclude: Optional[str] = None,
                              project_id: Optional[str] = None) -> list[str]:
        """Session ids that have turns but no summary yet (oldest first). Pass
        ``project_id`` to restrict to one project's chats."""
        where = ["(s.summary IS NULL OR s.summary='')",
                 "EXISTS (SELECT 1 FROM turns t WHERE t.session_id=s.id)"]
        params: list = []
        if project_id:
            where.append("s.project_id=?")
            params.append(project_id)
        with self._lock:
            rows = self.conn.execute(
                f"SELECT s.id FROM sessions s WHERE {' AND '.join(where)} ORDER BY s.created_at",
                tuple(params),
            ).fetchall()
        return [r["id"] for r in rows if r["id"] != exclude]

    def list_sessions(self, limit: int = 50, project_id: Optional[str] = None,
                      include_learning: bool = False) -> list[dict]:
        """Recent chat sessions for the sidebar: id, timestamps, a title, summary,
        project_id. Title: the user's rename or the model's auto-title; a chat
        still waiting for its first reply is "Untitled session" (so it shows up
        the moment it starts); otherwise the first user message. Learning-Room
        sessions are excluded unless ``include_learning``; pass ``project_id`` to
        list only one project's chats (use the sentinel ``""`` for unfiled chats)."""
        where = ["EXISTS (SELECT 1 FROM turns t WHERE t.session_id=s.id)"]
        params: list = []
        if not include_learning:
            where.append("(s.kind IS NULL OR s.kind='chat')")
        if project_id is not None:
            if project_id == "":
                where.append("(s.project_id IS NULL OR s.project_id='')")
            else:
                where.append("s.project_id=?")
                params.append(project_id)
        params.append(limit)
        with self._lock:
            rows = self.conn.execute(
                "SELECT s.id, s.created_at, s.updated_at, s.summary, s.project_id, s.model, s.title AS custom_title, "
                "(SELECT t.content FROM turns t WHERE t.session_id=s.id AND t.role='user' "
                " ORDER BY t.id LIMIT 1) AS first_msg, "
                "EXISTS (SELECT 1 FROM turns t WHERE t.session_id=s.id AND t.role='assistant') AS answered "
                "FROM sessions s "
                f"WHERE {' AND '.join(where)} "
                "ORDER BY s.updated_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            custom = (d.pop("custom_title", None) or "").strip()
            first = (d.pop("first_msg", None) or "").strip()
            answered = bool(d.pop("answered", 0))
            d["pending"] = not answered
            title = custom or (first if answered else UNTITLED_SESSION)
            d["title"] = (title[:60] + "…") if len(title) > 60 else (title or "New chat")
            out.append(d)
        return out

    # -- session metadata (rename / project / scope lookup) ----------------

    def get_session(self, session_id: str) -> Optional[dict]:
        """Row for a session: kind/project_id/title/meta (for scoped prompts)."""
        with self._lock:
            row = self.conn.execute(
                "SELECT id, created_at, updated_at, persona, summary, title, project_id, kind, meta, model "
                "FROM sessions WHERE id=?", (session_id,)
            ).fetchone()
        return dict(row) if row else None

    def rename_session(self, session_id: str, title: str) -> bool:
        title = (title or "").strip()[:120]
        with self._lock:
            cur = self.conn.execute(
                "UPDATE sessions SET title=?, updated_at=? WHERE id=?",
                (title or None, _now(), session_id),
            )
            self.conn.commit()
        return cur.rowcount > 0

    def set_auto_title(self, session_id: str, title: str) -> bool:
        """Set a model-generated title, but only if the user hasn't named the chat
        (preserves manual renames). Returns True if it actually set one."""
        title = (title or "").strip()[:80]
        if not title:
            return False
        with self._lock:
            cur = self.conn.execute(
                "UPDATE sessions SET title=? WHERE id=? AND (title IS NULL OR title='')",
                (title, session_id),
            )
            self.conn.commit()
        return cur.rowcount > 0

    def set_session_project(self, session_id: str, project_id: Optional[str]) -> bool:
        """File a chat into a project (or unfile with ``None``/``''``)."""
        with self._lock:
            cur = self.conn.execute(
                "UPDATE sessions SET project_id=?, updated_at=? WHERE id=?",
                (project_id or None, _now(), session_id),
            )
            self.conn.commit()
        return cur.rowcount > 0

    def create_session_in(self, project_id: Optional[str] = None, kind: str = "chat",
                          persona: str = "core") -> str:
        """Create a session pre-attached to a project and/or with a kind."""
        sid = str(uuid.uuid4())
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT INTO sessions (id, created_at, updated_at, persona, project_id, kind) "
                "VALUES (?,?,?,?,?,?)",
                (sid, now, now, persona, project_id or None, kind),
            )
            self.conn.commit()
        return sid

    # -- projects ----------------------------------------------------------

    def create_project(self, name: str, description: str = "") -> dict:
        pid = str(uuid.uuid4())
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT INTO projects (id, name, description, created_at, updated_at) "
                "VALUES (?,?,?,?,?)",
                (pid, name.strip() or "Untitled project", description.strip(), now, now),
            )
            self.conn.commit()
        return self.get_project(pid)

    def get_project(self, project_id: str) -> Optional[dict]:
        with self._lock:
            row = self.conn.execute(
                "SELECT id, name, description, created_at, updated_at, archived, workspace "
                "FROM projects WHERE id=?", (project_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_projects(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT p.id, p.name, p.description, p.created_at, p.updated_at, p.archived, "
                "(SELECT count(*) FROM sessions s WHERE s.project_id=p.id) AS chat_count "
                "FROM projects p WHERE p.archived=0 ORDER BY p.updated_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def update_project(self, project_id: str, name: Optional[str] = None,
                       description: Optional[str] = None) -> Optional[dict]:
        sets, params = [], []
        if name is not None:
            sets.append("name=?"); params.append(name.strip() or "Untitled project")
        if description is not None:
            sets.append("description=?"); params.append(description.strip())
        if not sets:
            return self.get_project(project_id)
        sets.append("updated_at=?"); params.append(_now())
        params.append(project_id)
        with self._lock:
            self.conn.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id=?", tuple(params))
            self.conn.commit()
        return self.get_project(project_id)

    def delete_project(self, project_id: str) -> bool:
        """Delete a project; its chats are unfiled (kept), its memory and document
        index removed (the caller owns deleting the files on disk)."""
        with self._lock:
            self.conn.execute("UPDATE sessions SET project_id=NULL WHERE project_id=?", (project_id,))
            self._delete_scope_memory("project", project_id)
            ids = [r["id"] for r in self.conn.execute(
                "SELECT id FROM doc_chunks WHERE project_id=?", (project_id,)).fetchall()]
            self.conn.executemany("DELETE FROM doc_chunks_fts WHERE rowid=?", [(i,) for i in ids])
            self.conn.execute("DELETE FROM doc_chunks WHERE project_id=?", (project_id,))
            self.conn.execute("DELETE FROM project_documents WHERE project_id=?", (project_id,))
            cur = self.conn.execute("DELETE FROM projects WHERE id=?", (project_id,))
            self.conn.commit()
        return cur.rowcount > 0

    # -- project documents (multi-document RAG) -----------------------------

    @staticmethod
    def _doc_row(r) -> dict:
        d = dict(r)
        d["flag_reasons"] = json.loads(d["flag_reasons"]) if d.get("flag_reasons") else []
        return d

    def add_project_document(self, project_id: str, name: str, path: str, size: int,
                             status: str = "ready",
                             flag_reasons: Optional[list] = None) -> dict:
        doc_id = str(uuid.uuid4())
        with self._lock:
            self.conn.execute(
                "INSERT INTO project_documents (id, project_id, name, path, bytes, status, "
                "flag_reasons, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (doc_id, project_id, name, path, size, status,
                 json.dumps(flag_reasons or []), _now()),
            )
            self.conn.commit()
        return self.get_project_document(doc_id)

    def get_project_document(self, doc_id: str) -> Optional[dict]:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM project_documents WHERE id=?", (doc_id,)).fetchone()
        return self._doc_row(row) if row else None

    def list_project_documents(self, project_id: str) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM project_documents WHERE project_id=? ORDER BY created_at",
                (project_id,)).fetchall()
        return [self._doc_row(r) for r in rows]

    def count_project_documents(self, project_id: str) -> int:
        with self._lock:
            row = self.conn.execute(
                "SELECT count(*) AS c FROM project_documents WHERE project_id=?",
                (project_id,)).fetchone()
        return int(row["c"])

    def set_document_status(self, doc_id: str, status: str) -> bool:
        with self._lock:
            cur = self.conn.execute(
                "UPDATE project_documents SET status=? WHERE id=?", (status, doc_id))
            self.conn.commit()
        return cur.rowcount > 0

    def delete_project_document(self, doc_id: str) -> bool:
        with self._lock:
            ids = [r["id"] for r in self.conn.execute(
                "SELECT id FROM doc_chunks WHERE doc_id=?", (doc_id,)).fetchall()]
            self.conn.executemany("DELETE FROM doc_chunks_fts WHERE rowid=?", [(i,) for i in ids])
            self.conn.execute("DELETE FROM doc_chunks WHERE doc_id=?", (doc_id,))
            cur = self.conn.execute("DELETE FROM project_documents WHERE id=?", (doc_id,))
            self.conn.commit()
        return cur.rowcount > 0

    def replace_doc_chunks(self, doc_id: str, project_id: str, chunks: list[dict]) -> int:
        """(Re)index a document's chunks; keeps the FTS mirror in sync and stores
        the chunk count on the document row."""
        with self._lock:
            ids = [r["id"] for r in self.conn.execute(
                "SELECT id FROM doc_chunks WHERE doc_id=?", (doc_id,)).fetchall()]
            self.conn.executemany("DELETE FROM doc_chunks_fts WHERE rowid=?", [(i,) for i in ids])
            self.conn.execute("DELETE FROM doc_chunks WHERE doc_id=?", (doc_id,))
            for ch in chunks:
                cur = self.conn.execute(
                    "INSERT INTO doc_chunks (doc_id, project_id, position, section, content) "
                    "VALUES (?,?,?,?,?)",
                    (doc_id, project_id, int(ch.get("position", 0)),
                     (ch.get("section") or "")[:200], ch.get("content") or ""),
                )
                self.conn.execute(
                    "INSERT INTO doc_chunks_fts (rowid, content, section) VALUES (?,?,?)",
                    (cur.lastrowid, ch.get("content") or "", (ch.get("section") or "")[:200]),
                )
            self.conn.execute(
                "UPDATE project_documents SET chunk_count=? WHERE id=?", (len(chunks), doc_id))
            self.conn.commit()
        return len(chunks)

    def search_doc_chunks(self, project_id: str, query: str, limit: int = 18,
                          include_flagged: bool = False) -> list[dict]:
        """BM25-ranked chunk search within one project's retrievable documents.
        Flagged documents are quarantined out unless ``include_flagged``."""
        query = (query or "").strip()
        if not query:
            return []
        statuses = ("ready", "trusted", "flagged") if include_flagged else ("ready", "trusted")
        ph = ",".join("?" * len(statuses))
        with self._lock:
            try:
                rows = self.conn.execute(
                    f"SELECT c.id, c.doc_id, c.position, c.section, c.content, d.name AS doc_name, "
                    f"bm25(doc_chunks_fts) AS score "
                    f"FROM doc_chunks c "
                    f"JOIN doc_chunks_fts ON c.id = doc_chunks_fts.rowid "
                    f"JOIN project_documents d ON d.id = c.doc_id "
                    f"WHERE doc_chunks_fts MATCH ? AND c.project_id=? AND d.status IN ({ph}) "
                    f"ORDER BY score LIMIT ?",
                    (query, project_id, *statuses, limit),
                ).fetchall()
            except sqlite3.OperationalError:
                like = f"%{query}%"
                rows = self.conn.execute(
                    f"SELECT c.id, c.doc_id, c.position, c.section, c.content, d.name AS doc_name, "
                    f"0.0 AS score FROM doc_chunks c "
                    f"JOIN project_documents d ON d.id = c.doc_id "
                    f"WHERE c.content LIKE ? AND c.project_id=? AND d.status IN ({ph}) LIMIT ?",
                    (like, project_id, *statuses, limit),
                ).fetchall()
        return [dict(r) for r in rows]

    def doc_chunks_at(self, doc_id: str, positions: list[int]) -> list[dict]:
        """Fetch specific chunk positions of one document (neighbour stitching)."""
        if not positions:
            return []
        ph = ",".join("?" * len(positions))
        with self._lock:
            rows = self.conn.execute(
                f"SELECT id, doc_id, position, section, content FROM doc_chunks "
                f"WHERE doc_id=? AND position IN ({ph}) ORDER BY position",
                (doc_id, *positions)).fetchall()
        return [dict(r) for r in rows]

    # -- scope memory (project / learning dedicated memory) ----------------

    def add_scope_memory(self, scope_type: str, scope_id: str, content: str) -> int:
        content = (content or "").strip()
        if not content:
            return 0
        now = _now()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO scope_memory (scope_type, scope_id, content, created_at, updated_at) "
                "VALUES (?,?,?,?,?)",
                (scope_type, scope_id, content, now, now),
            )
            self.conn.execute(
                "INSERT INTO scope_memory_fts (rowid, content) VALUES (?,?)",
                (cur.lastrowid, content),
            )
            self.conn.commit()
        return cur.lastrowid

    def list_scope_memory(self, scope_type: str, scope_id: str, limit: int = 200) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, content, created_at, updated_at FROM scope_memory "
                "WHERE scope_type=? AND scope_id=? ORDER BY id LIMIT ?",
                (scope_type, scope_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_scope_memory_entry(self, entry_id: int) -> bool:
        with self._lock:
            self.conn.execute("DELETE FROM scope_memory_fts WHERE rowid=?", (entry_id,))
            cur = self.conn.execute("DELETE FROM scope_memory WHERE id=?", (entry_id,))
            self.conn.commit()
        return cur.rowcount > 0

    def _delete_scope_memory(self, scope_type: str, scope_id: str) -> None:
        ids = [r["id"] for r in self.conn.execute(
            "SELECT id FROM scope_memory WHERE scope_type=? AND scope_id=?",
            (scope_type, scope_id)).fetchall()]
        self.conn.executemany("DELETE FROM scope_memory_fts WHERE rowid=?", [(i,) for i in ids])
        self.conn.execute("DELETE FROM scope_memory WHERE scope_type=? AND scope_id=?",
                          (scope_type, scope_id))

    # -- learning topics (the teacher agent) -------------------------------

    @staticmethod
    def _topic_row(r) -> dict:
        d = dict(r)
        for k in ("plan", "progress", "insights", "preferences"):
            d[k] = json.loads(d[k]) if d.get(k) else (None if k == "insights" else [])
        return d

    def create_learning_topic(self, title: str, depth: str = "solid") -> dict:
        tid = str(uuid.uuid4())
        now = _now()
        overview = self.create_session_in(kind="learning")
        with self._lock:
            self.conn.execute(
                "INSERT INTO learning_topics (id, session_id, title, depth, plan, progress, "
                "status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (tid, overview, title.strip() or "Untitled topic", depth,
                 json.dumps([]), json.dumps({"done": 0, "total": 0, "current_module": None}),
                 "active", now, now),
            )
            self.conn.commit()
        return self.get_learning_topic(tid)

    def get_learning_topic(self, topic_id: str) -> Optional[dict]:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM learning_topics WHERE id=?", (topic_id,)).fetchone()
        return self._topic_row(row) if row else None

    def get_topic_by_session(self, session_id: str) -> Optional[dict]:
        """Resolve the topic owning a session — either its overview session or any
        module session (module.session_id stored inside the plan)."""
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM learning_topics WHERE session_id=?", (session_id,)).fetchone()
            if row:
                return self._topic_row(row)
            rows = self.conn.execute("SELECT * FROM learning_topics").fetchall()
        for r in rows:
            t = self._topic_row(r)
            for m in (t.get("plan") or []):
                if m.get("session_id") == session_id:
                    return t
        return None

    def list_learning_topics(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM learning_topics ORDER BY updated_at DESC").fetchall()
        return [self._topic_row(r) for r in rows]

    def _save_topic_fields(self, topic_id: str, **fields) -> Optional[dict]:
        sets, params = [], []
        for k, v in fields.items():
            sets.append(f"{k}=?")
            params.append(json.dumps(v) if k in ("plan", "progress", "insights",
                                                 "preferences") else v)
        sets.append("updated_at=?"); params.append(_now())
        params.append(topic_id)
        with self._lock:
            self.conn.execute(
                f"UPDATE learning_topics SET {', '.join(sets)} WHERE id=?", tuple(params))
            self.conn.commit()
        return self.get_learning_topic(topic_id)

    def set_learning_plan(self, topic_id: str, modules: list[dict]) -> Optional[dict]:
        """Store/replace the module list, preserving any existing module session_ids
        by id so re-planning doesn't orphan threads. Recomputes progress."""
        existing = {m["id"]: m for m in (self.get_learning_topic(topic_id) or {}).get("plan", [])}
        norm = []
        for i, m in enumerate(modules):
            mid = m.get("id") or f"m{i+1}"
            prev = existing.get(mid, {})
            norm.append({
                "id": mid,
                "title": (m.get("title") or f"Module {i+1}").strip(),
                "summary": (m.get("summary") or "").strip(),
                "status": m.get("status") or prev.get("status") or ("current" if i == 0 else "todo"),
                "session_id": prev.get("session_id"),
            })
        progress = {
            "done": sum(1 for m in norm if m["status"] == "done"),
            "total": len(norm),
            "current_module": next((m["id"] for m in norm if m["status"] == "current"), None),
        }
        return self._save_topic_fields(topic_id, plan=norm, progress=progress)

    def module_session(self, topic_id: str, module_id: str) -> Optional[str]:
        """Return (creating if needed) the chat session for one module."""
        topic = self.get_learning_topic(topic_id)
        if not topic:
            return None
        plan = topic.get("plan") or []
        for m in plan:
            if m["id"] == module_id:
                if not m.get("session_id"):
                    m["session_id"] = self.create_session_in(kind="learning")
                    self._save_topic_fields(topic_id, plan=plan)
                return m["session_id"]
        return None

    def repoint_learning_session(self, old_session_id: str,
                                 new_session_id: str) -> Optional[dict]:
        """Move a learning thread (the path overview OR a module) onto a new session
        id — used when switching the model mid-topic: the new session carries a recap
        of the old one, so the learner continues instead of cold-starting. Returns the
        owning topic, or None if the old session isn't a learning thread."""
        topic = self.get_topic_by_session(old_session_id)
        if not topic:
            return None
        if topic.get("session_id") == old_session_id:  # the path/overview thread
            return self._save_topic_fields(topic["id"], session_id=new_session_id)
        plan = topic.get("plan") or []
        changed = False
        for m in plan:
            if m.get("session_id") == old_session_id:
                m["session_id"] = new_session_id
                changed = True
        return self._save_topic_fields(topic["id"], plan=plan) if changed else topic

    def mark_module(self, topic_id: str, module_id: str, status: str = "done") -> Optional[dict]:
        topic = self.get_learning_topic(topic_id)
        if not topic:
            return None
        plan = topic.get("plan") or []
        for m in plan:
            if m["id"] == module_id:
                m["status"] = status
        # advance: first non-done module becomes 'current'
        if status == "done":
            nxt = next((m for m in plan if m["status"] not in ("done",)), None)
            for m in plan:
                if m["status"] == "current" and m["id"] != (nxt or {}).get("id"):
                    m["status"] = "todo"
            if nxt:
                nxt["status"] = "current"
        progress = {
            "done": sum(1 for m in plan if m["status"] == "done"),
            "total": len(plan),
            "current_module": next((m["id"] for m in plan if m["status"] == "current"), None),
        }
        return self._save_topic_fields(topic_id, plan=plan, progress=progress)

    def add_teaching_preference(self, topic_id: str, instruction: str) -> Optional[dict]:
        """Append a standing teaching preference (applied in every module chat)."""
        instruction = (instruction or "").strip()
        topic = self.get_learning_topic(topic_id)
        if not topic or not instruction:
            return topic
        prefs = topic.get("preferences") or []
        if instruction not in prefs:
            prefs.append(instruction)
        return self._save_topic_fields(topic_id, preferences=prefs)

    def remove_teaching_preference(self, topic_id: str, index: int) -> Optional[dict]:
        topic = self.get_learning_topic(topic_id)
        if not topic:
            return None
        prefs = topic.get("preferences") or []
        if 0 <= index < len(prefs):
            prefs.pop(index)
        return self._save_topic_fields(topic_id, preferences=prefs)

    def set_learning_insights(self, topic_id: str, insights: dict) -> Optional[dict]:
        cur = (self.get_learning_topic(topic_id) or {}).get("insights") or {}
        cur.update({k: v for k, v in insights.items() if v is not None})
        return self._save_topic_fields(topic_id, insights=cur)

    def record_quiz(self, topic_id: str, question: str, correct: bool,
                    module_id: Optional[str] = None, user_answer: str = "",
                    quiz_uid: str = "", options: Optional[list] = None,
                    answer_index: Optional[int] = None,
                    picked_index: Optional[int] = None, explanation: str = "") -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO learning_quizzes (topic_id, module_id, question, correct, "
                "user_answer, quiz_uid, options, answer_index, picked_index, explanation, "
                "created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (topic_id, module_id, question, int(bool(correct)), user_answer,
                 quiz_uid, json.dumps(options) if options is not None else None,
                 answer_index, picked_index, explanation, _now()),
            )
            self.conn.commit()

    def get_quiz_result(self, quiz_uid: str) -> Optional[dict]:
        """The recorded answer for one posed quiz (restores answered cards)."""
        if not quiz_uid:
            return None
        with self._lock:
            row = self.conn.execute(
                "SELECT correct, user_answer, picked_index FROM learning_quizzes "
                "WHERE quiz_uid=? ORDER BY id DESC LIMIT 1", (quiz_uid,)
            ).fetchone()
        return dict(row) if row else None

    def record_artifact(self, topic_id: str, kind: str, url: str,
                        title: str = "", module_id: Optional[str] = None) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO learning_artifacts (topic_id, module_id, kind, title, url, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (topic_id, module_id, kind, title, url, _now()),
            )
            self.conn.commit()

    def topic_insights(self, topic_id: str) -> dict:
        """Aggregate insights for the dashboard: quiz stats, artifacts, the model's
        running analysis, and an overall understanding score."""
        topic = self.get_learning_topic(topic_id)
        if not topic:
            return {}
        with self._lock:
            quizzes = [dict(r) for r in self.conn.execute(
                "SELECT question, correct, user_answer, module_id, created_at, "
                "options, answer_index, picked_index, explanation "
                "FROM learning_quizzes WHERE topic_id=? ORDER BY id", (topic_id,)).fetchall()]
            artifacts = [dict(r) for r in self.conn.execute(
                "SELECT kind, title, url, module_id, created_at "
                "FROM learning_artifacts WHERE topic_id=? ORDER BY id", (topic_id,)).fetchall()]
        for q in quizzes:
            q["options"] = json.loads(q["options"]) if q.get("options") else []
        n = len(quizzes)
        n_correct = sum(q["correct"] for q in quizzes)
        quiz_score = round(100 * n_correct / n) if n else None
        info = topic.get("insights") or {}
        return {
            "understanding": info.get("understanding", quiz_score),
            "analysis": info.get("analysis", ""),
            "strengths": info.get("strengths", []),
            "gaps": info.get("gaps", []),
            "quiz": {"total": n, "correct": n_correct, "score": quiz_score, "items": quizzes},
            "artifacts": artifacts,
            "progress": topic.get("progress") or {},
        }

    def delete_learning_topic(self, topic_id: str) -> bool:
        topic = self.get_learning_topic(topic_id)
        if not topic:
            return False
        sessions = [topic["session_id"]] + [
            m["session_id"] for m in (topic.get("plan") or []) if m.get("session_id")]
        sessions += self.doubt_session_ids(topic_id)
        with self._lock:
            for sid in sessions:
                ids = [r["id"] for r in self.conn.execute(
                    "SELECT id FROM turns WHERE session_id=?", (sid,)).fetchall()]
                self.conn.executemany("DELETE FROM turns_fts WHERE rowid=?", [(i,) for i in ids])
                self.conn.execute("DELETE FROM turns WHERE session_id=?", (sid,))
                self.conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
            self.conn.execute("DELETE FROM learning_quizzes WHERE topic_id=?", (topic_id,))
            self.conn.execute("DELETE FROM learning_artifacts WHERE topic_id=?", (topic_id,))
            for table in ("learning_lessons", "learning_questions", "learning_attempts",
                          "learning_reviews", "learning_misconceptions", "learning_lesson_history"):
                self.conn.execute(f"DELETE FROM {table} WHERE topic_id=?", (topic_id,))
            self._delete_scope_memory("learning", topic_id)
            self.conn.execute("DELETE FROM learning_topics WHERE id=?", (topic_id,))
            self.conn.commit()
        return True

    def search_sessions(self, query: str, limit: int = 5) -> list[dict]:
        """Search past session summaries (LIKE over the curated summary text)."""
        query = (query or "").strip()
        like = f"%{query}%"
        with self._lock:
            if query:
                rows = self.conn.execute(
                    "SELECT id, created_at, summary FROM sessions "
                    "WHERE summary IS NOT NULL AND summary != '' AND summary LIKE ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (like, limit),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT id, created_at, summary FROM sessions "
                    "WHERE summary IS NOT NULL AND summary != '' "
                    "ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    # -- cleanup -----------------------------------------------------------

    def clear_facts(self) -> int:
        with self._lock:
            n = self.conn.execute("SELECT count(*) AS c FROM facts").fetchone()["c"]
            self.conn.execute("DELETE FROM facts")
            self.conn.execute("DELETE FROM facts_fts")
            self.conn.commit()
        return int(n)

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            ids = [r["id"] for r in self.conn.execute(
                "SELECT id FROM turns WHERE session_id=?", (session_id,)).fetchall()]
            self.conn.executemany("DELETE FROM turns_fts WHERE rowid=?", [(i,) for i in ids])
            self.conn.execute("DELETE FROM turns WHERE session_id=?", (session_id,))
            cur = self.conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            self.conn.commit()
        return cur.rowcount > 0

    def clear_conversations(self) -> int:
        with self._lock:
            n = self.conn.execute("SELECT count(*) AS c FROM turns").fetchone()["c"]
            self.conn.execute("DELETE FROM turns")
            self.conn.execute("DELETE FROM turns_fts")
            self.conn.execute("DELETE FROM sessions")
            self.conn.commit()
        return int(n)

    # -- audit -------------------------------------------------------------

    def usage_stats(self, days: int = 30, scan_limit: int = 20000) -> dict:
        """Cumulative token usage and cost, summed from the per-turn stats already
        persisted in assistant turns' ``meta``. Grouped by UTC day (the stored
        timestamp), newest first, plus an all-scanned total. ``scan_limit`` bounds
        the work on huge histories.

        Each turn adds its ``own_*`` share: its own loop, in-turn compaction and
        the background calls it caused after the reply (memory writer, title,
        summary). Sub-agents are counted by their own saved turns, so the total
        equals the sum of the reply footers with nothing counted twice (BUG-27).
        ``cost`` is None until some turn has a known price; ``cost_partial`` says
        some counted turns had none."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT created_at, meta FROM turns WHERE role='assistant' "
                "AND meta IS NOT NULL ORDER BY id DESC LIMIT ?",
                (int(scan_limit),)).fetchall()
        by_day: dict[str, dict] = {}
        total = {"tokens": 0, "cached": 0, "turns": 0, "cost": None, "cost_partial": False}
        for r in rows:
            try:
                meta = json.loads(r["meta"] or "{}")
            except ValueError:
                continue
            # `own_tokens` (Phase 15.4): a turn's `tokens` includes its sub-agents,
            # whose own turns are saved too — sum each loop once.
            tokens = int(meta.get("own_tokens", meta.get("tokens")) or 0)
            cached = int(meta.get("own_cached", meta.get("cached")) or 0)
            if not tokens and not cached:
                continue
            cost = meta.get("own_cost")
            if cost is None and "own_cost" not in meta and not _has_subagents(meta):
                cost = meta.get("cost")   # saved before own_cost; nothing to split off
            day = (r["created_at"] or "")[:10]
            bucket = by_day.setdefault(day, {"tokens": 0, "cached": 0, "turns": 0,
                                             "cost": None, "cost_partial": False})
            for target in (bucket, total):
                target["tokens"] += tokens
                target["cached"] += cached
                target["turns"] += 1
                if isinstance(cost, (int, float)):
                    target["cost"] = round((target["cost"] or 0.0) + float(cost), 6)
                if cost is None or meta.get("cost_partial"):
                    target["cost_partial"] = True
        day_rows = [{"date": d, **v} for d, v in
                    sorted(by_day.items(), reverse=True)[:max(1, int(days))]]
        return {"total": total, "days": day_rows}

    # -- delegation runs (core/delegation.py) --------------------------------

    _RUN_COLUMNS = ("id", "parent_id", "root_id", "kind", "role", "depth", "name", "goal",
                    "status", "exit_reason", "summary", "truncated", "error", "session_id",
                    "child_session_id", "tools_used", "steps", "meta", "created_at",
                    "started_at", "finished_at")

    def save_run(self, run: dict) -> None:
        """Insert or replace one sub-agent run (``tools_used``/``meta`` as Python
        objects; serialized here)."""
        row = {k: run.get(k) for k in self._RUN_COLUMNS}
        row["tools_used"] = json.dumps(run.get("tools_used") or [])
        row["meta"] = json.dumps(run.get("meta") or {}, default=str)
        row["truncated"] = int(bool(run.get("truncated")))
        row["created_at"] = row["created_at"] or _now()
        cols = ", ".join(self._RUN_COLUMNS)
        marks = ", ".join("?" for _ in self._RUN_COLUMNS)
        with self._lock:
            self.conn.execute(f"INSERT OR REPLACE INTO subagent_runs ({cols}) VALUES ({marks})",
                              [row[k] for k in self._RUN_COLUMNS])
            self.conn.commit()

    @staticmethod
    def _run_row(r) -> dict:
        d = dict(r)
        for key, default in (("tools_used", []), ("meta", {})):
            try:
                d[key] = json.loads(d.get(key) or "null") or default
            except ValueError:
                d[key] = default
        d["truncated"] = bool(d.get("truncated"))
        return d

    def get_run(self, run_id: str) -> Optional[dict]:
        with self._lock:
            r = self.conn.execute("SELECT * FROM subagent_runs WHERE id=?",
                                  (run_id,)).fetchone()
        return self._run_row(r) if r else None

    def list_runs(self, session_id: str = "", kind: str = "", limit: int = 100) -> list[dict]:
        """Newest first; optionally one chat's runs and/or one kind."""
        sql, params = "SELECT * FROM subagent_runs", []
        where = []
        if session_id:
            where.append("session_id = ?")
            params.append(session_id)
        if kind:
            where.append("kind = ?")
            params.append(kind)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 1000)))
        with self._lock:
            rows = self.conn.execute(sql, params).fetchall()
        return [self._run_row(r) for r in rows]

    def interrupt_unfinished_runs(self) -> int:
        """Boot: runs the previous process left queued/running can't resume —
        their threads died with it. Mark them ``interrupted``."""
        with self._lock:
            cur = self.conn.execute(
                "UPDATE subagent_runs SET status='interrupted', "
                "exit_reason='interrupted', "
                "error='the app restarted while this run was in progress', "
                "finished_at=? WHERE status IN ('queued', 'running')", (_now(),))
            self.conn.commit()
        return cur.rowcount or 0

    # -- per-request usage log (core/usage.py) ------------------------------

    #: Rows older than this are pruned when the log is written to.
    USAGE_RETENTION_DAYS = 90

    def log_usage(self, *, kind: str, session_id: str = "", step: int = 0,
                  provider: str = "", model: str = "",
                  usage: Optional[dict] = None, turn_id: str = "",
                  run_id: str = "") -> None:
        """Append one model call's normalized usage (see providers.base.USAGE_KEYS)."""
        u = usage or {}
        vals = [int(u.get(k, 0) or 0) for k in
                ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")]
        if not any(vals):
            return
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO usage_log (created_at, session_id, kind, step, provider, "
                "model, input_tokens, output_tokens, cache_read_tokens, "
                "cache_write_tokens, turn_id, run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (_now(), session_id or None, kind or "background", int(step or 0),
                 provider or "", model or "", *vals, turn_id or None, run_id or None))
            # Cheap periodic retention: every 500th row prunes the old tail.
            if (cur.lastrowid or 0) % 500 == 0:
                cutoff = (datetime.now(timezone.utc)
                          - timedelta(days=self.USAGE_RETENTION_DAYS)).isoformat()
                self.conn.execute("DELETE FROM usage_log WHERE created_at < ?", (cutoff,))
            self.conn.commit()

    #: The footer fields a background call can change (sent to open chats).
    TURN_STAT_KEYS = ("tokens", "cached", "usage", "calls", "cost", "cost_inr",
                      "cost_partial", "unpriced", "estimated", "by_kind", "background")

    def add_turn_usage(self, turn_id: int, *, kind: str, model: str = "",
                       usage: Optional[dict] = None, cost: Optional[float] = None,
                       inr_per_usd: float = 0.0, own: bool = True) -> Optional[dict]:
        """Add one model call a turn caused after its reply was saved (the memory
        writer, the chat title, compaction, a chat summary) to that reply's saved
        footer (Phase 15.4). Returns the updated footer fields, or None when the
        turn is gone.

        ``own`` is False when the call belongs to a sub-agent whose own saved turn
        counts it too: the footer still includes it, but the ``own_*`` totals the
        Usage page sums leave it out, so no call is counted twice (BUG-27)."""
        u = usage or {}
        keys = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
        vals = {k: int(u.get(k) or 0) for k in keys}
        if not any(vals.values()):
            return None
        billable = vals["input_tokens"] + vals["output_tokens"] + vals["cache_write_tokens"]
        with self._lock:
            row = self.conn.execute("SELECT meta FROM turns WHERE id=?",
                                    (int(turn_id),)).fetchone()
            if row is None:
                return None
            try:
                meta = json.loads(row[0]) if row[0] else {}
            except ValueError:
                meta = {}
            if "by_kind" not in meta and meta.get("tokens"):
                # A reply with no sub-agents saves no breakdown; start one with the
                # reply's own loop so the tooltip still lists "this reply" (live
                # check 3: it showed only the title and memory lines).
                meta["by_kind"] = {"turn": {"calls": int(meta.get("calls") or 0),
                                            "tokens": int(meta.get("tokens") or 0),
                                            "cost": float(meta.get("cost") or 0.0)}}
            buckets = meta.setdefault("usage", {k: 0 for k in keys})
            for k in keys:
                buckets[k] = int(buckets.get(k) or 0) + vals[k]
            meta["tokens"] = int(meta.get("tokens") or 0) + billable
            meta["cached"] = int(meta.get("cached") or 0) + vals["cache_read_tokens"]
            meta["calls"] = int(meta.get("calls") or 0) + 1
            if own:
                # Older rows have no own_* fields: start from what the turn saved.
                meta["own_tokens"] = int(meta.get("own_tokens", meta["tokens"] - billable)
                                         or 0) + billable
                meta["own_cached"] = int(meta.get("own_cached", meta["cached"]
                                                  - vals["cache_read_tokens"]) or 0) \
                    + vals["cache_read_tokens"]
                if cost is not None and meta.get("own_cost") is not None:
                    meta["own_cost"] = round(float(meta["own_cost"]) + cost, 6)
                elif cost is not None and "own_cost" not in meta:
                    meta["own_cost"] = round(float(meta.get("cost") or 0.0) + cost, 6)
            by_kind = meta.setdefault("by_kind", {})
            bucket = by_kind.setdefault(kind or "background", {"calls": 0, "tokens": 0, "cost": 0.0})
            bucket["calls"] = int(bucket.get("calls") or 0) + 1
            bucket["tokens"] = int(bucket.get("tokens") or 0) + billable
            bg = meta.setdefault("background", {"calls": 0, "tokens": 0, "cost": 0.0})
            bg["calls"] = int(bg.get("calls") or 0) + 1
            bg["tokens"] = int(bg.get("tokens") or 0) + billable
            if cost is None:
                unpriced = set(meta.get("unpriced") or [])
                unpriced.add(model or "?")
                meta["unpriced"] = sorted(unpriced)
                if meta.get("cost") is not None:
                    meta["cost_partial"] = True
            else:
                bucket["cost"] = round(float(bucket.get("cost") or 0.0) + cost, 6)
                bg["cost"] = round(float(bg.get("cost") or 0.0) + cost, 6)
                if meta.get("cost") is None and meta.get("unpriced"):
                    meta["cost_partial"] = True
                meta["cost"] = round(float(meta.get("cost") or 0.0) + cost, 6)
            if u.get("estimated"):
                meta["estimated"] = True
            if inr_per_usd and isinstance(meta.get("cost"), (int, float)):
                meta["cost_inr"] = round(meta["cost"] * inr_per_usd, 2)
            self.conn.execute("UPDATE turns SET meta=? WHERE id=?",
                              (json.dumps(meta), int(turn_id)))
            self.conn.commit()
        return {k: meta[k] for k in self.TURN_STAT_KEYS if k in meta}

    def usage_requests(self, session_id: str = "", limit: int = 100) -> list[dict]:
        """The newest model calls (optionally for one chat), newest first."""
        sql = ("SELECT id, created_at, session_id, kind, step, provider, model, "
               "input_tokens, output_tokens, cache_read_tokens, cache_write_tokens "
               "FROM usage_log")
        params: list = []
        if session_id:
            sql += " WHERE session_id = ?"
            params.append(session_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 2000)))
        with self._lock:
            rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def usage_breakdown(self, days: int = 7) -> dict:
        """Usage over the last ``days`` grouped by kind, with the cache-read ratio
        (cache reads / all input-side tokens) — the Phase 2 efficiency metric."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))).isoformat()
        with self._lock:
            rows = self.conn.execute(
                "SELECT kind, count(*) AS calls, sum(input_tokens) AS input_tokens, "
                "sum(output_tokens) AS output_tokens, "
                "sum(cache_read_tokens) AS cache_read_tokens, "
                "sum(cache_write_tokens) AS cache_write_tokens "
                "FROM usage_log WHERE created_at >= ? GROUP BY kind", (cutoff,)).fetchall()
        kinds = []
        total = {"calls": 0, "input_tokens": 0, "output_tokens": 0,
                 "cache_read_tokens": 0, "cache_write_tokens": 0}
        for r in rows:
            item = {k: int(r[k] or 0) for k in total}
            item["kind"] = r["kind"]
            kinds.append(item)
            for k in total:
                total[k] += item[k]
        kinds.sort(key=lambda k: -(k["input_tokens"] + k["output_tokens"]
                                   + k["cache_read_tokens"] + k["cache_write_tokens"]))
        prompt_side = (total["input_tokens"] + total["cache_read_tokens"]
                       + total["cache_write_tokens"])
        total["cache_read_ratio"] = (round(total["cache_read_tokens"] / prompt_side, 3)
                                     if prompt_side else 0.0)
        return {"days": int(days), "total": total, "kinds": kinds}

    def log_audit(self, session_id: Optional[str], tool_name: str, args: dict,
                  result_summary: str, success: bool = True,
                  decision: Optional[dict] = None, run_id: Optional[str] = None) -> None:
        """One tool call in the audit trail. ``decision`` is the action gate's
        record (Phase 17.7); the open automation run is linked when there is one."""
        if run_id is None:
            try:
                from namma_agent.core.automation_runs import current_run
                handle = current_run()
                run_id = handle.id if handle is not None else None
            except Exception:  # noqa: BLE001
                run_id = None
        with self._lock:
            self.conn.execute(
                "INSERT INTO audit (session_id, tool_name, args, result_summary, success, "
                "created_at, decision, run_id) VALUES (?,?,?,?,?,?,?,?)",
                (session_id, tool_name, json.dumps(args, default=str),
                 result_summary[:500], int(success), _now(),
                 json.dumps(decision, default=str) if decision else None, run_id or None),
            )
            self.conn.commit()

    def recent_audit(self, limit: int = 50) -> list[dict]:
        """The newest tool executions (the approval/audit trail), newest first.
        ``success=0`` rows include user-declined destructive calls."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, session_id, tool_name, args, result_summary, success, "
                "created_at, decision, run_id FROM audit ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),)).fetchall()
        out = []
        for r in rows:
            args = r["args"] or ""
            out.append({
                "id": r["id"], "session_id": r["session_id"],
                "tool": r["tool_name"],
                "args": args[:200] + ("…" if len(args) > 200 else ""),
                "summary": (r["result_summary"] or "")[:200],
                "ok": bool(r["success"]),
                "at": r["created_at"],
                "decision": _json_or_none(r["decision"]),
                "run_id": r["run_id"] or "",
            })
        return out

    def audit_for_run(self, run_id: str, limit: int = 100) -> list[dict]:
        """The gated tool calls of one automation run (Activity's "Why?")."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, tool_name, args, success, created_at, decision FROM audit "
                "WHERE run_id = ? ORDER BY id LIMIT ?", (run_id, max(1, int(limit)))).fetchall()
        return [{"id": r["id"], "tool": r["tool_name"], "args": (r["args"] or "")[:200],
                 "ok": bool(r["success"]), "at": r["created_at"],
                 "decision": _json_or_none(r["decision"])} for r in rows]

    def flagged_documents(self) -> list[dict]:
        """Every quarantined (flagged) project document, with its project name —
        the Security tab's document-quarantine section."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT d.id, d.name, d.status, d.flag_reasons, d.created_at, "
                "p.name AS project FROM project_documents d "
                "LEFT JOIN projects p ON p.id = d.project_id "
                "WHERE d.status = 'flagged' ORDER BY d.created_at DESC").fetchall()
        out = []
        for r in rows:
            try:
                reasons = json.loads(r["flag_reasons"] or "[]")
            except ValueError:
                reasons = []
            out.append({"id": r["id"], "name": r["name"], "project": r["project"],
                        "reasons": [str(x)[:160] for x in reasons][:4],
                        "at": r["created_at"]})
        return out

    def skill_usage(self, since: Optional[str] = None) -> dict:
        """``{skill_name: times loaded}`` from successful ``use_skill`` audit rows
        (optionally only after ``since``, an ISO timestamp). Feeds the memory
        consolidator: skills the user exercises reinforce related facts."""
        q = "SELECT args FROM audit WHERE tool_name='use_skill' AND success=1"
        params: list = []
        if since:
            q += " AND created_at > ?"
            params.append(since)
        with self._lock:
            rows = self.conn.execute(q, params).fetchall()
        counts: dict[str, int] = {}
        for (raw,) in rows:
            try:
                name = str((json.loads(raw or "{}") or {}).get("name") or "").strip()
            except ValueError:
                continue
            if name:
                counts[name] = counts.get(name, 0) + 1
        return counts
