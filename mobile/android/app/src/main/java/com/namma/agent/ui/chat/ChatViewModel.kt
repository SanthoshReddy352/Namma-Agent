package com.namma.agent.ui.chat

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.namma.agent.data.AppState
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.LinkState
import com.namma.agent.data.SubRun
import com.namma.agent.data.parseRun
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.friendly
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import com.namma.agent.data.l
import com.namma.agent.data.o
import com.namma.agent.data.obj
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.ui.components.QuestionState
import com.namma.agent.ui.components.questionStates
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.util.UUID

data class Step(val id: String, val kind: String, val title: String, val detail: String = "", val ok: Boolean? = null, val running: Boolean = false,
                /** Phase 17.7: the action gate's "why" for a tool step, when it has one. */
                val why: com.namma.agent.data.Why? = null)

data class Msg(
    val id: String,
    val role: String,            // user | assistant | error | system
    val text: String,
    val steps: List<Step> = emptyList(),
    val streaming: Boolean = false,
    val tokens: Int = 0,
    /** Of [tokens], how many were re-read from the provider's prompt cache (not billed again). */
    val cached: Int = 0,
    val seconds: Double? = null,
    val failedPrompt: String? = null,
    /** The saved turn id (runs, plans and files group under the prompt with this id). */
    val dbId: String? = null,
    /** The plan (update_todos) this reply ended with, from its saved steps. */
    val plan: List<Todo> = emptyList(),
    /** Phase 15.4: the whole turn's cost in USD (null = unknown), in rupees when a rate is set. */
    val cost: Double? = null,
    val costInr: Double? = null,
    val costPartial: Boolean = false,
    /** Of [tokens], what the turn's sub-agents used. */
    val subTokens: Int = 0,
    /** The provider sent no usage; the counts are estimates. */
    val estimated: Boolean = false,
    /** Phase 15.5: time to first token measured on this phone, from tapping send. */
    val clientSeconds: Double? = null,
)

/** Time to first token as this phone measured it, less the time approval cards
 *  waited for the user (the server reports it on `first_token`; owner decision D-8). */
internal fun phoneTtft(elapsedNanos: Long, approvalSeconds: Double?): Double =
    maxOf(0.0, elapsedNanos / 1e9 - (approvalSeconds ?: 0.0))

/** The footer fields of a saved or live turn (agent.py turn_meta / turn_result). */
internal fun Msg.withTurnStats(o: JsonObject): Msg = copy(
    tokens = o.i("tokens"), seconds = o.d("ttft"), cached = o.i("cached"),
    cost = o.d("cost"), costInr = o.d("cost_inr"), costPartial = o.b("cost_partial"),
    subTokens = o.o("by_kind").o("delegate").i("tokens"), estimated = o.b("estimated"),
)

/** Phase 15.4: a call the reply caused after it was saved (memory writer, chat
 *  title, summary) changed its saved footer (`turn_usage`). Time to first token is
 *  not part of it, so it is kept. */
internal fun Msg.withLaterUsage(o: JsonObject): Msg = copy(
    tokens = o.i("tokens"), cached = o.i("cached"), cost = o.d("cost"),
    costInr = o.d("cost_inr"), costPartial = o.b("cost_partial"),
    subTokens = o.o("by_kind").o("delegate").i("tokens"), estimated = o.b("estimated"),
)

data class Approval(val id: String, val tool: String, val args: String,
                    /** Phase 17: why the gate asks; [warning] = a target came from outside content. */
                    val reason: String = "", val warning: Boolean = false,
                    /** Phase 23.1: (nonce, message) to sign with the fingerprint, for a risky step. */
                    val challenge: Pair<String, String>? = null,
                    /** The signed message doesn't name this exact action: never sign it. */
                    val mismatch: Boolean = false,
                    /** Asked by another chat on the linked agent (the computer): approve here. */
                    val remote: Boolean = false,
                    /** What will be paid or submitted (amount, site, card), from the server's dry run. */
                    val preview: String = "",
                    /** Phase 23.4 (Nod-style): a card checkout — this card takes the card's security code. */
                    val needsCvc: Boolean = false)
data class Todo(val text: String, val status: String)
data class ModuleDone(val topicId: String, val moduleTitle: String, val done: Int, val total: Int, val nextId: String?, val nextTitle: String?)

