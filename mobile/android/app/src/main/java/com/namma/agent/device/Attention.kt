package com.namma.agent.device

import android.content.ContentValues
import android.database.Cursor
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.obj
import com.namma.agent.data.s
import com.namma.agent.data.toJson
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.time.Instant
import java.time.LocalTime
import java.time.ZoneId
import java.time.ZonedDateTime
import java.util.Locale
import java.util.UUID

/** The agent tried to close (or reopen) a task: only the user does that (Phase 20.4). */
class TaskDoneByAgent(message: String) : IllegalArgumentException(message)

/**
 * Phase 25.4: the server's `proactive_store` on the phone — nudges (every proactive
 * message with its decision and "why"), the learned per-category weights, and Tasks.
 * Rows come back in the server's JSON shapes, so the Tasks screen and the inbox work
 * unchanged.
 */
class ProactiveStore(private val db: DeviceDb, private val clock: () -> Double = { System.currentTimeMillis() / 1000.0 }) {
    private val w get() = db.writableDatabase

    companion object {
        val TASK_STATUSES = listOf("proposed", "in_progress", "waiting", "done", "dismissed")
        val TASK_KINDS = listOf("task", "follow_up", "commitment", "draft")
        val OPEN_STATUSES = listOf("proposed", "in_progress", "waiting")
        val FEEDBACK = listOf("acted", "opened", "dismissed", "not_useful")
        private val TASK_FIELDS = setOf("title", "detail", "status", "due_at", "draft", "action", "result", "who", "category", "direction")
        private val NUDGE_FIELDS = setOf("status", "folded_at", "feedback", "feedback_at", "delivery")

        fun ContentValues.putAny(k: String, v: Any?) {
            when (v) {
                null, JsonNull -> putNull(k)
                is String -> put(k, v)
                is Int -> put(k, v.toLong())
                is Long -> put(k, v)
                is Double -> put(k, v)
                is Float -> put(k, v.toDouble())
                is Boolean -> put(k, if (v) 1L else 0L)
                is JsonPrimitive -> if (v.isString) put(k, v.content) else put(k, v.content.toDoubleOrNull() ?: 0.0)
                is JsonElement -> put(k, v.toString())
                else -> put(k, toJson(v).toString())
            }
        }
    }

    /** Every column as JSON; [json] columns are parsed back from their text. */
    private fun rows(sql: String, args: Array<String>, json: Map<String, JsonElement> = emptyMap()): List<JsonObject> =
        db.readableDatabase.rawQuery(sql, args).use { c ->
            buildList {
                while (c.moveToNext()) {
                    val m = LinkedHashMap<String, JsonElement>()
                    for (i in 0 until c.columnCount) {
                        val name = c.getColumnName(i)
                        m[name] = when (c.getType(i)) {
                            Cursor.FIELD_TYPE_NULL -> json[name] ?: JsonNull
                            Cursor.FIELD_TYPE_INTEGER -> JsonPrimitive(c.getLong(i))
                            Cursor.FIELD_TYPE_FLOAT -> JsonPrimitive(c.getDouble(i))
                            else -> c.getString(i).let { s ->
                                if (name in json) runCatching { JsonCodec.parseToJsonElement(s) }.getOrDefault(json[name] ?: JsonNull)
                                else JsonPrimitive(s)
                            }
                        }
                    }
                    add(JsonObject(m))
                }
            }
        }

    // ── nudges ──────────────────────────────────────────────────────────────

    private val nudgeJson = mapOf("delivery" to JsonArray(emptyList()))

    fun addNudge(row: Map<String, Any?>): String {
        val id = row["id"] as? String ?: UUID.randomUUID().toString().replace("-", "").take(16)
        w.insert("nudges", null, ContentValues().apply {
            putAny("id", id)
            for ((k, v) in row) if (k != "id") putAny(k, v)
        })
        return id
    }

