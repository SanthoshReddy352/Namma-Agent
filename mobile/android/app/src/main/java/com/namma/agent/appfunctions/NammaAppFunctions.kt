package com.namma.agent.appfunctions

import androidx.annotation.RequiresApi
import androidx.appfunctions.AppFunctionAppUnknownException
import androidx.appfunctions.AppFunctionDeclaration
import androidx.appfunctions.AppFunctionElementNotFoundException
import androidx.appfunctions.AppFunctionInvalidArgumentException
import androidx.appfunctions.AppFunctionSerializable
import androidx.appfunctions.AppFunctionService
import androidx.appfunctions.AppFunctionServiceEntryPoint
import com.namma.agent.NammaApplication
import com.namma.agent.assist.AskController
import com.namma.agent.assist.AskState
import com.namma.agent.data.Api
import com.namma.agent.data.AppState
import com.namma.agent.data.Link
import com.namma.agent.data.ServerProfile
import com.namma.agent.data.friendly
import com.namma.agent.data.jsonOf
import com.namma.agent.data.s
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.longOrNull

/**
 * Phase 21.3: Namma's own functions, offered through AppFunctions (Android 16+) so
 * Gemini and other assistants on the phone can call them. Each one goes through the
 * same API the app uses, so it works with the linked agent or the phone's own one.
 * Nothing here skips Namma's approvals: a step that needs the owner's OK waits in
 * the app, and the answer says so. Only system-trusted callers (holders of
 * EXECUTE_APP_FUNCTIONS) can bind to this service.
 */
@RequiresApi(36)
@AppFunctionServiceEntryPoint(
    serviceName = "NammaAppFunctionService",
    appFunctionXmlFileName = "namma_app_functions",
)
abstract class NammaAppFunctions : AppFunctionService() {

    private val app: AppState get() = (application as NammaApplication).state

    /**
     * Asks Namma, the user's personal assistant, a question or gives it a task, and
     * returns its answer. Namma can use the user's memory, notes, connected accounts
     * and tools. Steps that need the user's approval wait in the Namma app.
     *
     * @param question What to ask or ask Namma to do, in plain words.
     * @return Namma's answer.
     */
    @AppFunctionDeclaration(isDescribedByKDoc = true)
    suspend fun askNamma(question: String): String {
        val q = question.trim()
        if (q.isEmpty()) throw AppFunctionInvalidArgumentException("The question is empty.")
        val ask = AskController(app)
        try {
            ask.open()
            ask.ask(AppFunctionsText.fromAssistant(q), null)
            val end = withTimeoutOrNull(ASK_TIMEOUT_MS) {
                ask.state.first { !it.busy && it.status != AskState.Status.Idle || it.approval }
            }
            return AppFunctionsText.answer(end)
        } finally {
            ask.close()
        }
    }

    /**
     * Adds a task to the user's Namma task list.
     *
     * @param title The task, in a few words.
     * @param details More about the task, or empty.
     * @param due When it's due as an ISO date or date-time (for example 2026-12-20 or
     *   2026-12-20T18:00), or empty for no due date.
     * @return The task that was added.
     */
    @AppFunctionDeclaration(isDescribedByKDoc = true)
    suspend fun addTask(title: String, details: String?, due: String?): NammaTask {
        if (title.isBlank()) throw AppFunctionInvalidArgumentException("A task needs a title.")
        val r = call { it.post("/api/tasks", jsonOf("title" to title.trim(), "detail" to details.orEmpty(), "due" to due.orEmpty())) }
        if (r["ok"]?.let { (it as? JsonPrimitive)?.booleanOrNull } == false)
            throw AppFunctionInvalidArgumentException(r.s("error").ifBlank { "Namma couldn't add that task." })
        val t = r["task"] as? JsonObject ?: throw AppFunctionAppUnknownException("Namma didn't return the task.")
        return NammaTask(id = (t["id"] as? JsonPrimitive)?.longOrNull ?: 0, title = t.s("title"), status = t.s("status"))
    }

    /**
     * Lists the user's Namma routines (scheduled jobs such as a morning summary).
     *
     * @return Each routine with its name and whether it is switched on.
     */
    @AppFunctionDeclaration(isDescribedByKDoc = true)
    suspend fun listRoutines(): List<NammaRoutine> = routines()