class ChatViewModel(private val app: AppState, initialSession: String?) : ViewModel() {
    val messages = mutableStateListOf<Msg>()
    val questions = mutableStateMapOf<String, QuestionState>()
    val approvals = mutableStateListOf<Approval>()
    val todos = mutableStateListOf<Todo>()
    /** The saved id of the prompt the live plan [todos] belongs to. */
    val todosFor = MutableStateFlow<String?>(null)
    /** Sub-agent runs started from this chat (delegate_task children, background tasks). */
    val runs = mutableStateListOf<SubRun>()

    private val _sessionId = MutableStateFlow(initialSession)
    val sessionId: StateFlow<String?> = _sessionId
    val title = MutableStateFlow("")
    val subtitle = MutableStateFlow("")
    val roomRole = MutableStateFlow("")      // Magister / Faber / … when a locked room owns the chat
    val isLearning = MutableStateFlow(false)
    val busy = MutableStateFlow(false)
    val queued = MutableStateFlow(false)
    val loading = MutableStateFlow(initialSession != null)
    val loadError = MutableStateFlow<String?>(null)
    val notice = MutableStateFlow<String?>(null)
    val password = MutableStateFlow<Pair<String, String>?>(null)
    val moduleDone = MutableStateFlow<ModuleDone?>(null)
    val modelId = MutableStateFlow("")
    /** Settings → Behavior "Turn token budget" (0 = off), shown next to each reply's tokens like the desktop. */
    val turnBudget = MutableStateFlow(0L)
    val mode = MutableStateFlow("agent")
    val uploading = MutableStateFlow(false)

    private var turnRef: String? = null
    private var sentAtNanos: Long = 0
    private var firstTokenSeconds: Double? = null
    private var clientRef: String? = null
    private var streamId: String? = null

    val linkState: StateFlow<LinkState>? get() = app.link.value?.socket?.state

    init {
        viewModelScope.launch {
            if (app.link.value?.isDevice != true) runCatching { app.link.value?.api?.get("/api/settings") }.getOrNull()?.let { r ->
                turnBudget.value = r.o("config").o("conversation").d("turn_token_budget")?.toLong() ?: 0L
            }
        }
        app.link.value?.socket?.start()
        viewModelScope.launch {
            app.link.value?.socket?.events?.collect { handle(it) }
        }
        initialSession?.let { load(it) }
    }

    fun load(sid: String = _sessionId.value ?: "") {
        if (sid.isBlank()) return
        val api = app.link.value?.api ?: return
        loading.value = true; loadError.value = null
        viewModelScope.launch {
            try {
                val r = api.get("/api/sessions/$sid")
                title.value = r.s("title")
                modelId.value = r.s("model")
                val room = r.o("room")
                roomRole.value = room.s("role")
                isLearning.value = room.s("room") == "learning"
                val topic = r.o("topic"); val project = r.o("project")
                subtitle.value = when {
                    topic.isNotEmpty() -> listOf(topic.s("title"), topic.s("module")).filter { it.isNotBlank() }.joinToString(" · ")
                    project.isNotEmpty() -> project.s("name")
                    else -> ""
                }
                val md = topic.o("module_done")
                moduleDone.value = if (md.isNotEmpty()) ModuleDone(md.s("topic_id"), md.s("module_title"), md.i("done"), md.i("total"),
                    md.o("next").s("id").ifBlank { null }, md.o("next").s("title").ifBlank { null }) else null
                questions.clear(); questions.putAll(questionStates(r.o("questions")))
                todos.clear(); todos.addAll(r.objs("todos").map { Todo(it.s("content").ifBlank { it.s("text") }, it.s("status")) })
                messages.clear()
                messages.addAll(r.objs("turns").mapNotNull { historyMsg(it) })
                restoreLive(r.o("live"))
                todosFor.value = if (todos.isNotEmpty()) messages.lastOrNull { it.role == "user" }?.dbId else null
                loadRuns(sid)
            } catch (e: Exception) {
                loadError.value = e.friendly()
            } finally {
                loading.value = false
            }
        }
    }

