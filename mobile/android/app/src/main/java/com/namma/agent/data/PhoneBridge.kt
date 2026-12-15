package com.namma.agent.data

import android.content.Context
import android.os.Build
import com.namma.agent.device.HealthTools
import com.namma.agent.device.LocationTools
import com.namma.agent.device.NotificationTools
import com.namma.agent.device.PhoneGate
import com.namma.agent.device.PhoneTool
import com.namma.agent.device.PlatformTools
import com.namma.agent.device.ToolError
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject

/**
 * Phase 21.0: lets the linked desktop/VPS agent use this phone. While the app is
 * connected (and Settings → Phone → "Your agent can use this phone" is on), it sends
 * `phone_hello` with the tools below; the server registers them as `phone_<name>`
 * and sends `phone_tool_call`s, answered with `phone_tool_result`.
 *
 * Only tools that act on the phone itself are offered: its controls
 * ([PlatformTools]), its notifications ([NotificationTools], 21.2), the app hand-offs (alarm, timer, map, compose, dial, open a
 * link, clipboard) and device_info. Web, files, memory and reminders stay the
 * server's own. Anything that changes a setting is destructive, so the server asks
 * the owner first; only the owner's own turns reach the phone at all.
 */
class PhoneBridge(private val context: Context, private val app: AppState, private val scope: CoroutineScope) {

    private val tools: List<PhoneTool> by lazy { bridgedTools(app.device.tools.all(), PlatformTools(context).all() + NotificationTools(context).all() +
        HealthTools(context).all() + LocationTools(context).all() +
        com.namma.agent.daily.DailyTools(context) { app.device.automations }.all() +     // 21.9
        com.namma.agent.flavor.FlavorTools(context).all()) }                              // 21.4-21.8 (full build)

    fun start() {
        scope.launch {
            app.link.collectLatest { link ->
                if (link == null || link.isDevice) return@collectLatest
                launch {
                    combine(link.socket.state, app.store.phoneBridge) { s, on -> s to on }.collect { (s, on) ->
                        if (s == LinkState.Online) link.socket.send(hello(deviceLabel(), if (on) tools else emptyList()))
                    }
                }
                link.socket.events.collect { msg ->
                    if (msg.s("type") != "phone_tool_call") return@collect
                    launch(Dispatchers.Default) {
                        val on = runCatching { app.store.phoneBridgeNow() }.getOrDefault(true)
                        link.socket.send(if (on) runCall(tools, msg) else refuse(msg, "Using this phone is turned off in its settings."))
                    }
                }
            }
        }
    }

    companion object {
        private val OFFERED_GROUPS = setOf("apps", PlatformTools.GROUP)
        private val OFFERED_EXTRA = setOf("device_info")
        const val CALL_TIMEOUT_MS = 85_000L

        /** The phone tools offered to the linked agent (by group; each name once). */
        fun bridgedTools(phoneTools: List<PhoneTool>, own: List<PhoneTool>): List<PhoneTool> =
            (phoneTools.filter { it.group in OFFERED_GROUPS || it.name in OFFERED_EXTRA } + own).distinctBy { it.name }

        fun hello(label: String, tools: List<PhoneTool>): JsonObject = jsonOf(
            "type" to "phone_hello", "label" to label,
            "tools" to JsonArray(tools.map {
                jsonOf("name" to it.name, "description" to it.description, "parameters" to it.parameters, "destructive" to it.destructive,
                    // What other people wrote (notifications, the clipboard): the server treats it as a taint source.
                    "untrusted" to PhoneGate.untrusted(it.name, it.group))
            }),
        )

        /** Run one `phone_tool_call` and build its `phone_tool_result`. Never throws. */
        suspend fun runCall(tools: List<PhoneTool>, msg: JsonObject): JsonObject {
            val id = msg.s("id")
            val name = msg.s("name")
            val tool = tools.firstOrNull { it.name == name } ?: return refuse(msg, "This phone doesn't offer '$name'.")
            val args = msg["args"] as? JsonObject ?: JsonObject(emptyMap())
            return try {
                val out = withTimeoutOrNull(CALL_TIMEOUT_MS) { tool.handler(args) }
                    ?: return refuse(msg, "It took too long on the phone.")
                val (text, image) = com.namma.agent.device.PhoneImage.split(out)
                if (image == null) jsonOf("type" to "phone_tool_result", "id" to id, "ok" to true, "result" to text)
                else jsonOf("type" to "phone_tool_result", "id" to id, "ok" to true, "result" to text, "image" to image)
            } catch (e: ToolError) {
                refuse(msg, e.message ?: "The phone couldn't do that.")
            } catch (e: Exception) {
                refuse(msg, "The phone couldn't do that (${e.javaClass.simpleName}: ${e.message}).")
            }
        }

        fun refuse(msg: JsonObject, why: String): JsonObject =
            jsonOf("type" to "phone_tool_result", "id" to msg.s("id"), "ok" to false, "error" to why)

        fun deviceLabel(): String = listOf(Build.MANUFACTURER, Build.MODEL)
            .filter { !it.isNullOrBlank() }.joinToString(" ") { it.replaceFirstChar { c -> c.uppercase() } }
            .ifBlank { "Android phone" }
    }
}
