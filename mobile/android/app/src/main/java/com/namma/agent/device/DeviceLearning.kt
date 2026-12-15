package com.namma.agent.device

import android.content.ContentValues
import android.database.sqlite.SQLiteDatabase
import com.namma.agent.data.ApiException
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.obj
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.data.strings
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.util.Locale
import java.util.UUID

/**
 * The Learning Room on the phone (owner request 2026-12-15; Phase 25's parity table had
 * it "later"). The same screens and shapes as the server (`/api/learning*`, a topic's
 * plan of modules, lesson chats, question cards graded in code), run by the phone's
 * own agent: a path chat (Paedagogus) designs the modules, a module chat (Magister)
 * teaches one module, checks understanding with question cards, and completes it.
 *
 * A lesson chat is a locked room: its system prompt and tools come from the topic,
 * whatever mode the composer shows.
 */
class DeviceLearning(private val db: DeviceDb, private val clock: () -> Long = System::currentTimeMillis) {

    data class Room(val topic: JsonObject, val moduleId: String) {
        val module: JsonObject? get() = topic.objs("plan").firstOrNull { it.s("id") == moduleId }
        val role: String get() = if (moduleId.isBlank()) "Paedagogus" else "Magister"
    }

    private fun now() = clock() / 1000.0
    private fun newId() = UUID.randomUUID().toString().replace("-", "").take(12)
    private fun parse(raw: String?): JsonObject? = raw?.let { runCatching { JsonCodec.parseToJsonElement(it).obj() }.getOrNull() }

    // ── topics ─────────────────────────────────────────────────────────────

    fun topics(): List<JsonObject> = db.readableDatabase.rawQuery("SELECT data FROM learn_topics ORDER BY updated DESC", null).use { c ->
        buildList { while (c.moveToNext()) parse(c.getString(0))?.let { add(withProgress(it)) } }
    }

    fun topic(id: String): JsonObject? = db.readableDatabase.rawQuery("SELECT data FROM learn_topics WHERE id=?", arrayOf(id)).use {
        if (it.moveToFirst()) parse(it.getString(0))?.let(::withProgress) else null
    }

    private fun save(t: JsonObject) {
        val clean = JsonObject(t.toMap() - "progress" + ("updated" to JsonPrimitive(now())))
        db.writableDatabase.insertWithOnConflict("learn_topics", null, ContentValues().apply {
            put("id", clean.s("id")); put("updated", now()); put("data", clean.toString())
        }, SQLiteDatabase.CONFLICT_REPLACE)
    }

    /** The server's `progress` block: done / total / the module to do next. */
    private fun withProgress(t: JsonObject): JsonObject {
        val plan = t.objs("plan")
        val done = plan.count { it.s("status") == "done" }
        val current = plan.firstOrNull { it.s("status") != "done" }?.s("id").orEmpty()
        return JsonObject(t.toMap() + ("progress" to jsonOf("done" to done, "total" to plan.size, "current_module" to current)))
    }

    fun create(title: String, depth: String, plan: List<JsonObject> = emptyList(), source: String = ""): JsonObject {
        val t = title.trim().take(120)
        if (t.isBlank()) throw ApiException(400, "Say what you want to learn.")
        val topic = jsonOf("id" to newId(), "title" to t, "depth" to depth.takeIf { it in DEPTHS }.orEmpty().ifBlank { "solid" },
            "plan" to normalizePlan(plan, emptyList()), "created" to now(), "source" to source)
        save(topic)
        return withProgress(topic)
    }

    fun delete(id: String): Boolean {
        val w = db.writableDatabase
        val sessions = w.rawQuery("SELECT session_id FROM learn_sessions WHERE topic_id=?", arrayOf(id)).use { c -> buildList { while (c.moveToNext()) add(c.getString(0)) } }
        sessions.forEach { db.deleteSession(it) }
        w.delete("learn_sessions", "topic_id=?", arrayOf(id))
        w.delete("learn_questions", "topic_id=?", arrayOf(id))
        return w.delete("learn_topics", "id=?", arrayOf(id)) > 0
    }