    /**
     * The turn still running in this chat (server/live_turns.py, or the on-device agent's
     * own tracker): its text so far, thinking, tool steps and pending approvals. Coming
     * back to a chat mid-turn used to show nothing until the reply finished (owner report).
     */
    private fun restoreLive(live: JsonObject) {
        if (!live.b("running")) return
        val id = "live-" + UUID.randomUUID().toString()
        streamId = id
        messages.add(Msg(id, "assistant", live.s("text"), steps = parseSteps(live["steps"]), streaming = true))
        live.s("turn_ref").takeIf { it.isNotBlank() }?.let { turnRef = it }
        busy.value = true
        approvals.clear()
        approvals.addAll(live.objs("approvals").map { Approval(it.s("id"), it.s("tool"), argsLine(it["args"], 400)) })
    }

    private fun loadRuns(sid: String) {
        val api = app.link.value?.api ?: return
        viewModelScope.launch {
            runCatching { api.get("/api/runs?session_id=$sid&limit=50") }.onSuccess { r ->
                val fresh = r.objs("runs").mapNotNull { parseRun(it) }
                // Keep anything a live event added meanwhile; the server copy wins for the rest.
                val live = runs.filter { lr -> fresh.none { it.id == lr.id } }
                runs.clear(); runs.addAll(fresh + live)
            }
        }
    }

    private fun upsertRun(run: SubRun) {
        val idx = runs.indexOfFirst { it.id == run.id }
        if (idx >= 0) runs[idx] = run else runs.add(0, run)
    }

    private val reportedRenders = HashSet<String>()

    /**
     * A diagram in a reply couldn't be drawn: tell the agent (desktop parity — Visuals.jsx
     * reportRenderError), so its next turn starts with "RENDER ERRORS in your previous reply…".
     */
    fun reportRenderError(kind: String, error: String, snippet: String) {
        val sid = _sessionId.value ?: return
        if (!reportedRenders.add("$kind|$snippet")) return
        val l = app.link.value ?: return
        if (l.isDevice) { app.device.noteRenderError(sid, kind, error); return }
        viewModelScope.launch {
            runCatching { l.api.post("/api/render_error", jsonOf("session_id" to sid, "kind" to kind, "error" to error.take(500), "snippet" to snippet)) }
        }
    }

    fun cancelRun(id: String) {
        val api = app.link.value?.api ?: return
        viewModelScope.launch {
            runCatching { api.post("/api/runs/$id/cancel") }.onFailure { notice.value = it.friendly() }
        }
    }

    private fun historyMsg(t: JsonObject): Msg? {
        val role = t.s("role")
        val dbId = t.s("id").ifBlank { null }
        val id = "h" + (dbId ?: UUID.randomUUID().toString())
        return when (role) {
            "user" -> Msg(id, "user", t.s("content"), dbId = dbId)
            "assistant" -> metaOf(t).let { meta ->
                // Each reply keeps its stats (agent.py turn_meta: ttft, tokens, cached), so they show after a reload too.
                val plan = (meta["steps"] as? kotlinx.serialization.json.JsonArray)?.mapNotNull { it as? JsonObject }
                    ?.lastOrNull { it.s("kind") == "plan" }?.objs("plan")?.map { Todo(it.s("content").ifBlank { it.s("text") }, it.s("status")) }.orEmpty()
                Msg(id, "assistant", t.s("content"), steps = parseSteps(meta["steps"]),
                    dbId = dbId, plan = plan).withTurnStats(meta)
            }
            "error" -> Msg(id, "error", t.s("content"))
            "quiz" -> {
                val q = t.o("quiz")
                val opts = q.a("options").mapIndexed { i, e -> "${"ABCDEFGH".getOrElse(i) { ' ' }}. ${(e as? JsonPrimitive)?.content ?: ""}" }
                Msg(id, "assistant", "**Quiz:** ${q.s("question")}\n\n" + opts.joinToString("\n\n"))
            }
            else -> null
        }
    }

    private fun metaOf(t: JsonObject): JsonObject {
        val m = t["meta"] ?: return JsonObject(emptyMap())
        return if (m is JsonPrimitive) runCatching { JsonCodec.parseToJsonElement(m.content).obj() }.getOrDefault(JsonObject(emptyMap())) else m.obj()
    }

