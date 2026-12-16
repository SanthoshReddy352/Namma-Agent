package com.namma.agent.device

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.jsonOf
import com.namma.agent.data.obj
import com.namma.agent.data.d
import com.namma.agent.data.l
import com.namma.agent.data.s
import com.namma.agent.data.toJson
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.JsonObject
import java.util.UUID

/**
 * The on-device agent's storage: chats, their turns, remembered facts, sub-agent
 * runs, the inbox, held actions and settings, in one SQLite file in the app's
 * private storage (Android's own sandbox — other apps can't read it, and
 * `allowBackup` is off).
 *
 * Schema changes are numbered migrations ([MIGRATIONS]): a fresh install creates
 * version 1 and then runs every migration, so a new phone and an upgraded one end
 * with the same schema (Phase 25.0).
 */
class DeviceDb(context: Context, name: String? = "device_agent.db") :
    SQLiteOpenHelper(context, name, null, VERSION) {

    override fun onCreate(db: SQLiteDatabase) {
        createV1(db)
        migrate(db, 1, VERSION)
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = migrate(db, oldVersion, newVersion)

    companion object {
        /** The schema the app shipped with before Phase 25 (version 1). Never change it: add a migration. */
        fun createV1(db: SQLiteDatabase) {
            db.execSQL("CREATE TABLE sessions(id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', created REAL, updated REAL, model TEXT NOT NULL DEFAULT '')")
            db.execSQL("CREATE TABLE turns(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, meta TEXT NOT NULL DEFAULT '{}', created REAL)")
            db.execSQL("CREATE INDEX turns_by_session ON turns(session_id, id)")
            db.execSQL("CREATE TABLE facts(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created REAL)")
            db.execSQL("CREATE TABLE runs(id TEXT PRIMARY KEY, session_id TEXT, body TEXT NOT NULL, created REAL)")
            db.execSQL("CREATE TABLE kv(k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        }

        /** MIGRATIONS[i] takes the schema from version i+1 to i+2. Append only. */
        val MIGRATIONS: List<(SQLiteDatabase) -> Unit> = listOf(
            // 1 → 2 (25.0): the local inbox (same shape as the server's `notifications`) and
            // the steps an unattended run held for the user's OK (D-13).
            { db ->
                db.execSQL("CREATE TABLE inbox(id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL NOT NULL, title TEXT NOT NULL DEFAULT '', " +
                    "body TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'message', session_id TEXT NOT NULL DEFAULT '', meta TEXT)")
                db.execSQL("CREATE TABLE held_actions(id TEXT PRIMARY KEY, session_id TEXT NOT NULL, tool TEXT NOT NULL, args TEXT NOT NULL, " +
                    "reason TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'waiting', created REAL NOT NULL)")
            },
            // 2 → 3 (25.2): the audit trail — every tool call with the gate's decision ("Why?").
            { db ->
                db.execSQL("CREATE TABLE audit(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL DEFAULT '', tool TEXT NOT NULL, " +
                    "args TEXT NOT NULL DEFAULT '', summary TEXT NOT NULL DEFAULT '', ok INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL, decision TEXT)")
            },
            // 3 → 4 (25.3): routines and watchers (each row is the server's JSON record), reminders,
            // and the run history in the server's `automation_runs` shape.
            { db ->
                db.execSQL("CREATE TABLE routines(id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL)")
                db.execSQL("CREATE TABLE watchers(id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL)")
                db.execSQL("CREATE TABLE reminders(id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, due REAL NOT NULL, " +
                    "created REAL NOT NULL, status TEXT NOT NULL DEFAULT 'waiting', fired_at REAL)")
                db.execSQL("CREATE TABLE automation_runs(id TEXT PRIMARY KEY, kind TEXT NOT NULL, automation_id TEXT NOT NULL, name TEXT, " +
                    "trigger TEXT NOT NULL DEFAULT 'schedule', started_at REAL NOT NULL, finished_at REAL, duration_ms INTEGER, " +
                    "status TEXT NOT NULL, summary TEXT, error TEXT, gate_decision TEXT, gate_reason TEXT, session_id TEXT, " +
                    "tool_steps INTEGER DEFAULT 0, tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0, cost REAL, delivery TEXT, event TEXT)")
                db.execSQL("CREATE INDEX idx_autoruns_automation ON automation_runs(kind, automation_id, started_at)")
                db.execSQL("CREATE INDEX idx_autoruns_status ON automation_runs(status)")
            },
            // 4 → 5 (25.4): the attention budget's nudges and learned weights, and Tasks
            // (the server's `proactive_store` tables, same columns).
            { db ->
                db.execSQL("CREATE TABLE nudges(id TEXT PRIMARY KEY, created_at REAL NOT NULL, source TEXT NOT NULL, " +
                    "category TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '', urgency REAL, relevance REAL, " +
                    "confidence REAL, weight REAL, cost REAL, score REAL, decision TEXT NOT NULL, why TEXT NOT NULL DEFAULT '', " +
                    "status TEXT NOT NULL, delivery TEXT, folded_at REAL, feedback TEXT, feedback_at REAL, dedupe TEXT, " +
                    "task_id INTEGER, run_id TEXT)")
                db.execSQL("CREATE INDEX idx_nudges_created ON nudges(created_at)")
                db.execSQL("CREATE INDEX idx_nudges_status ON nudges(status)")
                db.execSQL("CREATE TABLE attention_weights(category TEXT PRIMARY KEY, acted REAL NOT NULL DEFAULT 0, " +
                    "opened REAL NOT NULL DEFAULT 0, dismissed REAL NOT NULL DEFAULT 0, not_useful REAL NOT NULL DEFAULT 0, updated_at REAL)")
                db.execSQL("CREATE TABLE tasks(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', " +
                    "kind TEXT NOT NULL DEFAULT 'task', status TEXT NOT NULL DEFAULT 'proposed', source TEXT NOT NULL DEFAULT 'agent', " +
                    "source_ref TEXT NOT NULL DEFAULT '', direction TEXT NOT NULL DEFAULT '', who TEXT NOT NULL DEFAULT '', " +
                    "category TEXT NOT NULL DEFAULT '', due_at REAL, draft TEXT NOT NULL DEFAULT '', action TEXT, result TEXT, " +
                    "created_at REAL NOT NULL, updated_at REAL NOT NULL, done_at REAL, done_by TEXT)")
                db.execSQL("CREATE INDEX idx_tasks_status ON tasks(status)")
                db.execSQL("CREATE INDEX idx_tasks_ref ON tasks(kind, source_ref)")
            },
            // 5 → 6 (25.7): facts get a kind, source and status (live / pending approval)
            // and a full-text index (FTS4, BM25 ranked in Kotlin); core memory blocks; and
            // the document index (chunks in FTS4).
            { db ->
                db.execSQL("ALTER TABLE facts ADD COLUMN kind TEXT NOT NULL DEFAULT 'fact'")
                db.execSQL("ALTER TABLE facts ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
                db.execSQL("ALTER TABLE facts ADD COLUMN status TEXT NOT NULL DEFAULT 'live'")
                db.execSQL("ALTER TABLE facts ADD COLUMN title TEXT NOT NULL DEFAULT ''")
                db.execSQL("CREATE VIRTUAL TABLE facts_fts USING fts4(content)")
                db.execSQL("INSERT INTO facts_fts(docid, content) SELECT id, content FROM facts")
                db.execSQL("CREATE TABLE core_memory(id INTEGER PRIMARY KEY AUTOINCREMENT, block TEXT NOT NULL, text TEXT NOT NULL, created REAL)")
                db.execSQL("CREATE TABLE docs(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, mime TEXT NOT NULL DEFAULT '', " +
                    "chars INTEGER NOT NULL DEFAULT 0, chunks INTEGER NOT NULL DEFAULT 0, flagged TEXT NOT NULL DEFAULT '', " +
                    "trusted INTEGER NOT NULL DEFAULT 0, created REAL)")
                db.execSQL("CREATE VIRTUAL TABLE doc_chunks USING fts4(doc_id, ord, text)")
            },
            // 6 → 7 (Phase 23 + the phone's Learning Room, 2026-12-15): the payment ledger
            // (UPI intents and their outcomes), and topics, lesson chats and questions.
            // Each row keeps its record as JSON, with the columns the queries need.
            { db ->
                db.execSQL("CREATE TABLE ledger(id TEXT PRIMARY KEY, created REAL NOT NULL, status TEXT NOT NULL, amount REAL NOT NULL DEFAULT 0, " +
                    "payee TEXT NOT NULL DEFAULT '', data TEXT NOT NULL)")
                db.execSQL("CREATE INDEX idx_ledger_created ON ledger(created)")
                db.execSQL("CREATE TABLE learn_topics(id TEXT PRIMARY KEY, updated REAL NOT NULL, data TEXT NOT NULL)")
                db.execSQL("CREATE TABLE learn_sessions(session_id TEXT PRIMARY KEY, topic_id TEXT NOT NULL, module_id TEXT NOT NULL DEFAULT '')")
                db.execSQL("CREATE TABLE learn_questions(id TEXT PRIMARY KEY, topic_id TEXT NOT NULL, module_id TEXT NOT NULL DEFAULT '', " +
                    "session_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', created REAL NOT NULL, data TEXT NOT NULL)")
            },
        )

        val VERSION = MIGRATIONS.size + 1

        /** Inbox rows kept on the phone; older ones are dropped as new ones arrive. */
        const val INBOX_KEEP = 500
        /** Audit rows kept on the phone. */
        const val AUDIT_KEEP = 2000
        /** Every status an automation run can have (`running` is the only unfinished one). */
        val RUN_STATUSES = setOf("running", "succeeded", "failed", "no_output", "gated_out", "skipped", "missed", "cancelled")
        /** Outcomes that count toward the success rate, and which of them are successes. */
        private val RATED = listOf("succeeded", "gated_out", "failed", "no_output")
        private val SUCCESS = listOf("succeeded", "gated_out")

        fun migrate(db: SQLiteDatabase, from: Int, to: Int) {
            for (v in from until to) MIGRATIONS[v - 1](db)
        }
    }

    private fun now() = System.currentTimeMillis() / 1000.0

    // ── sessions ───────────────────────────────────────────────────────────

    fun createSession(title: String = "", model: String = ""): String {
        val id = UUID.randomUUID().toString().replace("-", "").take(16)
        writableDatabase.insert("sessions", null, ContentValues().apply {
            put("id", id); put("title", title); put("created", now()); put("updated", now()); put("model", model)
        })
        return id
    }

    fun sessionExists(id: String): Boolean =
        readableDatabase.rawQuery("SELECT 1 FROM sessions WHERE id=?", arrayOf(id)).use { it.moveToFirst() }

    fun sessions(limit: Int = 200): List<JsonObject> =
        readableDatabase.rawQuery(
            "SELECT s.id, s.title, s.updated, s.model, (SELECT content FROM turns t WHERE t.session_id=s.id AND t.role='assistant' ORDER BY t.id DESC LIMIT 1) " +
                "FROM sessions s ORDER BY s.updated DESC LIMIT ?", arrayOf(limit.toString()),
        ).use { c ->
            buildList {
                while (c.moveToNext()) add(jsonOf(
                    "id" to c.getString(0), "title" to c.getString(1).ifBlank { "New chat" },
                    "updated_at" to c.getDouble(2), "model" to c.getString(3),
                    // A plain one-line preview: the list shows it as text, not Markdown.
                    "summary" to (c.getString(4) ?: "").replace(Regex("```[\\s\\S]*?(```|$)"), " ").lineSequence().firstOrNull { it.isNotBlank() }.orEmpty()
                        .replace(Regex("[*_`#>]+"), "").replace(Regex("\\s+"), " ").trim().take(120),
                ))
            }
        }

    fun session(id: String): JsonObject? =
        readableDatabase.rawQuery("SELECT id, title, model, updated FROM sessions WHERE id=?", arrayOf(id)).use { c ->
            if (!c.moveToFirst()) null else jsonOf("session_id" to c.getString(0), "title" to c.getString(1), "model" to c.getString(2),
                "updated_at" to c.getDouble(3))
        }

    fun setTitle(id: String, title: String) {
        writableDatabase.update("sessions", ContentValues().apply { put("title", title.take(120)) }, "id=?", arrayOf(id))
    }

    fun setSessionModel(id: String, model: String) {
        writableDatabase.update("sessions", ContentValues().apply { put("model", model) }, "id=?", arrayOf(id))
    }

    fun touch(id: String) {
        writableDatabase.update("sessions", ContentValues().apply { put("updated", now()) }, "id=?", arrayOf(id))
    }

    fun deleteSession(id: String) {
        writableDatabase.delete("turns", "session_id=?", arrayOf(id))
        writableDatabase.delete("runs", "session_id=?", arrayOf(id))
        writableDatabase.delete("sessions", "id=?", arrayOf(id))
    }

    // ── turns ──────────────────────────────────────────────────────────────

    fun addTurn(sessionId: String, role: String, content: String, meta: JsonObject = JsonObject(emptyMap())): Long {
        val id = writableDatabase.insert("turns", null, ContentValues().apply {
            put("session_id", sessionId); put("role", role); put("content", content); put("meta", meta.toString()); put("created", now())
        })
        touch(sessionId)
        return id
    }

    fun turns(sessionId: String, limit: Int = 500): List<JsonObject> =
        readableDatabase.rawQuery(
            "SELECT id, role, content, meta, created FROM (SELECT * FROM turns WHERE session_id=? ORDER BY id DESC LIMIT ?) ORDER BY id",
            arrayOf(sessionId, limit.toString()),
        ).use { c ->
            buildList {
                while (c.moveToNext()) add(jsonOf(
                    "id" to c.getLong(0), "role" to c.getString(1), "content" to c.getString(2),
                    "meta" to runCatching { JsonCodec.parseToJsonElement(c.getString(3)).obj() }.getOrDefault(JsonObject(emptyMap())),
                    "created_at" to c.getDouble(4),
                ))
            }
        }

    // ── memory ─────────────────────────────────────────────────────────────

    /** Saves a fact (25.7: with its kind, source and status; the full-text index follows). An exact duplicate returns the old id. */
    fun addFact(content: String, kind: String = "fact", source: String = "manual", status: String = "live", title: String = ""): Long {
        val clean = content.trim().take(if (kind == "note") 20_000 else 1000)
        readableDatabase.rawQuery("SELECT id FROM facts WHERE content=? AND kind=?", arrayOf(clean, kind)).use { if (it.moveToFirst()) return it.getLong(0) }
        val db = writableDatabase
        db.beginTransaction()
        try {
            val id = db.insert("facts", null, ContentValues().apply {
                put("content", clean); put("created", now()); put("kind", kind); put("source", source); put("status", status); put("title", title.take(200))
            })
            db.execSQL("INSERT INTO facts_fts(docid, content) VALUES(?, ?)", arrayOf<Any>(id, "$title\n$clean".trim()))
            db.setTransactionSuccessful()
            return id
        } finally { db.endTransaction() }
    }

    /** Facts newest first, or (with a query) the best BM25 matches; live ones unless [status] says otherwise. */
    fun facts(query: String = "", limit: Int = 200, kind: String = "", status: String = "live"): List<JsonObject> {
        val match = DeviceMemory.ftsQuery(query)
        val where = buildList { if (status.isNotEmpty()) add("f.status=?"); if (kind.isNotEmpty()) add("f.kind=?") }
        val wArgs = buildList { if (status.isNotEmpty()) add(status); if (kind.isNotEmpty()) add(kind) }
        val cols = "f.id, f.content, f.created, f.kind, f.source, f.status, f.title"
        fun row(c: android.database.Cursor, score: Double?) = jsonOf("id" to c.getLong(0), "content" to c.getString(1), "created_at" to c.getDouble(2),
            "kind" to c.getString(3), "source" to c.getString(4), "status" to c.getString(5), "title" to c.getString(6), "score" to score)
        if (match.isEmpty()) {
            val sql = "SELECT $cols FROM facts f" + (if (where.isEmpty()) "" else " WHERE " + where.joinToString(" AND ")) + " ORDER BY f.id DESC LIMIT ?"
            return readableDatabase.rawQuery(sql, (wArgs + limit.toString()).toTypedArray()).use { c -> buildList { while (c.moveToNext()) add(row(c, null)) } }
        }
        val sql = "SELECT $cols, matchinfo(facts_fts, 'pcnalx') FROM facts_fts JOIN facts f ON f.id = facts_fts.docid WHERE facts_fts MATCH ?" +
            where.joinToString("") { " AND $it" }
        val hits = readableDatabase.rawQuery(sql, (listOf(match) + wArgs).toTypedArray()).use { c ->
            buildList { while (c.moveToNext()) add(row(c, DeviceMemory.bm25(c.getBlob(7)))) }
        }
        return hits.sortedByDescending { it.d("score") ?: 0.0 }.take(limit)
    }

    fun deleteFact(id: Long): Boolean {
        writableDatabase.execSQL("DELETE FROM facts_fts WHERE docid=?", arrayOf(id))
        return writableDatabase.delete("facts", "id=?", arrayOf(id.toString())) > 0
    }

    fun setFactStatus(id: Long, status: String): Boolean =
        writableDatabase.update("facts", ContentValues().apply { put("status", status) }, "id=?", arrayOf(id.toString())) > 0

    fun countFacts(status: String = "live", kind: String = ""): Int = readableDatabase.rawQuery(
        "SELECT COUNT(*) FROM facts WHERE status=?" + if (kind.isNotEmpty()) " AND kind=?" else "", listOfNotNull(status, kind.ifEmpty { null }).toTypedArray()
    ).use { it.moveToFirst(); it.getInt(0) }

    // ── sub-agent runs ─────────────────────────────────────────────────────

    fun saveRun(run: JsonObject) {
        writableDatabase.insertWithOnConflict("runs", null, ContentValues().apply {
            put("id", run["id"]?.toString()?.trim('"')); put("session_id", run["session_id"]?.toString()?.trim('"'))
            put("body", run.toString()); put("created", now())
        }, SQLiteDatabase.CONFLICT_REPLACE)
    }

    fun runs(sessionId: String, limit: Int = 50): List<JsonObject> =
        readableDatabase.rawQuery("SELECT body FROM runs WHERE session_id=? ORDER BY created DESC LIMIT ?", arrayOf(sessionId, limit.toString())).use { c ->
            buildList { while (c.moveToNext()) runCatching { JsonCodec.parseToJsonElement(c.getString(0)).obj() }.getOrNull()?.let(::add) }
        }

    // ── inbox (Phase 25.0): what the agent told the user, kept on the phone ──

    fun addInbox(title: String, body: String, kind: String = "message", sessionId: String = "", meta: JsonObject? = null): Long {
        val id = writableDatabase.insert("inbox", null, ContentValues().apply {
            put("created", now()); put("title", title.take(200)); put("body", body.take(20_000)); put("kind", kind)
            put("session_id", sessionId); put("meta", meta?.toString())
        })
        writableDatabase.execSQL("DELETE FROM inbox WHERE id <= ?", arrayOf<Any>(id - INBOX_KEEP))
        return id
    }

    /** Newest first, after [after] (the server's `/api/devices/inbox` shape). */
    fun inbox(after: Long = 0, limit: Int = 50): List<JsonObject> =
        readableDatabase.rawQuery("SELECT id, created, title, body, kind, session_id, meta FROM inbox WHERE id > ? ORDER BY id DESC LIMIT ?",
            arrayOf(after.toString(), limit.coerceIn(1, 200).toString())).use { c ->
            buildList {
                while (c.moveToNext()) {
                    val meta = c.getString(6)?.let { runCatching { JsonCodec.parseToJsonElement(it) as? JsonObject }.getOrNull() }
                    val pairs = mutableListOf<Pair<String, Any?>>("id" to c.getLong(0), "created" to c.getDouble(1), "title" to c.getString(2),
                        "body" to c.getString(3), "kind" to c.getString(4), "session_id" to c.getString(5))
                    if (meta != null) pairs += "meta" to meta
                    add(jsonOf(*pairs.toTypedArray()))
                }
            }
        }

    // ── held actions (D-13): steps an unattended run left for the user ──────

    fun holdAction(sessionId: String, tool: String, args: JsonObject, reason: String): String {
        val id = UUID.randomUUID().toString().replace("-", "").take(12)
        writableDatabase.insert("held_actions", null, ContentValues().apply {
            put("id", id); put("session_id", sessionId); put("tool", tool); put("args", args.toString()); put("reason", reason); put("created", now())
        })
        return id
    }

    fun heldActions(status: String = "waiting", sessionId: String? = null): List<JsonObject> {
        val where = "status=?" + if (sessionId != null) " AND session_id=?" else ""
        val args = listOfNotNull(status, sessionId).toTypedArray()
        return readableDatabase.rawQuery("SELECT id, session_id, tool, args, reason, status, created FROM held_actions WHERE $where ORDER BY created", args).use { c ->
            buildList {
                while (c.moveToNext()) add(jsonOf("id" to c.getString(0), "session_id" to c.getString(1), "tool" to c.getString(2),
                    "args" to runCatching { JsonCodec.parseToJsonElement(c.getString(3)).obj() }.getOrDefault(JsonObject(emptyMap())),
                    "reason" to c.getString(4), "status" to c.getString(5), "created" to c.getDouble(6)))
            }
        }
    }

    // ── audit (25.2): what each tool call did and why the gate let it ──────

    fun audit(sessionId: String, tool: String, args: JsonObject, summary: String, ok: Boolean, decision: JsonObject?): Long {
        val id = writableDatabase.insert("audit", null, ContentValues().apply {
            put("session_id", sessionId); put("tool", tool); put("args", args.toString().take(4000)); put("summary", summary.take(400))
            put("ok", if (ok) 1 else 0); put("created", now()); put("decision", decision?.toString())
        })
        writableDatabase.execSQL("DELETE FROM audit WHERE id <= ?", arrayOf<Any>(id - AUDIT_KEEP))
        return id
    }

    /** Newest first, in the server's `recent_audit` shape (`at` is epoch seconds here). */
    fun recentAudit(limit: Int = 50): List<JsonObject> =
        readableDatabase.rawQuery("SELECT id, session_id, tool, args, summary, ok, created, decision FROM audit ORDER BY id DESC LIMIT ?",
            arrayOf(limit.coerceIn(1, 500).toString())).use { c ->
            buildList {
                while (c.moveToNext()) {
                    val args = c.getString(3)
                    add(jsonOf("id" to c.getLong(0), "session_id" to c.getString(1), "tool" to c.getString(2),
                        "args" to args.take(200) + if (args.length > 200) "…" else "", "summary" to c.getString(4).take(200),
                        "ok" to (c.getInt(5) == 1), "at" to c.getDouble(6),
                        "decision" to c.getString(7)?.let { runCatching { JsonCodec.parseToJsonElement(it) as? JsonObject }.getOrNull() }))
                }
            }
        }

    /** Audit rows of one chat between two times (a run's tool calls, 25.3). */
    fun auditBetween(sessionId: String, from: Double, to: Double): List<JsonObject> =
        readableDatabase.rawQuery("SELECT tool, ok, decision, args FROM audit WHERE session_id=? AND created>=? AND created<=? ORDER BY id",
            arrayOf(sessionId, from.toString(), to.toString())).use { c ->
            buildList {
                while (c.moveToNext()) add(jsonOf("tool" to c.getString(0), "name" to c.getString(0), "ok" to (c.getInt(1) == 1),
                    "decision" to c.getString(2)?.let { runCatching { JsonCodec.parseToJsonElement(it) as? JsonObject }.getOrNull() },
                    "args" to c.getString(3).take(200)))
            }
        }

    // ── routines and watchers (25.3): the server's JSON records, one per row ──

    private fun autoTable(kind: String) = when (kind) { "routine" -> "routines"; "watcher" -> "watchers"; else -> error("kind") }

    fun automations(kind: String): List<JsonObject> =
        readableDatabase.rawQuery("SELECT id, data FROM ${autoTable(kind)} ORDER BY id", null).use { c ->
            buildList {
                while (c.moveToNext()) {
                    val o = runCatching { JsonCodec.parseToJsonElement(c.getString(1)).obj() }.getOrNull() ?: continue
                    add(JsonObject(o + ("id" to JsonPrimitive(c.getLong(0)))))
                }
            }
        }

    fun automation(kind: String, id: Long): JsonObject? = automations(kind).firstOrNull { it.l("id") == id }

    /** Saves a new record and returns it with its id. */
    fun addAutomation(kind: String, data: JsonObject): JsonObject {
        val id = writableDatabase.insert(autoTable(kind), null, ContentValues().apply { put("data", JsonObject(data - "id").toString()) })
        return JsonObject(data + ("id" to JsonPrimitive(id)))
    }

    fun saveAutomation(kind: String, data: JsonObject): Boolean =
        writableDatabase.update(autoTable(kind), ContentValues().apply { put("data", JsonObject(data - "id").toString()) },
            "id=?", arrayOf(data.l("id").toString())) > 0

    fun deleteAutomation(kind: String, id: Long): Boolean = writableDatabase.delete(autoTable(kind), "id=?", arrayOf(id.toString())) > 0

    // ── reminders (25.3) ───────────────────────────────────────────────────

    fun addReminder(text: String, dueSec: Double): Long = writableDatabase.insert("reminders", null, ContentValues().apply {
        put("text", text.take(500)); put("due", dueSec); put("created", now())
    })

    /** Waiting reminders (soonest first), or every reminder with [status] "". */
    fun reminders(status: String = "waiting"): List<JsonObject> {
        val where = if (status.isBlank()) "" else " WHERE status=?"
        return readableDatabase.rawQuery("SELECT id, text, due, created, status, fired_at FROM reminders$where ORDER BY due",
            if (status.isBlank()) null else arrayOf(status)).use { c ->
            buildList {
                while (c.moveToNext()) add(jsonOf("id" to c.getLong(0), "text" to c.getString(1), "due" to c.getDouble(2),
                    "created" to c.getDouble(3), "status" to c.getString(4), "fired_at" to if (c.isNull(5)) null else c.getDouble(5)))
            }
        }
    }

    fun setReminderStatus(id: Long, status: String, firedAt: Double? = null): Boolean =
        writableDatabase.update("reminders", ContentValues().apply { put("status", status); firedAt?.let { put("fired_at", it) } },
            "id=?", arrayOf(id.toString())) > 0

    // ── automation runs (25.3): the server's `automation_store` on the phone ──

    fun startRun(kind: String, automationId: String, name: String, trigger: String = "schedule",
                 startedAt: Double = now(), event: JsonObject? = null): String {
        val id = UUID.randomUUID().toString().replace("-", "").take(16)
        writableDatabase.insert("automation_runs", null, ContentValues().apply {
            put("id", id); put("kind", kind); put("automation_id", automationId); put("name", name.take(200)); put("trigger", trigger)
            put("started_at", startedAt); put("status", "running"); put("event", event?.toString())
        })
        return id
    }

    /** Closes a run (summary, error, gate_decision, gate_reason, session_id, tool_steps, delivery). */
    fun finishRun(id: String, status: String, finishedAt: Double = now(), fields: Map<String, Any?> = emptyMap()): JsonObject? {
        require(status in RUN_STATUSES && status != "running") { "not a finished run status: $status" }
        val started = readableDatabase.rawQuery("SELECT started_at FROM automation_runs WHERE id=?", arrayOf(id)).use {
            if (it.moveToFirst()) it.getDouble(0) else null
        } ?: return null
        writableDatabase.update("automation_runs", ContentValues().apply {
            put("status", status); put("finished_at", finishedAt); put("duration_ms", maxOf(0L, Math.round((finishedAt - started) * 1000)))
            for ((k, v) in fields) when {
                v == null -> {}
                k == "delivery" -> put(k, toJson(v).toString())
                k == "summary" || k == "error" -> put(k, v.toString().take(2000))
                k == "tool_steps" || k == "tokens_in" || k == "tokens_out" -> put(k, (v as Number).toInt())
                k in setOf("gate_decision", "gate_reason", "session_id") -> put(k, v.toString())
                else -> error("unknown run field: $k")
            }
        }, "id=?", arrayOf(id))
        return automationRun(id)
    }

    private fun runRow(c: android.database.Cursor): JsonObject {
        val pairs = mutableListOf<Pair<String, Any?>>()
        for (i in 0 until c.columnCount) {
            val k = c.getColumnName(i)
            pairs += k to when {
                c.isNull(i) -> null
                k == "delivery" || k == "event" -> runCatching { JsonCodec.parseToJsonElement(c.getString(i)) }.getOrDefault(JsonPrimitive(c.getString(i)))
                c.getType(i) == android.database.Cursor.FIELD_TYPE_INTEGER -> c.getLong(i)
                c.getType(i) == android.database.Cursor.FIELD_TYPE_FLOAT -> c.getDouble(i)
                else -> c.getString(i)
            }
        }
        return jsonOf(*pairs.toTypedArray())
    }

    fun automationRun(id: String): JsonObject? = readableDatabase.rawQuery("SELECT * FROM automation_runs WHERE id=?", arrayOf(id)).use {
        if (it.moveToFirst()) runRow(it) else null
    }

    /** Newest first, filtered by any of kind / automation / status / since. */
    fun automationRuns(kind: String = "", automationId: String = "", status: String = "", since: Double? = null,
             limit: Int = 50, offset: Int = 0): List<JsonObject> {
        val where = mutableListOf<String>(); val args = mutableListOf<String>()
        if (kind.isNotBlank()) { where += "kind=?"; args += kind }
        if (automationId.isNotBlank()) { where += "automation_id=?"; args += automationId }
        if (status.isNotBlank()) { where += "status=?"; args += status }
        if (since != null) { where += "started_at>=?"; args += since.toString() }
        val sql = "SELECT * FROM automation_runs" + (if (where.isEmpty()) "" else " WHERE " + where.joinToString(" AND ")) +
            " ORDER BY started_at DESC, rowid DESC LIMIT ${limit.coerceIn(1, 500)} OFFSET ${offset.coerceAtLeast(0)}"
        return readableDatabase.rawQuery(sql, args.toTypedArray()).use { c -> buildList { while (c.moveToNext()) add(runRow(c)) } }
    }

    /** Last status and time, success rate and run count of one automation (the server's `automation_run_stats`). */
    fun runStats(kind: String, automationId: String): JsonObject {
        val last = automationRuns(kind, automationId, limit = 1).firstOrNull()
        val rated = RATED.joinToString(",") { "'$it'" }
        val ok = SUCCESS.joinToString(",") { "'$it'" }
        val (n, good) = readableDatabase.rawQuery("SELECT count(*), sum(CASE WHEN status IN ($ok) THEN 1 ELSE 0 END) FROM automation_runs " +
            "WHERE kind=? AND automation_id=? AND status IN ($rated)", arrayOf(kind, automationId)).use {
            it.moveToFirst(); it.getInt(0) to it.getInt(1)
        }
        val total = readableDatabase.rawQuery("SELECT count(*) FROM automation_runs WHERE kind=? AND automation_id=?", arrayOf(kind, automationId))
            .use { it.moveToFirst(); it.getInt(0) }
        return jsonOf("runs" to total, "last_run_id" to last?.s("id"), "last_status" to last?.s("status"),
            "last_run_at" to last?.d("started_at"), "last_duration_ms" to last?.get("duration_ms"),
            "success_rate" to if (n > 0) Math.round(good * 1000.0 / n) / 1000.0 else null)
    }

    /** Failed runs in a row, counting back from the newest rated run. */
    fun failuresInARow(kind: String, automationId: String): Int {
        val rated = RATED.joinToString(",") { "'$it'" }
        return readableDatabase.rawQuery("SELECT status FROM automation_runs WHERE kind=? AND automation_id=? AND status IN ($rated) " +
            "ORDER BY started_at DESC, rowid DESC LIMIT 50", arrayOf(kind, automationId)).use { c ->
            var n = 0
            while (c.moveToNext() && c.getString(0) == "failed") n++
            n
        }
    }

    /** Runs left `running` when the app stopped mid-run become `cancelled`. */
    fun closeStaleRuns(reason: String = "the app stopped during this run", olderThan: Double = now()): Int {
        val t = now()
        writableDatabase.execSQL("UPDATE automation_runs SET status='cancelled', finished_at=?, duration_ms=CAST((? - started_at) * 1000 AS INTEGER), " +
            "error=COALESCE(error, ?) WHERE status='running' AND started_at < ?", arrayOf<Any>(t, t, reason, olderThan))
        return readableDatabase.rawQuery("SELECT changes()", null).use { it.moveToFirst(); it.getInt(0) }
    }

    /** Deletes runs older than [maxAgeDays] beyond the newest [keep] of their automation. */
    fun pruneRuns(keep: Int = 200, maxAgeDays: Double = 90.0, nowSec: Double = now()): Int {
        val cutoff = nowSec - maxAgeDays * 86400
        var n = 0
        val groups = readableDatabase.rawQuery("SELECT DISTINCT kind, automation_id FROM automation_runs", null)
            .use { c -> buildList { while (c.moveToNext()) add(c.getString(0) to c.getString(1)) } }
        for ((k, a) in groups) {
            val old = readableDatabase.rawQuery("SELECT id FROM automation_runs WHERE kind=? AND automation_id=? ORDER BY started_at DESC, rowid DESC " +
                "LIMIT -1 OFFSET ?", arrayOf(k, a, keep.toString())).use { c -> buildList { while (c.moveToNext()) add(c.getString(0)) } }
            for (id in old) n += writableDatabase.delete("automation_runs", "id=? AND status!='running' AND started_at<?", arrayOf(id, cutoff.toString()))
        }
        return n
    }

    // ── settings ───────────────────────────────────────────────────────────

    fun get(key: String): String? = readableDatabase.rawQuery("SELECT v FROM kv WHERE k=?", arrayOf(key)).use { if (it.moveToFirst()) it.getString(0) else null }

    fun put(key: String, value: String) {
        writableDatabase.insertWithOnConflict("kv", null, ContentValues().apply { put("k", key); put("v", value) }, SQLiteDatabase.CONFLICT_REPLACE)
    }
}