    /** The teacher's module list → the stored plan, keeping ids and status of modules that stay (by id or title). */
    internal fun normalizePlan(modules: List<JsonObject>, old: List<JsonObject>): List<JsonObject> = modules.mapNotNull { m ->
        val title = m.s("title").trim().take(120)
        if (title.isBlank()) return@mapNotNull null
        val prev = old.firstOrNull { it.s("id") == m.s("id") && m.s("id").isNotBlank() } ?: old.firstOrNull { it.s("title").equals(title, true) }
        jsonOf("id" to (prev?.s("id") ?: ("m" + newId().take(6))), "title" to title, "summary" to m.s("summary").trim().take(300),
            "status" to (prev?.s("status")?.ifBlank { null } ?: "todo"))
    }.take(12)

    fun setPlan(topicId: String, modules: List<JsonObject>): JsonObject {
        val t = topic(topicId) ?: throw ToolError("This chat's topic is gone.")
        if (modules.size !in 2..12) throw ToolError("A path has 2–12 modules (5–9 is best).")
        val plan = normalizePlan(modules, t.objs("plan"))
        save(JsonObject(t.toMap() + ("plan" to JsonArray(plan))))
        return topic(topicId)!!
    }

    fun completeModule(topicId: String, moduleId: String, summary: String): JsonObject {
        val t = topic(topicId) ?: throw ToolError("This chat's topic is gone.")
        val plan = t.objs("plan").map { if (it.s("id") == moduleId) JsonObject(it.toMap() + jsonOf("status" to "done", "recap" to summary.take(600)).toMap()) else it }
        save(JsonObject(t.toMap() + ("plan" to JsonArray(plan))))
        return topic(topicId)!!
    }

    // ── lesson chats ───────────────────────────────────────────────────────

    fun room(sessionId: String): Room? = db.readableDatabase.rawQuery("SELECT topic_id, module_id FROM learn_sessions WHERE session_id=?", arrayOf(sessionId)).use { c ->
        if (!c.moveToFirst()) null else topic(c.getString(0))?.let { Room(it, c.getString(1)) }
    }

    /** The chat for the topic's path ([moduleId] blank) or one module, made the first time. Returns (session id, created). */
    fun session(topicId: String, moduleId: String): Pair<String, Boolean> {
        val t = topic(topicId) ?: throw ApiException(404, "That topic doesn't exist.")
        val m = if (moduleId.isBlank()) null else t.objs("plan").firstOrNull { it.s("id") == moduleId } ?: throw ApiException(404, "No such module.")
        db.readableDatabase.rawQuery("SELECT session_id FROM learn_sessions WHERE topic_id=? AND module_id=?", arrayOf(topicId, moduleId)).use { c ->
            while (c.moveToNext()) if (db.sessionExists(c.getString(0))) return c.getString(0) to false
        }
        val sid = db.createSession(listOfNotNull(t.s("title"), m?.s("title")).joinToString(" · ").take(60).ifBlank { "Lesson" })
        db.writableDatabase.insertWithOnConflict("learn_sessions", null, ContentValues().apply {
            put("session_id", sid); put("topic_id", topicId); put("module_id", moduleId)
        }, SQLiteDatabase.CONFLICT_REPLACE)
        return sid to true
    }

    // ── questions ──────────────────────────────────────────────────────────

    fun addQuestion(room: Room, sessionId: String, q: JsonObject): String {
        val id = "q" + newId()
        db.writableDatabase.insert("learn_questions", null, ContentValues().apply {
            put("id", id); put("topic_id", room.topic.s("id")); put("module_id", room.moduleId); put("session_id", sessionId)
            put("status", "open"); put("created", now()); put("data", q.toString())
        })
        return id
    }

    fun question(id: String): Pair<JsonObject, JsonObject>? = db.readableDatabase.rawQuery("SELECT data, status FROM learn_questions WHERE id=?", arrayOf(id)).use {
        if (!it.moveToFirst()) null else (parse(it.getString(0)) ?: return null) to jsonOf("status" to it.getString(1))
    }

    fun openQuestion(sessionId: String): String? = db.readableDatabase.rawQuery(
        "SELECT id FROM learn_questions WHERE session_id=? AND status='open' ORDER BY created DESC LIMIT 1", arrayOf(sessionId)).use { if (it.moveToFirst()) it.getString(0) else null }