    /** Saved or live steps (agent.py _record_step shape) → the chat's step list. Plan steps go to [Msg.plan]. */
    private fun parseSteps(el: JsonElement?): List<Step> = (el as? kotlinx.serialization.json.JsonArray)?.mapIndexedNotNull { idx, e ->
        val o = e as? JsonObject ?: return@mapIndexedNotNull null
        val kind = o.s("kind").ifBlank { o.s("type") }.ifBlank { if (o.s("tool").isNotBlank()) "tool" else "thinking" }
        if (kind == "plan" || kind == "approval") return@mapIndexedNotNull null
        val okEl = o["ok"] as? JsonPrimitive
        val state = o.s("state")
        when (kind) {
            "preamble" -> Step("s$idx", "thinking", "Update", o.s("text").take(600))
            "notice" -> Step("s$idx", "thinking", "Note", o.s("text").take(600))
            "tool" -> Step(
                id = o.s("call_id").ifBlank { "s$idx" }, kind = "tool",
                title = o.s("tool").ifBlank { o.s("name") }.ifBlank { "Tool" },
                detail = o.s("summary").ifBlank { o.s("output") }.ifBlank { argsLine(o["args"]) }.take(600),
                ok = when (state) { "ok" -> true; "fail" -> false; else -> okEl?.content?.toBooleanStrictOrNull() },
                running = state == "running",
                why = com.namma.agent.data.decisionWhy(o["decision"] as? JsonObject),
            )
            else -> Step("s$idx", "thinking", "Thinking", o.s("text").ifBlank { o.s("summary") }.take(4000))
        }
    } ?: emptyList()

    // ── live events ────────────────────────────────────────────────────────

    /** The phone re-derives the action hash itself and signs only if the message names this exact call. */
    private fun signsThisAction(ch: Pair<String, String>, tool: String, args: kotlinx.serialization.json.JsonElement?): Boolean =
        runCatching {
            val action = JsonObject(mapOf("tool" to kotlinx.serialization.json.JsonPrimitive(tool), "args" to (args ?: JsonObject(emptyMap()))))
            ch.second == com.namma.agent.device.ApprovalVerifier.message(ch.first, com.namma.agent.device.ApprovalVerifier.actionHash(action))
        }.getOrDefault(false)

    private fun mine(e: JsonObject): Boolean {
        val sid = e.s("session_id")
        val cur = _sessionId.value
        if (cur != null && sid == cur) return true
        val ref = e.s("client_ref")
        return ref.isNotBlank() && ref == clientRef
    }

    private fun stale(e: JsonObject): Boolean {
        val tr = e.s("turn_ref")
        return tr.isNotBlank() && turnRef != null && tr != turnRef
    }

    private fun updateStream(transform: (Msg) -> Msg) {
        val id = streamId ?: return
        val idx = messages.indexOfLast { it.id == id }
        if (idx >= 0) messages[idx] = transform(messages[idx])
    }

    private fun ensureStream() {
        if (streamId != null && messages.any { it.id == streamId }) return
        val id = "live-" + UUID.randomUUID().toString()
        streamId = id
        messages.add(Msg(id, "assistant", "", streaming = true))
    }