    fun updateNudge(id: String, fields: Map<String, Any?>) {
        val sets = fields.filterKeys { it in NUDGE_FIELDS }
        if (sets.isEmpty()) return
        w.update("nudges", ContentValues().apply { for ((k, v) in sets) putAny(k, v) }, "id=?", arrayOf(id))
    }

    fun nudge(id: String): JsonObject? = rows("SELECT * FROM nudges WHERE id=?", arrayOf(id), nudgeJson).firstOrNull()

    fun nudges(limit: Int = 50, status: String? = null, since: Double? = null, source: String? = null): List<JsonObject> {
        val where = mutableListOf<String>(); val args = mutableListOf<String>()
        status?.let { where += "status=?"; args += it }
        since?.let { where += "created_at>=?"; args += it.toString() }
        source?.let { where += "source=?"; args += it }
        val sql = "SELECT * FROM nudges" + (if (where.isEmpty()) "" else " WHERE " + where.joinToString(" AND ")) +
            " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        return rows(sql, (args + limit.toString()).toTypedArray(), nudgeJson)
    }

    private fun count(sql: String, vararg args: String): Int =
        db.readableDatabase.rawQuery(sql, args).use { if (it.moveToFirst()) it.getInt(0) else 0 }

    /** Nudges the budget pushed (`now`) since [since]; explicit ones don't count. */
    fun countPushes(since: Double): Int = count("SELECT count(*) FROM nudges WHERE decision='now' AND created_at>=?", since.toString())

    fun recentDismissals(category: String, since: Double): Int =
        count("SELECT count(*) FROM nudges WHERE category=? AND feedback IN ('dismissed','not_useful') AND feedback_at>=?", category, since.toString())

    fun seenDedupe(dedupe: String, since: Double): Boolean =
        dedupe.isNotEmpty() && count("SELECT count(*) FROM nudges WHERE dedupe=? AND created_at>=?", dedupe, since.toString()) > 0

    fun nudgeForRun(runId: String): JsonObject? =
        rows("SELECT * FROM nudges WHERE run_id=? ORDER BY created_at DESC LIMIT 1", arrayOf(runId), nudgeJson).firstOrNull()

    // ── learned weights ─────────────────────────────────────────────────────

    fun weightCounts(category: String): JsonObject =
        rows("SELECT * FROM attention_weights WHERE category=?", arrayOf(category)).firstOrNull()
            ?: jsonOf("category" to category, "acted" to 0.0, "opened" to 0.0, "dismissed" to 0.0, "not_useful" to 0.0, "updated_at" to null)

    fun allWeightCounts(): List<JsonObject> = rows("SELECT * FROM attention_weights ORDER BY category", emptyArray())

    fun bumpWeight(category: String, outcome: String, amount: Double = 1.0): JsonObject {
        require(outcome in FEEDBACK) { "unknown feedback $outcome" }
        w.execSQL("INSERT OR IGNORE INTO attention_weights(category, updated_at) VALUES (?, ?)", arrayOf<Any>(category, clock()))
        w.execSQL("UPDATE attention_weights SET $outcome=$outcome+?, updated_at=? WHERE category=?", arrayOf<Any>(amount, clock(), category))
        return weightCounts(category)
    }

    fun resetWeights(category: String? = null) {
        if (category.isNullOrBlank()) w.delete("attention_weights", null, null)
        else w.delete("attention_weights", "category=?", arrayOf(category))
    }

    // ── tasks ───────────────────────────────────────────────────────────────

    private val taskJson = mapOf("action" to JsonNull)