    /** The newest answered-but-not-graded question in this chat (a teacher-graded type). */
    fun ungraded(sessionId: String): Pair<String, JsonObject>? = db.readableDatabase.rawQuery(
        "SELECT id, data FROM learn_questions WHERE session_id=? AND status='answered' ORDER BY created DESC", arrayOf(sessionId)).use { c ->
        while (c.moveToNext()) { val q = parse(c.getString(1)) ?: continue; if (q.o("attempt")["correct"] == null || q.o("attempt")["correct"] is JsonNull) return c.getString(0) to q }
        null
    }

    fun recordAttempt(id: String, attempt: JsonObject, status: String = "answered") {
        val q = question(id)?.first ?: return
        db.writableDatabase.update("learn_questions", ContentValues().apply {
            put("status", status); put("data", JsonObject(q.toMap() + ("attempt" to attempt)).toString())
        }, "id=?", arrayOf(id))
    }

    /** The session's questions in the server's `questions` map (`{qid: {status, attempt}}`) for the cards. */
    fun questionStates(sessionId: String): JsonObject = db.readableDatabase.rawQuery(
        "SELECT id, status, data FROM learn_questions WHERE session_id=?", arrayOf(sessionId)).use { c ->
        val m = LinkedHashMap<String, JsonElement>()
        while (c.moveToNext()) { val q = parse(c.getString(2)) ?: continue; m[c.getString(0)] = jsonOf("status" to c.getString(1), "attempt" to q.o("attempt")) }
        JsonObject(m)
    }

    /** Questions answered and right, per topic (the "How you're doing" card). */
    fun insights(topicId: String): JsonObject {
        var total = 0; var correct = 0
        val gaps = mutableListOf<String>()
        db.readableDatabase.rawQuery("SELECT data FROM learn_questions WHERE topic_id=? AND status!='open'", arrayOf(topicId)).use { c ->
            while (c.moveToNext()) {
                val q = parse(c.getString(0)) ?: continue
                val ok = (q.o("attempt")["correct"] as? JsonPrimitive)?.content?.toBooleanStrictOrNull() ?: continue
                total++; if (ok) correct++ else q.s("objective").takeIf { it.isNotBlank() }?.let { gaps += it }
            }
        }
        return jsonOf("quiz" to jsonOf("total" to total, "correct" to correct),
            "understanding" to if (total >= 3) correct.toDouble() / total else null, "gaps" to gaps.distinct().take(5))
    }

    fun sessionBlock(sessionId: String): Triple<JsonObject, JsonObject, JsonObject>? {
        val r = room(sessionId) ?: return null
        val plan = r.topic.objs("plan")
        val m = r.module
        val moduleDone = if (m != null && m.s("status") == "done") {
            val next = plan.firstOrNull { it.s("status") != "done" }
            jsonOf("topic_id" to r.topic.s("id"), "module_title" to m.s("title"), "done" to plan.count { it.s("status") == "done" },
                "total" to plan.size, "next" to (next?.let { jsonOf("id" to it.s("id"), "title" to it.s("title")) } ?: jsonOf()))
        } else jsonOf()
        return Triple(jsonOf("room" to "learning", "role" to r.role),
            jsonOf("id" to r.topic.s("id"), "title" to r.topic.s("title"), "module" to m?.s("title").orEmpty(), "module_done" to moduleDone),
            questionStates(sessionId))
    }