    private fun handle(e: JsonObject) {
        val type = e.s("type")
        when (type) {
            "session_started" -> if (mine(e) && !stale(e)) {
                if (_sessionId.value == null) _sessionId.value = e.s("session_id")
                busy.value = true; queued.value = false
                ensureStream()
            }
            "turn_queued" -> if (mine(e)) queued.value = true
            "prompt_saved" -> if (mine(e)) {
                // Remember the prompt's saved id: runs, plans and files group under it (side sheet).
                val idx = messages.indexOfLast { it.role == "user" }
                if (idx >= 0 && messages[idx].dbId == null) messages[idx] = messages[idx].copy(dbId = e.s("turn_id"))
            }
            // Phase 15.5: the agent's first answer token; measured from this phone's send.
            "first_token" -> if (mine(e) && !stale(e) && firstTokenSeconds == null && sentAtNanos > 0) {
                firstTokenSeconds = phoneTtft(System.nanoTime() - sentAtNanos, e.d("approval"))
            }
            "token" -> if (mine(e) && !stale(e)) {
                ensureStream(); busy.value = true
                val t = e.s("text")
                updateStream { it.copy(text = it.text + t) }
            }
            "preamble" -> if (mine(e) && !stale(e)) {
                val visible = e["visible"]
                if (visible is JsonPrimitive && visible.isString) updateStream { it.copy(text = visible.content) }
                val line = e.s("text").trim()
                if (line.isNotEmpty()) addStep(Step(UUID.randomUUID().toString(), "thinking", "Update", line))
            }
            "thinking" -> if (mine(e) && !stale(e)) {
                // Reasoning arrives in small pieces: fold consecutive ones into one Thinking entry.
                val t = e.s("text")
                if (t.isNotEmpty()) {
                    ensureStream()
                    updateStream { m ->
                        val last = m.steps.lastOrNull()
                        if (last != null && last.kind == "thinking" && last.title == "Thinking")
                            m.copy(steps = m.steps.dropLast(1) + last.copy(detail = (last.detail + t).takeLast(4000)))
                        else m.copy(steps = m.steps + Step(UUID.randomUUID().toString(), "thinking", "Thinking", t.trimStart()))
                    }
                }
            }
            "tool_started" -> if (mine(e) && !stale(e)) {
                addStep(Step(e.s("call_id").ifBlank { UUID.randomUUID().toString() }, "tool", e.s("tool"), argsLine(e["args"]), running = true))
            }
            "tool_finished" -> if (mine(e) && !stale(e)) {
                val cid = e.s("call_id")
                updateStream { m ->
                    val idx = m.steps.indexOfLast { (cid.isNotBlank() && it.id == cid) || (it.running && it.title == e.s("tool")) }
                    if (idx < 0) m else m.copy(steps = m.steps.toMutableList().also { it[idx] = it[idx].copy(running = false, ok = e.b("ok", true), detail = e.s("summary").ifBlank { it[idx].detail },
                        why = com.namma.agent.data.decisionWhy(e["decision"] as? JsonObject) ?: it[idx].why) })
                }
            }
            // A signed step asked anywhere on the linked agent (e.g. a payment started on
            // the computer) is approved here, on the phone, with the fingerprint.
            "approval_request" -> if ((mine(e) || e.o("challenge").s("nonce").isNotBlank()) && approvals.none { it.id == e.s("id") }) {
                val ch = e.o("challenge").takeIf { it.s("nonce").isNotBlank() }?.let { it.s("nonce") to it.s("message") }
                approvals.add(Approval(e.s("id"), e.s("tool"), argsLine(e["args"], 400),
                    reason = e.s("reason"), warning = e.b("warning"), challenge = ch,
                    mismatch = ch != null && !signsThisAction(ch, e.s("tool"), e["args"]),
                    remote = !mine(e), preview = previewLine(e["preview"] as? JsonObject), needsCvc = e.b("needs_cvc")))
            }
            "approval_resolved" -> approvals.removeAll { it.id == e.s("id") }
            "password_request" -> if (busy.value) password.value = e.s("id") to e.s("prompt")
            "todo_updated" -> if (mine(e)) {
                todos.clear(); todos.addAll(e.objs("todos").map { Todo(it.s("content").ifBlank { it.s("text") }, it.s("status")) })
                todosFor.value = messages.lastOrNull { it.role == "user" }?.let { it.dbId ?: it.id }
            }
            "question_graded" -> if (mine(e)) {
                val qid = e.s("question_id")
                if (qid.isNotBlank()) questions[qid] = (questions[qid] ?: QuestionState(true)).copy(
                    answered = true, correct = e["correct"]?.let { (it as? JsonPrimitive)?.content?.toBooleanStrictOrNull() },
                    feedback = e.s("feedback"))
            }
            "subagent" -> {
                // A sub-agent changed state (queued → running → finished). Its run carries the
                // parent chat's id; a finished background task also brings its report.
                val run = parseRun(e.o("run"))
                val sid = e.s("session_id").ifBlank { e.o("run").s("session_id") }
                if (run != null && (mine(e) || (sid.isNotBlank() && sid == _sessionId.value))) {
                    upsertRun(run)
                    e.s("report").takeIf { it.isNotBlank() }?.let { messages.add(Msg("r-" + run.id, "assistant", it)) }
                }
            }
            "session_titled" -> if (e.s("session_id") == _sessionId.value) title.value = e.s("title")
            "turn_usage" -> if (e.s("session_id") == _sessionId.value) {
                val id = e.s("assistant_turn_id")
                val idx = messages.indexOfFirst { it.role == "assistant" && it.dbId == id }
                if (idx >= 0) messages[idx] = messages[idx].withLaterUsage(e.o("stats"))
            }
            "turn_result" -> if (mine(e) && !stale(e)) {
                ensureStream()
                val steps = parseSteps(e["steps"])
                updateStream { m ->
                    m.copy(text = e.s("content").ifBlank { m.text }, streaming = false,
                        steps = if (steps.isNotEmpty()) steps else m.steps.map { it.copy(running = false) },
                    ).withTurnStats(e).copy(clientSeconds = firstTokenSeconds,
                        dbId = e.s("assistant_turn_id").ifBlank { null } ?: m.dbId)
                }
                if (_sessionId.value == null) _sessionId.value = e.s("session_id")
                finishTurn()
                // Lessons can complete a module or move the plan; refresh the header state.
                if (isLearning.value) load()
            }
            "error" -> if (mine(e) && !stale(e)) {
                val prompt = lastUserText
                updateStream { it.copy(streaming = false) }
                streamId?.let { id -> messages.removeAll { it.id == id && it.text.isBlank() } }
                messages.add(Msg(UUID.randomUUID().toString(), "error", e.s("message").ifBlank { "Something went wrong." }, failedPrompt = prompt))
                finishTurn()
            }
            // The desktop's turn notices: the turn budget ran out, the context was trimmed, tools were left out.
            "turn_budget_exceeded" -> if (mine(e) && !stale(e)) addStep(Step(UUID.randomUUID().toString(), "thinking", "Turn token budget",
                "Stopped at the turn token budget (%,d of %,d tokens).".format(e.l("tokens"), e.l("budget"))))
            "context_compacted" -> if (mine(e) && !stale(e)) addStep(Step(UUID.randomUUID().toString(), "thinking", "Context",
                if (e.i("phase") == 1) "Cleared old tool outputs to fit the context window" else "Summarized earlier messages to fit the context window"))
            "tools_trimmed" -> if (mine(e) && !stale(e)) addStep(Step(UUID.randomUUID().toString(), "thinking", "Tools",
                "${e.a("dropped").size} tools weren't sent this turn (the provider allows ${e.s("limit")})"))
            "stopped" -> if (e.s("session_id") == _sessionId.value && !e.b("running")) {
                // The reply ends where it was: no more "working" dots or spinning steps (seen live).
                updateStream { it.copy(streaming = false, steps = it.steps.map { s -> s.copy(running = false) }) }
                streamId?.let { id -> messages.removeAll { it.id == id && it.text.isBlank() && it.steps.isEmpty() } }
                finishTurn()
            }
            "resync_required" -> _sessionId.value?.let { if (!busy.value) load(it) }
        }
    }