    fun addTask(title: String, detail: String = "", kind: String = "task", status: String = "proposed", source: String = "agent",
                sourceRef: String = "", direction: String = "", who: String = "", category: String = "", dueAt: Double? = null,
                draft: String = "", action: JsonObject? = null): JsonObject {
        val t = title.trim()
        require(t.isNotEmpty()) { "a task needs a title" }
        require(kind in TASK_KINDS) { "unknown task kind '$kind'" }
        require(status in TASK_STATUSES && status != "done") { "a new task can't start as '$status'" }
        val now = clock()
        val id = w.insert("tasks", null, ContentValues().apply {
            put("title", t.take(300)); put("detail", detail); put("kind", kind); put("status", status); put("source", source)
            put("source_ref", sourceRef); put("direction", direction); put("who", who); put("category", category)
            putAny("due_at", dueAt); put("draft", draft); putAny("action", action); put("created_at", now); put("updated_at", now)
        })
        return task(id)!!
    }

    fun task(id: Long): JsonObject? = rows("SELECT * FROM tasks WHERE id=?", arrayOf(id.toString()), taskJson).firstOrNull()

    fun findTask(kind: String, sourceRef: String): JsonObject? =
        if (sourceRef.isEmpty()) null
        else rows("SELECT * FROM tasks WHERE kind=? AND source_ref=? ORDER BY id DESC LIMIT 1", arrayOf(kind, sourceRef), taskJson).firstOrNull()

    /** Waiting first, then proposed, in progress and the rest; soonest due first; newest first. */
    fun tasks(status: String? = null, kind: String? = null, openOnly: Boolean = false, limit: Int = 200): List<JsonObject> {
        val where = mutableListOf<String>(); val args = mutableListOf<String>()
        if (!status.isNullOrBlank()) { where += "status=?"; args += status }
        else if (openOnly) { where += "status IN ('proposed','in_progress','waiting')" }
        if (!kind.isNullOrBlank()) { where += "kind=?"; args += kind }
        val sql = "SELECT * FROM tasks" + (if (where.isEmpty()) "" else " WHERE " + where.joinToString(" AND ")) +
            " ORDER BY CASE status WHEN 'waiting' THEN 0 WHEN 'proposed' THEN 1 WHEN 'in_progress' THEN 2 ELSE 3 END, " +
            "COALESCE(due_at, 9e18), id DESC LIMIT ?"
        return rows(sql, (args + limit.toString()).toTypedArray(), taskJson)
    }

    /** Edits a task. Only [byUser] may mark it done or reopen a done one: the agent proposes, the user closes. */
    fun updateTask(id: Long, byUser: Boolean, fields: Map<String, Any?>): JsonObject {
        val task = task(id) ?: throw NoSuchElementException("no task $id")
        val sets = LinkedHashMap(fields.filterKeys { it in TASK_FIELDS })
        (sets["status"] as? String)?.let { st ->
            require(st in TASK_STATUSES) { "unknown status '$st'" }
            if (st == "done" && !byUser) throw TaskDoneByAgent("only the user can mark a task done")
            if (task.s("status") == "done" && st != "done" && !byUser) throw TaskDoneByAgent("only the user can reopen a finished task")
            if (st == "done") { sets["done_at"] = clock(); sets["done_by"] = "user" }
        }
        if (sets.isEmpty()) return task
        sets["updated_at"] = clock()
        w.update("tasks", ContentValues().apply { for ((k, v) in sets) putAny(k, v) }, "id=?", arrayOf(id.toString()))
        return task(id)!!
    }

    fun deleteTask(id: Long): Boolean = w.delete("tasks", "id=?", arrayOf(id.toString())) > 0

    /** The user's own chat messages since [since] (for the commitment tracker; one-word replies skipped). */
    fun recentOwnText(since: Double, limit: Int = 30): List<JsonObject> =
        db.readableDatabase.rawQuery("SELECT id, content, created FROM turns WHERE role='user' AND created>=? ORDER BY id DESC LIMIT ?",
            arrayOf(since.toString(), limit.toString())).use { c ->
            buildList {
                while (c.moveToNext()) {
                    val text = c.getString(1).orEmpty().trim()
                    if (text.length < 25 || text.startsWith("[") || text.startsWith("/")) continue
                    add(jsonOf("id" to "turn:${c.getLong(0)}", "label" to "You (chat message)", "sent" to true, "from" to "you",
                        "to" to "", "subject" to "", "date" to c.getDouble(2), "text" to text.take(1500)))
                }
            }
        }
}