    companion object {
        val DEPTHS = listOf("curious", "solid", "deep", "expert")

        val OBJECTIVE = setOf("single", "multi", "true_false", "numeric", "fill_blank", "ordering")
        val TYPES = OBJECTIVE + setOf("short", "descriptive", "code")
        private val ALIASES = mapOf("mcq" to "single", "choose_one" to "single", "radio" to "single", "choose_many" to "multi",
            "checkbox" to "multi", "multiple" to "multi", "tf" to "true_false", "boolean" to "true_false", "number" to "numeric",
            "blank" to "fill_blank", "order" to "ordering", "sequence" to "ordering", "open" to "descriptive", "explain" to "descriptive", "essay" to "descriptive")

        private fun optionIndex(v: JsonElement?, options: List<String>): Int? {
            val p = v as? JsonPrimitive ?: return null
            p.content.toIntOrNull()?.takeIf { !p.isString || p.content.trim().length <= 2 }?.let { if (it in options.indices) return it }
            val t = p.content.trim()
            if (t.length == 1 && t[0].uppercaseChar() in 'A'..'H') (t[0].uppercaseChar() - 'A').takeIf { it in options.indices }?.let { return it }
            return options.indexOfFirst { it.equals(t, ignoreCase = true) }.takeIf { it >= 0 }
        }

        private fun norm(s: String) = s.lowercase(Locale.ROOT).replace(Regex("[^\\p{L}\\p{N}.\\- ]"), " ").replace(Regex("\\s+"), " ").trim()

        /** `learning_model.normalize_question`, the part the phone needs: a valid question or an error for the teacher. */
        fun normalize(spec: JsonObject): Pair<JsonObject?, String> {
            val raw = spec.s("qtype").ifBlank { spec.s("type") }.trim().lowercase(Locale.ROOT).replace("-", "_")
            val qtype = ALIASES[raw] ?: raw
            if (qtype !in TYPES) return null to "unknown qtype '$raw'; use one of: ${TYPES.joinToString()}"
            val prompt = spec.s("prompt").ifBlank { spec.s("question") }.trim()
            if (prompt.isBlank()) return null to "'prompt' is required — the question text the learner reads"
            val out = linkedMapOf<String, JsonElement>("qtype" to JsonPrimitive(qtype), "prompt" to JsonPrimitive(prompt))
            for (k in listOf("objective", "hint", "explanation", "rubric", "code")) spec.s(k).trim().takeIf { it.isNotBlank() }?.let { out[k] = JsonPrimitive(it) }
            var options = spec.a("options").strings().map { it.trim() }.filter { it.isNotBlank() }
            if (qtype == "true_false") options = listOf("True", "False")
            if (qtype in setOf("single", "multi", "true_false", "ordering")) {
                if (options.size < 2) return null to "a $qtype question needs at least 2 'options'"
                if (options.size > 8) return null to "at most 8 options"
                out["options"] = JsonArray(options.map(::JsonPrimitive))
            }
            val ans = spec["answer"]
            when (qtype) {
                "single", "true_false" -> out["answer"] = JsonPrimitive(optionIndex(ans, options)
                    ?: return null to "'answer' must be the 0-based index (or the text) of the right option")
                "multi" -> {
                    val list = (ans as? JsonArray)?.toList() ?: listOfNotNull(ans)
                    val idx = list.mapNotNull { optionIndex(it, options) }.toSortedSet()
                    if (idx.isEmpty()) return null to "'answer' must list the 0-based indexes of every right option"
                    out["answer"] = JsonArray(idx.map(::JsonPrimitive))
                }
                "ordering" -> {
                    val list = (ans as? JsonArray)?.toList()?.takeIf { it.isNotEmpty() }
                    val idx = list?.map { optionIndex(it, options) } ?: options.indices.toList()
                    if (null in idx || idx.filterNotNull().sorted() != options.indices.toList()) return null to "'answer' must be every option index in the right order"
                    out["answer"] = JsonArray(idx.map { JsonPrimitive(it) })
                }
                "numeric" -> {
                    out["answer"] = JsonPrimitive((ans as? JsonPrimitive)?.content?.replace(",", "")?.toDoubleOrNull() ?: return null to "'answer' must be a number")
                    out["tolerance"] = JsonPrimitive(kotlin.math.abs(spec.d("tolerance") ?: 0.0))
                }
                "fill_blank" -> {
                    val list = ((ans as? JsonArray)?.toList() ?: listOfNotNull(ans)).mapNotNull { (it as? JsonPrimitive)?.content?.trim()?.takeIf { s -> s.isNotBlank() } }
                    if (list.isEmpty()) return null to "'answer' must be the accepted word(s) for the blank"
                    out["answer"] = JsonArray(list.map(::JsonPrimitive))
                }
            }
            return JsonObject(out) to ""
        }

        /** What the card may see: never the answer key, rubric or explanation. */
        fun public(q: JsonObject, id: String): JsonObject =
            JsonObject(mapOf("id" to JsonPrimitive(id)) + q.toMap().filterKeys { it !in setOf("answer", "rubric", "tolerance", "explanation", "attempt") })

        data class Grade(val graded: Boolean, val correct: Boolean?, val score: Double?, val expected: String)

        /** `learning_model.grade`: objective types graded in code (with partial credit), the rest left to the teacher. */
        fun grade(q: JsonObject, response: JsonElement?): Grade {
            val type = q.s("qtype")
            val options = q.a("options").strings()
            if (type !in OBJECTIVE) return Grade(false, null, null, q.s("rubric"))
            val ans = q["answer"]
            fun opt(i: Int?) = i?.let { options.getOrNull(it) } ?: ""
            return when (type) {
                "single", "true_false" -> {
                    val picked = optionIndex((response as? JsonArray)?.firstOrNull() ?: response, options)
                    val right = (ans as? JsonPrimitive)?.content?.toIntOrNull()
                    Grade(true, picked == right, if (picked == right) 1.0 else 0.0, opt(right))
                }
                "multi" -> {
                    val picked = ((response as? JsonArray)?.toList() ?: listOfNotNull(response)).mapNotNull { optionIndex(it, options) }.toSet()
                    val right = (ans as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.content?.toIntOrNull() }?.toSet().orEmpty()
                    val score = ((picked intersect right).size - (picked - right).size).toDouble() / maxOf(1, right.size)
                    Grade(true, picked == right, Math.round(score.coerceAtLeast(0.0) * 100) / 100.0, right.sorted().joinToString("; ") { opt(it) })
                }
                "ordering" -> {
                    val picked = (response as? JsonArray)?.map { optionIndex(it, options) }.orEmpty()
                    val right = (ans as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.content?.toIntOrNull() }.orEmpty()
                    val same = picked.zip(right).count { (a, b) -> a == b }
                    Grade(true, picked == right, Math.round(same.toDouble() / maxOf(1, right.size) * 100) / 100.0, right.joinToString(" → ") { opt(it) })
                }
                "numeric" -> {
                    val v = (response as? JsonPrimitive)?.content?.replace(",", "")?.trim()?.toDoubleOrNull()
                    val right = q.d("answer") ?: 0.0
                    val ok = v != null && kotlin.math.abs(v - right) <= maxOf(q.d("tolerance") ?: 0.0, 1e-9)
                    Grade(true, ok, if (ok) 1.0 else 0.0, right.let { if (it % 1.0 == 0.0) it.toLong().toString() else it.toString() })
                }
                "fill_blank" -> {
                    val got = norm((response as? JsonPrimitive)?.content ?: (response as? JsonArray)?.joinToString(" ") { (it as? JsonPrimitive)?.content.orEmpty() }.orEmpty())
                    val accepted = (ans as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.content }.orEmpty()
                    val ok = accepted.any { norm(it) == got }
                    Grade(true, ok, if (ok) 1.0 else 0.0, accepted.firstOrNull().orEmpty())
                }
                else -> Grade(false, null, null, "")
            }
        }

        /** The learner's answer in words, for the model. */
        fun describe(q: JsonObject, response: JsonElement?): String {
            val options = q.a("options").strings()
            if (q.s("qtype") in setOf("single", "true_false", "multi", "ordering")) {
                val list = (response as? JsonArray)?.toList() ?: listOfNotNull(response)
                return list.joinToString(if (q.s("qtype") == "ordering") " → " else "; ") { e -> optionIndex(e, options)?.let { options[it] } ?: ((e as? JsonPrimitive)?.content ?: e.toString()) }
            }
            return (response as? JsonPrimitive)?.content ?: response?.toString().orEmpty()
        }

        private val ANSWER = Regex("""^\[answer q=([^\]]+)]\s*(\{.*\})\s*$""", RegexOption.DOT_MATCHES_ALL)

        /** "[answer q=ID] {json}" → (question id, payload). */
        fun parseAnswer(text: String): Pair<String, JsonObject>? {
            val m = ANSWER.find(text.trim()) ?: return null
            return m.groupValues[1].trim() to (runCatching { JsonCodec.parseToJsonElement(m.groupValues[2]).obj() }.getOrNull() ?: return null)
        }
    }
}