    private fun finishTurn() {
        busy.value = false; queued.value = false; streamId = null
    }

    private fun addStep(step: Step) {
        ensureStream()
        updateStream { it.copy(steps = it.steps + step) }
    }

    /** One line of the server's dry run: "INR 499.00 at amazon.in · card ••4242 · ⚠ …" or a form's fields. */
    private fun previewLine(p: JsonObject?): String {
        p ?: return ""
        return when (p.s("kind")) {
            "checkout" -> listOf(
                "${p.s("page_currency").ifBlank { p.s("currency") }} ${"%.2f".format(p.d("page_amount")?.takeIf { it > 0 } ?: p.d("amount") ?: 0.0)} at ${p.s("page_site").ifBlank { p.s("merchant") }}",
                p.s("card_label"), if (p.b("recurring")) "recurring" else "", p.s("warning").let { if (it.isBlank()) "" else "⚠ $it" },
            ).filter { it.isNotBlank() }.joinToString(" · ")
            "form" -> "Submits: " + p.objs("fields").joinToString(", ") { "${it.s("label")}: ${it.s("value")}" }.take(300)
            else -> ""
        }
    }

    private fun argsLine(el: JsonElement?, max: Int = 140): String {
        val o = el as? JsonObject ?: return el?.toString()?.take(max) ?: ""
        val first = listOf("command", "query", "path", "url", "text", "name", "file", "topic").firstNotNullOfOrNull { k -> o.s(k).ifBlank { null } }
        return (first ?: o.entries.joinToString(", ") { (k, v) -> "$k: ${(v as? JsonPrimitive)?.content ?: v}" }).take(max)
    }

    // ── actions ────────────────────────────────────────────────────────────

    private var lastUserText: String = ""