/** A proactive message before the budget has decided on it (`attention.Candidate`). */
data class Candidate(
    val source: String, val category: String, val title: String, val body: String,
    val urgency: Double = 0.5, val relevance: Double = 0.5, val confidence: Double = 0.8,
    /** Something the user asked for in so many words (a reminder): always sent, never counted. */
    val explicit: Boolean = false,
    val why: String = "", val dedupe: String = "", val icon: String = "🔔",
    val taskId: Long? = null, val runId: String? = null,
)

/** The pure rules of the attention budget (`attention.py`), unit-tested without a phone. */
object AttentionRules {
    const val COST_MEETING = 0.40
    const val COST_FOCUS = 0.50
    const val COST_DRIVING = 0.60    // 24.3: the situation summary says you're driving
    const val COST_PER_DISMISSAL = 0.10
    const val COST_DISMISSALS_MAX = 0.30

    val DEFAULTS: JsonObject = jsonOf(
        "enabled" to true, "daily_budget" to 6, "quiet_hours" to jsonOf("start" to "22:00", "end" to "07:00"),
        "now_threshold" to 0.30, "batch_threshold" to 0.08, "weights" to jsonOf(),
        "brief" to jsonOf("enabled" to true, "morning" to "08:00", "evening" to "19:00", "location" to "", "home" to ""),
        "auto_categories" to emptyList<String>(), "follow_up_days" to 3, "follow_ups" to true, "commitments" to true, "bills" to true,
    )

    /** Saved settings over the defaults (nested quiet_hours and brief merged key by key). */
    fun settings(raw: JsonObject?): JsonObject {
        val r = raw ?: JsonObject(emptyMap())
        val out = LinkedHashMap<String, JsonElement>(DEFAULTS)
        for ((k, v) in r) if (v !is JsonNull) out[k] = v
        out["quiet_hours"] = JsonObject(DEFAULTS.o("quiet_hours") + r.o("quiet_hours"))
        out["brief"] = JsonObject(DEFAULTS.o("brief") + r.o("brief"))
        out["weights"] = r.o("weights")
        return JsonObject(out)
    }

    /** The Beta-mean weight 2(a+1)/(a+b+2), clamped to [0.2, 2.0]; a = acted + ½·opened, b = dismissed + 2·not_useful. */
    fun weightFrom(counts: JsonObject): Double {
        val a = (counts.d("acted") ?: 0.0) + 0.5 * (counts.d("opened") ?: 0.0)
        val b = (counts.d("dismissed") ?: 0.0) + 2.0 * (counts.d("not_useful") ?: 0.0)
        return (2.0 * (a + 1.0) / (a + b + 2.0)).coerceIn(0.2, 2.0)
    }

    fun hm(value: String): Pair<Int, Int>? {
        val p = value.trim().split(":")
        if (p.size != 2) return null
        val h = p[0].toIntOrNull() ?: return null
        val m = p[1].toIntOrNull() ?: return null
        return Math.floorMod(h, 24) to Math.floorMod(m, 60)
    }

    private fun minutes(t: Pair<Int, Int>) = t.first * 60 + t.second

    /** Quiet hours, including a span across midnight (22:00–07:00). */
    fun inQuietHours(now: LocalTime, quiet: JsonObject): Boolean {
        val start = hm(quiet.s("start")) ?: return false
        val end = hm(quiet.s("end")) ?: return false
        if (start == end) return false
        val cur = now.hour * 60 + now.minute
        val s = minutes(start); val e = minutes(end)
        return if (s < e) cur in s until e else cur >= s || cur < e
    }