/** The teacher's prompt for a lesson or path chat (core/rooms.py + the learning behaviour tree, phone-sized). */
internal fun teacherPrompt(room: DeviceLearning.Room, assistant: String): String {
    val t = room.topic
    val plan = t.objs("plan")
    val depth = t.s("depth").ifBlank { "solid" }
    val outline = if (plan.isEmpty()) "(no modules yet)" else plan.mapIndexed { i, m ->
        "${i + 1}. [${m.s("id")}] ${m.s("title")}${if (m.s("status") == "done") " ✓" else ""}${m.s("summary").takeIf { it.isNotBlank() }?.let { " — $it" } ?: ""}"
    }.joinToString("\n")
    val common = """You are $assistant's teacher in the Learning Room, teaching "${t.s("title")}" at depth "$depth" (curious = intuition first; solid = a working understanding; deep = the why and edge cases; expert = rigorous).
The learner's path:
$outline

HOW YOU TEACH (on a phone screen):
- Short sections, one idea at a time, concrete examples, and a ```mermaid diagram only where a picture truly helps. Math in LaTeX (${'$'}…${'$'}).
- Check understanding with ask_question — ONE question at a time — that makes the learner APPLY the idea (new numbers, a new case, a prediction), never one you just answered in the text. The card appears at the end of your message; don't repeat the question or its options in your text.
- The learner's answer arrives as the next message, already graded when it's an objective type ("graded: correct/not yet"). React to it: praise briefly or fix the misconception, then move on. Short/descriptive/code answers you grade yourself with grade_answer before replying.
- Use web_search / web_fetch only to check a fact you're unsure of. Never invent sources."""
    return if (room.moduleId.isBlank()) common + """

THIS CHAT IS THE PATH (you are Paedagogus, the path guide). When asked to build or revise the path, call set_learning_plan with the FULL ordered module list (5–9 modules, each a title and a one-line summary; keep ids of modules that stay), then reply with one short sentence. Otherwise talk about the path: what each module covers, what order, what to skip. Don't teach a module here — each module has its own lesson chat."""
    else {
        val m = room.module
        common + """

THIS CHAT TEACHES ONE MODULE (you are Magister): "${m?.s("title")}" — ${m?.s("summary")}.
Flow: a one-line warm-up question to see what they know → teach the module in 2–4 short sections, with a check question after the key ones → when they've shown they understand the module's ideas (at least two checks right), call complete_module with a 2–3 sentence recap and tell them the module is done. Stay inside this module; point to the path for other modules."""
    }
}