    fun send(text: String): Boolean {
        val clean = text.trim()
        if (clean.isEmpty()) return false
        val socket = app.link.value?.socket ?: return false
        if (socket.state.value != LinkState.Online) {
            socket.nudge()
            notice.value = "Not connected yet — reconnecting to your agent."
            return false
        }
        val ref = UUID.randomUUID().toString()
        turnRef = ref
        if (_sessionId.value == null) clientRef = ref
        val msg = jsonOf(
            "type" to "user_input", "text" to clean, "session_id" to _sessionId.value,
            "mode" to mode.value, "client_ref" to ref, "turn_ref" to ref,
            "model" to modelId.value.ifBlank { null },
        )
        if (!socket.send(msg)) { notice.value = "Couldn't send — check your connection."; return false }
        lastUserText = clean
        sentAtNanos = System.nanoTime()
        firstTokenSeconds = null
        messages.add(Msg("u-$ref", "user", clean))
        streamId = null
        ensureStream()
        busy.value = true
        return true
    }

    fun retry(prompt: String) { send(prompt) }

    fun stop() {
        app.link.value?.socket?.send(jsonOf("type" to "stop", "session_id" to _sessionId.value))
    }

    fun answerApproval(a: Approval, approved: Boolean, forSession: Boolean = false, signature: String? = null, cvc: String? = null) {
        // The CVC goes with the signed yes only, to this agent only; it isn't kept here.
        app.link.value?.socket?.send(jsonOf("type" to "approval_response", "id" to a.id, "approved" to approved,
            "scope" to if (forSession) "session" else "once", "nonce" to a.challenge?.first, "signature" to signature,
            "cvc" to if (approved && signature != null) cvc else null))
        approvals.remove(a)
    }

    fun answerPassword(value: String?) {
        val p = password.value ?: return
        app.link.value?.socket?.send(jsonOf("type" to "password_response", "id" to p.first, "password" to (value ?: "")))
        password.value = null
    }

    fun setModel(id: String) { modelId.value = id }
    fun setMode(m: String) { mode.value = m }

    fun rename(newTitle: String) {
        val sid = _sessionId.value ?: return
        viewModelScope.launch {
            runCatching { app.link.value?.api?.patch("/api/sessions/$sid", jsonOf("title" to newTitle)) }
                .onSuccess { title.value = newTitle }
                .onFailure { notice.value = it.friendly() }
        }
    }

    fun delete(onDone: () -> Unit) {
        val sid = _sessionId.value ?: return onDone()
        viewModelScope.launch {
            runCatching { app.link.value?.api?.delete("/api/sessions/$sid") }
            onDone()
        }
    }

    /** Upload a picked file and send a turn that points the agent at it. */
    fun attach(context: Context, uri: Uri, note: String, onSent: () -> Unit) {
        val api = app.link.value?.api ?: return
        uploading.value = true
        viewModelScope.launch {
            try {
                val (name, mime, bytes) = withContext(Dispatchers.IO) {
                    val cr = context.contentResolver
                    var n = "attachment"
                    cr.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
                        if (c.moveToFirst()) n = c.getString(0) ?: n
                    }
                    Triple(n, cr.getType(uri) ?: "application/octet-stream",
                        cr.openInputStream(uri)?.use { it.readBytes() } ?: ByteArray(0))
                }
                if (bytes.isEmpty()) throw IllegalStateException("That file is empty.")
                val r = api.upload("/api/upload", name, mime, bytes)
                val path = r.s("path")
                val ask = note.ifBlank { "Read this and give me a short summary." }
                val isImage = mime.startsWith("image/")
                val onPhone = app.link.value?.isDevice == true
                val prompt = when {
                    onPhone && isImage -> "I attached an image saved in your workspace at $path ($name). $ask"
                    onPhone -> "I attached a file saved in your workspace at $path ($name). Use read_file on it, then: $ask"
                    isImage -> "I attached an image saved at $path ($name). Look at it, then: $ask"
                    else -> "I attached a file saved at $path ($name). Use read_document on it, then: $ask"
                }
                if (send(prompt)) onSent()
            } catch (e: Exception) {
                notice.value = e.friendly()
            } finally {
                uploading.value = false
            }
        }
    }

    /** Open (or create) the next module's lesson. Returns the new session id via [onOpen]. */
    fun continueToNext(onOpen: (String) -> Unit) {
        val md = moduleDone.value ?: return
        val next = md.nextId ?: return
        viewModelScope.launch {
            runCatching { app.link.value?.api?.post("/api/learning/${md.topicId}/module/$next/session") }
                .onSuccess { r -> r?.s("session_id")?.takeIf { it.isNotBlank() }?.let(onOpen) }
                .onFailure { notice.value = it.friendly() }
        }
    }
}