    /**
     * Runs one of the user's Namma routines now, chosen by name.
     *
     * @param name The routine's name, or part of it.
     * @return What happened: the routine's reply, or that it started and its result
     *   will arrive as a Namma notification.
     */
    @AppFunctionDeclaration(isDescribedByKDoc = true)
    suspend fun runRoutine(name: String): String {
        val all = routines()
        val pick = AppFunctionsText.pickRoutine(all, name)
            ?: throw AppFunctionElementNotFoundException(AppFunctionsText.noRoutine(all, name))
        val r = call { it.post("/api/routines/${pick.id}/run") }
        return AppFunctionsText.ranRoutine(pick.name, r["ok"]?.let { (it as? JsonPrimitive)?.booleanOrNull } ?: false, r.s("content"))
    }

    private suspend fun routines(): List<NammaRoutine> =
        (call { it.get("/api/routines") }["routines"]?.jsonArray ?: emptyList()).map { e ->
            val o = e.jsonObject
            NammaRoutine(id = (o["id"] as? JsonPrimitive)?.longOrNull ?: 0, name = o.s("name"),
                enabled = (o["enabled"] as? JsonPrimitive)?.booleanOrNull ?: true)
        }

    /** The agent the app is using, or the phone's own one; a clear error when none is set up. */
    private suspend fun <T> call(block: suspend (Api) -> T): T {
        app.ready.first { it }
        val link: Link = withTimeoutOrNull(LINK_WAIT_MS) { app.link.first { it != null } }
            ?: app.store.snapshot().first.firstOrNull { it.isDevice }?.let { Link(it, "", ServerProfile.DEVICE_URL, app.device) }
            ?: throw AppFunctionAppUnknownException("Namma isn't set up yet: open the Namma app and link an agent first.")
        return try { block(link.api) } catch (e: Exception) { throw AppFunctionAppUnknownException(e.friendly()) }
    }

    companion object {
        const val ASK_TIMEOUT_MS = 120_000L
        const val LINK_WAIT_MS = 8_000L
    }
}

/** A task in Namma's task list. */
@AppFunctionSerializable(isDescribedByKDoc = true)
data class NammaTask(
    /** The task's id in Namma. */
    val id: Long,
    /** The task. */
    val title: String,
    /** Its status, such as in_progress or done. */
    val status: String,
)

/** One of the user's Namma routines. */
@AppFunctionSerializable(isDescribedByKDoc = true)
data class NammaRoutine(
    /** The routine's id in Namma. */
    val id: Long,
    /** The routine's name. */
    val name: String,
    /** Whether it runs on its schedule. */
    val enabled: Boolean,
)

/** The wording and choices behind the functions: pure, so it is unit tested. */
object AppFunctionsText {
    fun fromAssistant(q: String): String =
        "$q\n\n(Asked through another assistant on this phone, for the owner. Answer in plain text.)"

    fun answer(end: AskState?): String = when {
        end == null -> "Namma is still working on it. The full answer will be in the Namma app."
        end.approval -> (end.text.trim().takeIf { it.isNotEmpty() }?.let { "$it\n\n" } ?: "") +
            "Namma needs the owner's OK for a step: open the Namma app to allow or deny it."
        end.status == AskState.Status.Error -> throw AppFunctionAppUnknownException(end.error ?: "Namma couldn't answer.")
        else -> end.text.trim().ifEmpty { "Done." }
    }

    /** Exact name first, then a name that starts with it, then one that contains it (case ignored). */
    fun pickRoutine(all: List<NammaRoutine>, name: String): NammaRoutine? {
        val n = name.trim().lowercase()
        if (n.isEmpty()) return null
        return all.firstOrNull { it.name.lowercase() == n }
            ?: all.firstOrNull { it.name.lowercase().startsWith(n) }
            ?: all.firstOrNull { n in it.name.lowercase() }
    }

    fun noRoutine(all: List<NammaRoutine>, name: String): String =
        if (all.isEmpty()) "Namma has no routines yet."
        else "No routine matches \"${name.trim()}\". Routines: ${all.joinToString(", ") { it.name }}."

    fun ranRoutine(name: String, ok: Boolean, content: String): String = when {
        !ok -> "Routine \"$name\" didn't start: it may be running already."
        content.isNotBlank() -> content.trim()
        else -> "Started routine \"$name\". Its result will arrive as a Namma notification."
    }
}