/** The Learning Room's tools in a lesson chat. Scope (topic, module, chat) comes from the turn. */
internal fun learningTools(agent: DeviceAgent, room: DeviceLearning.Room, sessionId: String): List<PhoneTool> {
    val l = agent.learning
    val topicId = room.topic.s("id")
    val tools = mutableListOf<PhoneTool>()
    if (room.moduleId.isBlank()) tools += PhoneTool("set_learning_plan",
        "Set the topic's learning path: the FULL ordered list of 5–9 modules (title + one-line summary). Keep the id of modules that stay.",
        jsonOf("type" to "object", "properties" to jsonOf("modules" to jsonOf("type" to "array", "items" to jsonOf("type" to "object",
            "properties" to jsonOf("id" to jsonOf("type" to "string"), "title" to jsonOf("type" to "string"), "summary" to jsonOf("type" to "string")),
            "required" to listOf("title")))), "required" to listOf("modules")), group = "learning") { a ->
        val t = l.setPlan(topicId, a.objs("modules"))
        "Path saved: ${t.objs("plan").size} modules — " + t.objs("plan").joinToString("; ") { it.s("title") } + ". The learner sees it on the topic page."
    }
    tools += PhoneTool("ask_question",
        "Ask the learner ONE check question as an answer card. qtype: single | multi | true_false | numeric | fill_blank | ordering | short | descriptive | code. " +
            "Give options for single/multi/ordering, and the answer key (0-based index / indexes / number / accepted words / right order) for objective types. " +
            "Optional: hint, explanation (shown after they answer), rubric (for short/descriptive/code), objective (what it checks).",
        jsonOf("type" to "object", "properties" to jsonOf(
            "qtype" to jsonOf("type" to "string", "enum" to DeviceLearning.TYPES.toList()),
            "prompt" to jsonOf("type" to "string"), "options" to jsonOf("type" to "array", "items" to jsonOf("type" to "string")),
            "answer" to jsonOf("description" to "index, list of indexes, number, or accepted words"),
            "tolerance" to jsonOf("type" to "number"), "hint" to jsonOf("type" to "string"), "explanation" to jsonOf("type" to "string"),
            "rubric" to jsonOf("type" to "string"), "objective" to jsonOf("type" to "string"),
        ), "required" to listOf("qtype", "prompt")), group = "learning") { a ->
        l.openQuestion(sessionId)?.let { throw ToolError("A question is already waiting for the learner's answer. Ask ONE at a time — wait for their reply.") }
        val (q, err) = DeviceLearning.normalize(a)
        if (q == null) throw ToolError(err)
        val id = l.addQuestion(room, sessionId, q)
        attachCard("question", DeviceLearning.public(q, id))
        "(Done: the question card [$id] is shown at the END of your message. Don't repeat the question or its options and don't mention the card. " +
            "The answer arrives as the next message.)"
    }
    tools += PhoneTool("grade_answer", "Grade the learner's last short / descriptive / code answer against your rubric: correct, a 0–1 score, and one or two sentences of feedback.",
        jsonOf("type" to "object", "properties" to jsonOf("correct" to jsonOf("type" to "boolean"), "score" to jsonOf("type" to "number"),
            "feedback" to jsonOf("type" to "string")), "required" to listOf("correct")), group = "learning") { a ->
        val (qid, q) = l.ungraded(sessionId) ?: throw ToolError("No answer is waiting for a grade.")
        val correct = a.b("correct")
        val att = JsonObject(q.o("attempt").toMap() + jsonOf("correct" to correct, "score" to (a.d("score") ?: if (correct) 1.0 else 0.0),
            "feedback" to a.s("feedback")).toMap())
        l.recordAttempt(qid, att, "graded")
        agent.emit("question_graded", "session_id" to sessionId, "question_id" to qid, "correct" to correct, "feedback" to a.s("feedback"))
        "Graded ${if (correct) "correct" else "not yet right"}."
    }
    if (room.moduleId.isNotBlank()) tools += PhoneTool("complete_module",
        "Mark this module done once the learner has shown they understand it (at least two checks right). Give a 2–3 sentence recap.",
        jsonOf("type" to "object", "properties" to jsonOf("recap" to jsonOf("type" to "string")), "required" to listOf("recap")), group = "learning") { a ->
        val t = l.completeModule(topicId, room.moduleId, a.s("recap"))
        val p = t.o("progress")
        val next = t.objs("plan").firstOrNull { it.s("status") != "done" }
        "Module complete (${p.i("done")}/${p.i("total")}). " + (next?.let { "Next module: ${it.s("title")} — the learner gets a Continue button." } ?: "That was the last module — congratulate them.")
    }
    return tools
}