    /** True when today's [hhmm] slot has passed (by under 3 hours) and it hasn't run since. */
    fun nextSlotDue(now: ZonedDateTime, hhmm: String, lastRun: Double?): Boolean {
        val t = hm(hhmm) ?: return false
        val slot = now.withHour(t.first).withMinute(t.second).withSecond(0).withNano(0)
        if (now.isBefore(slot) || now.toEpochSecond() - slot.toEpochSecond() > 3 * 3600) return false
        return lastRun == null || lastRun < slot.toEpochSecond()
    }

    /** The next moment [hhmm] is due: today's slot if it's ahead or still due, else tomorrow's. */
    fun nextSlotAt(now: ZonedDateTime, hhmm: String, lastRun: Double?): Double? {
        val t = hm(hhmm) ?: return null
        val slot = now.withHour(t.first).withMinute(t.second).withSecond(0).withNano(0)
        return when {
            now.isBefore(slot) -> slot.toEpochSecond().toDouble()
            nextSlotDue(now, hhmm, lastRun) -> now.toEpochSecond().toDouble()
            else -> slot.plusDays(1).toEpochSecond().toDouble()
        }
    }

    fun f2(x: Double): String = String.format(Locale.US, "%.2f", x)

    fun dayStart(now: ZonedDateTime): Double = now.toLocalDate().atStartOfDay(now.zone).toEpochSecond().toDouble()
}

/**
 * The attention budget on the phone (Phase 25.4, `attention.Attention`): every
 * proactive message is scored, then sent now, held for the next brief, or dropped,
 * with a plain-language "why". Learning is the same deterministic bandit — no model
 * calls. [deliver] sends a nudge now; [context] says whether the user is in a
 * meeting or on Do Not Disturb (a failure reads as "free").
 */
