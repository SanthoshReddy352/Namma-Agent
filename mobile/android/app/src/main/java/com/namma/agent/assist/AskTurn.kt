package com.namma.agent.assist

import com.namma.agent.data.LinkState
import com.namma.agent.data.s
import kotlinx.serialization.json.JsonObject

/**
 * Phase 19.4: one question asked from the assistant sheet (the long-press-home
 * assistant, the Quick Settings tile, the widget, a bubble or a share). The turn's
 * state, folded from the same socket events the chat uses. Pure, so it is unit tested.
 */
data class AskState(
    val status: Status = Status.Idle,
    val ref: String? = null,
    val sessionId: String? = null,
    val text: String = "",
    val tool: String? = null,
    val error: String? = null,
    val approval: Boolean = false,
) {
    enum class Status { Idle, Thinking, Streaming, Done, Error }
    val busy: Boolean get() = status == Status.Thinking || status == Status.Streaming
}

fun reduceAsk(state: AskState, msg: JsonObject): AskState {
    val type = msg.s("type")
    if (type == "session_started" && state.ref != null && msg.s("client_ref") == state.ref) {
        return state.copy(sessionId = msg.s("session_id").ifBlank { state.sessionId })
    }
    val mine = state.sessionId?.let { msg.s("session_id") == it }
        ?: (state.ref != null && msg.s("client_ref") == state.ref)
    if (!mine) return state
    return when (type) {
        "token" -> state.copy(status = AskState.Status.Streaming, text = state.text + msg.s("text"))
        "tool_started" -> state.copy(tool = msg.s("name").ifBlank { "a tool" })
        "approval_request" -> state.copy(approval = true)
        "approval_resolved" -> state.copy(approval = false)
        "turn_result" -> state.copy(status = AskState.Status.Done, text = msg.s("content").ifBlank { state.text }, approval = false, tool = null)
        "error" -> state.copy(status = AskState.Status.Error, error = msg.s("message").ifBlank { "Something went wrong." })
        "stopped" -> state.copy(status = AskState.Status.Done, tool = null)
        else -> state
    }
}

/** Which agent answers: the paired one when it's reachable, else the phone's own. */
enum class AskRoute { Active, DeviceFallback }

fun chooseRoute(activeIsDevice: Boolean, activeState: LinkState?, hasDeviceAgent: Boolean): AskRoute = when {
    activeIsDevice -> AskRoute.Active
    activeState == LinkState.Online -> AskRoute.Active
    hasDeviceAgent -> AskRoute.DeviceFallback
    else -> AskRoute.Active                       // it reconnects; the sheet says so
}

/**
 * Whether Quick Ask starts the mic as it opens: the setting is on, the phone can
 * listen and the mic is allowed, and nothing was shared in (a share opens to type).
 */
fun listensOnOpen(setting: Boolean, recogniser: Boolean, micAllowed: Boolean, sharedText: String, attachment: String?): Boolean =
    setting && recogniser && micAllowed && sharedText.isBlank() && attachment == null

/** True when a window's soft-input mode pans it for the keyboard (then the sheet must not lift itself too). */
fun isPan(softInputMode: Int): Boolean =
    softInputMode and android.view.WindowManager.LayoutParams.SOFT_INPUT_MASK_ADJUST == android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_PAN

/** What the screen offered, as the sheet shows it. */
enum class ScreenAccess { None, Available, Protected }

/**
 * The text of the screen the user was on, from the assist structure. Visible text
 * only, de-duplicated, capped. Password fields never reach here (the system
 * leaves their text out of the structure).
 */
fun screenText(roots: List<ScreenNode>, max: Int = 6000): String {
    val seen = LinkedHashSet<String>()
    fun walk(n: ScreenNode, depth: Int) {
        if (depth > 64 || seen.sumOf { it.length } > max) return
        n.text?.trim()?.takeIf { it.isNotEmpty() && it.length < 2000 }?.let { seen.add(it.replace(Regex("\\s+"), " ")) }
        n.children.forEach { walk(it, depth + 1) }
    }
    roots.forEach { walk(it, 0) }
    val out = seen.joinToString("\n")
    return if (out.length > max) out.take(max) else out
}

data class ScreenNode(val text: String?, val children: List<ScreenNode> = emptyList())

/** The prompt for one ask: the screen (only when the user chose "Use screen"), then the question. */
fun composeAsk(question: String, app: String?, screen: String?, screenshotPath: String?, onDevice: Boolean): String {
    val parts = mutableListOf<String>()
    if (!screen.isNullOrBlank() || screenshotPath != null) {
        val head = "[Context from my phone's screen, shared for this question${if (!app.isNullOrBlank()) " — $app" else ""}]"
        val body = buildString {
            append(head)
            if (!screen.isNullOrBlank()) {
                val fence = if (screen.contains("```")) "````" else "```"
                append("\nText on screen:\n$fence\n$screen\n$fence")
            }
            if (screenshotPath != null) {
                append(if (onDevice) "\nA screenshot is saved in your workspace at $screenshotPath."
                       else "\nA screenshot is saved at $screenshotPath. Look at it.")
            }
        }
        parts += body
    }
    parts += question.trim()
    return parts.joinToString("\n\n")
}

/** Starter prompts for an empty sheet; screen ones only when the screen is offered. */
fun suggestions(screen: ScreenAccess): List<Pair<String, Boolean>> = buildList {
    if (screen == ScreenAccess.Available) {
        add("Explain what's on my screen" to true)
        add("Summarise this" to true)
    }
    add("What's on my calendar today?" to false)
    add("Set a timer for 10 minutes" to false)
}