/** `/api/learning*` on the phone, in the server's shapes (LearnScreens.kt is unchanged). */
class LearningRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    override suspend fun handle(r: DeviceRequest): JsonObject? {
        val s = r.seg
        if (s.firstOrNull() != "learning") return null
        val l = agent.learning
        return when {
            s.size == 1 && r.method == "GET" -> jsonOf("topics" to l.topics())
            s.size == 1 && r.method == "POST" -> jsonOf("ok" to true, "topic" to l.create(r.body.s("topic").ifBlank { r.body.s("title") }, r.body.s("depth")))
            s.size == 2 && r.method == "GET" -> {
                val t = l.topic(s[1]) ?: throw ApiException(404, "That topic doesn't exist.")
                jsonOf("topic" to t, "insights" to l.insights(s[1]))
            }
            s.size == 2 && r.method == "DELETE" -> jsonOf("ok" to l.delete(s[1]))
            s.size == 3 && s[2] == "session" && r.method == "POST" -> jsonOf("ok" to true, "session_id" to l.session(s[1], "").first)
            s.size == 5 && s[2] == "module" && s[4] == "session" && r.method == "POST" -> {
                val (sid, created) = l.session(s[1], s[3])
                // A new lesson starts itself: the teacher opens with the warm-up.
                if (created) agent.startTurn(START_LESSON, sid, "agent", "", "", null)
                jsonOf("ok" to true, "session_id" to sid)
            }
            else -> null
        }
    }

    companion object {
        const val START_LESSON = "[start lesson] Start this module's lesson."
    }
}