class Attention(
    val store: ProactiveStore,
    private val kv: DeviceDb,
    private val deliver: (Candidate, JsonObject) -> List<JsonObject>,
    private val context: () -> Attention.Context = { Attention.Context() },
    private val clock: () -> Double = { System.currentTimeMillis() / 1000.0 },
    private val zone: () -> ZoneId = { ZoneId.systemDefault() },
) {
    data class Context(val inMeeting: Boolean = false, val focus: Boolean = false, val driving: Boolean = false)
    data class Decision(val decision: String, val base: Double, val weight: Double, val cost: Double, val score: Double, val why: String)

    private val lock = Any()

    fun settings(): JsonObject = AttentionRules.settings(
        kv.get(K_SETTINGS)?.let { runCatching { JsonCodec.parseToJsonElement(it).obj() }.getOrNull() })

    fun saveSettings(raw: JsonObject) = kv.put(K_SETTINGS, raw.toString())

    /** The stored overrides (what Settings changed), not merged with the defaults. */
    fun rawSettings(): JsonObject = kv.get(K_SETTINGS)?.let { runCatching { JsonCodec.parseToJsonElement(it).obj() }.getOrNull() }
        ?: JsonObject(emptyMap())

    fun now(): ZonedDateTime = Instant.ofEpochMilli((clock() * 1000).toLong()).atZone(zone())

    /** Focus the user started (Settings / the API): until [until], or 8 hours. */
    fun setFocus(on: Boolean, until: Double? = null) =
        kv.put(K_FOCUS, if (on) (until ?: (clock() + 8 * 3600)).toString() else "0")

    private fun ownFocus(): Boolean = (kv.get(K_FOCUS)?.toDoubleOrNull() ?: 0.0) > clock()
    private fun ctx(): Attention.Context = runCatching { context() }.getOrDefault(Attention.Context())

    fun focusActive(): Boolean = ownFocus() || ctx().focus
    fun focusSource(): String = if (ownFocus()) "you" else if (ctx().focus) "phone" else ""

    fun weight(category: String): Double {
        val learned = AttentionRules.weightFrom(store.weightCounts(category))
        val manual = settings().o("weights").d(category) ?: 1.0
        return maxOf(0.0, learned * manual)
    }

    fun pushesToday(): Int = store.countPushes(AttentionRules.dayStart(now()))

    fun interruptionCost(category: String): Pair<Double, List<String>> {
        val reasons = mutableListOf<String>()
        var cost = 0.0
        val c = ctx()
        if (c.inMeeting) { cost += AttentionRules.COST_MEETING; reasons += "you're in a meeting" }
        if (c.focus || ownFocus()) { cost += AttentionRules.COST_FOCUS; reasons += "focus / do not disturb is on" }
        if (c.driving) { cost += AttentionRules.COST_DRIVING; reasons += "you seem to be driving" }
        val recent = store.recentDismissals(category, clock() - 86400)
        if (recent > 0) {
            cost += minOf(AttentionRules.COST_DISMISSALS_MAX, AttentionRules.COST_PER_DISMISSAL * recent)
            reasons += "you dismissed $recent like this today"
        }
        return cost to reasons
    }

    fun decide(c: Candidate): Decision {
        val st = settings()
        if (c.explicit) return Decision("explicit", 1.0, 1.0, 0.0, 1.0, c.why.ifBlank { "You asked for this" } + " — always sent.")
        val f2 = AttentionRules::f2
        val weight = weight(c.category)
        val u = c.urgency.coerceIn(0.0, 1.0); val r = c.relevance.coerceIn(0.0, 1.0); val cf = c.confidence.coerceIn(0.0, 1.0)
        val base = u * r * cf * weight
        val (cost, reasons) = interruptionCost(c.category)
        val score = base - cost
        val nowThr = st.d("now_threshold") ?: 0.30
        val batchThr = st.d("batch_threshold") ?: 0.08
        val budget = st.i("daily_budget", 6)
        val used = pushesToday()
        val maths = "urgency ${f2(u)} × relevance ${f2(r)} × confidence ${f2(cf)} × weight ${f2(weight)} = ${f2(base)}" +
            if (reasons.isNotEmpty()) ", minus ${f2(cost)} because ${reasons.joinToString(", ")}" else ""
        val lead = if (c.why.isNotBlank()) c.why + ". " else ""
        val quiet = st.o("quiet_hours")
        val (decision, verdict) = when {
            c.dedupe.isNotEmpty() && store.seenDedupe(c.dedupe, clock() - 86400) -> "drop" to "already sent or held in the last day"
            !st.b("enabled", true) -> "now" to "proactivity budgeting is off, so it was sent"
            AttentionRules.inQuietHours(now().toLocalTime(), quiet) ->
                if (base >= batchThr) "batch" to "quiet hours (${quiet.s("start")}–${quiet.s("end")}): held for the next brief"
                else "drop" to "quiet hours and too low to keep"
            score >= nowThr && used < budget -> "now" to "sent now (${used + 1} of $budget today)"
            base >= batchThr -> "batch" to when {
                score >= nowThr -> "daily budget used ($used of $budget): held for the next brief"
                reasons.isNotEmpty() -> "held for the next brief because ${reasons.joinToString(", ")}"
                else -> "not urgent enough to interrupt (score ${f2(score)} < ${f2(nowThr)}): held for the next brief"
            }
            else -> "drop" to "score ${f2(base)} is below ${f2(batchThr)}: not worth your attention"
        }
        return Decision(decision, base, weight, cost, score, "$lead$maths → $verdict.")
    }

    /**
     * Decide, deliver when it's `now`/`explicit`, and log it. Returns {id, decision, why,
     * delivery, score}; a held nudge reports the `brief` channel as fine, so a run record
     * doesn't count it as a failed delivery.
     */
    fun submit(c: Candidate): JsonObject = synchronized(lock) {
        val d = decide(c)
        val id = UUID.randomUUID().toString().replace("-", "").take(16)
        val extra = jsonOf("nudge_id" to id, "why" to d.why, "decision" to d.decision, "score" to d.score)
        var status = when (d.decision) { "batch" -> "batched"; "drop" -> "dropped"; else -> "delivered" }
        var delivery: List<JsonObject> = emptyList()
        if (d.decision == "now" || d.decision == "explicit") {
            delivery = try { deliver(c, extra) } catch (e: Exception) {
                listOf(jsonOf("channel" to "attention", "ok" to false, "error" to (e.message ?: "failed").take(300)))
            }
            if (delivery.isNotEmpty() && delivery.none { it.b("ok") }) status = "failed"
        }
        store.addNudge(mapOf("id" to id, "created_at" to clock(), "source" to c.source, "category" to c.category,
            "title" to c.title.take(200), "body" to c.body.take(8000), "urgency" to c.urgency, "relevance" to c.relevance,
            "confidence" to c.confidence, "weight" to d.weight, "cost" to d.cost, "score" to d.score, "decision" to d.decision,
            "why" to d.why, "status" to status, "delivery" to delivery, "dedupe" to c.dedupe, "task_id" to c.taskId, "run_id" to c.runId))
        val reported = when (d.decision) {
            "batch" -> listOf(jsonOf("channel" to "brief", "ok" to true, "error" to "", "note" to "held for the next brief"))
            "drop" -> listOf(jsonOf("channel" to "attention", "ok" to true, "error" to "", "note" to "not sent: " + d.why.takeLast(160)))
            else -> delivery
        }
        jsonOf("id" to id, "decision" to d.decision, "why" to d.why, "delivery" to reported, "score" to d.score)
    }

    fun pendingBatch(): List<JsonObject> = store.nudges(limit = 200, status = "batched").reversed()

    /** Takes every held nudge for a brief: marks them `folded`. */
    fun foldBatch(): List<JsonObject> {
        val rows = pendingBatch()
        val at = clock()
        for (r in rows) store.updateNudge(r.s("id"), mapOf("status" to "folded", "folded_at" to at))
        return rows
    }

    fun feedback(nudgeId: String, outcome: String): JsonObject {
        val row = store.nudge(nudgeId) ?: throw NoSuchElementException("no nudge $nudgeId")
        if (row.s("feedback") == outcome) return jsonOf("nudge" to row, "weight" to weight(row.s("category")))
        store.bumpWeight(row.s("category"), outcome)
        store.updateNudge(nudgeId, mapOf("feedback" to outcome, "feedback_at" to clock()))
        return jsonOf("nudge" to store.nudge(nudgeId), "weight" to weight(row.s("category")))
    }

    fun weights(): List<JsonObject> {
        val manual = settings().o("weights")
        val cats = store.allWeightCounts().associateBy { it.s("category") }.toMutableMap()
        for (c in manual.keys) cats.putIfAbsent(c, jsonOf("category" to c))
        return cats.toSortedMap().map { (c, r) ->
            jsonOf("category" to c, "learned" to AttentionRules.weightFrom(r), "manual" to (manual.d(c) ?: 1.0), "weight" to weight(c),
                "acted" to (r.d("acted") ?: 0.0), "opened" to (r.d("opened") ?: 0.0), "dismissed" to (r.d("dismissed") ?: 0.0),
                "not_useful" to (r.d("not_useful") ?: 0.0))
        }
    }

    fun status(): JsonObject {
        val st = settings()
        return jsonOf("settings" to st, "pushes_today" to pushesToday(), "budget" to st.i("daily_budget", 6),
            "quiet_now" to AttentionRules.inQuietHours(now().toLocalTime(), st.o("quiet_hours")),
            "focus" to focusActive(), "focus_source" to focusSource(), "held" to pendingBatch().size, "weights" to weights())
    }

    companion object {
        const val K_SETTINGS = "proactivity"
        private const val K_FOCUS = "focus_until"
    }
}
