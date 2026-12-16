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
                    var keySent = false
                    combine(link.socket.state, app.store.phoneBridge) { s, on -> s to on }.collectLatest { (s, on) ->
                        if (s != LinkState.Online) return@collectLatest
                        val status = if (on) runCatching { kotlinx.coroutines.withContext(Dispatchers.IO) { com.namma.agent.device.DeviceStatus.build(context) } }.getOrNull() else null
                        link.socket.send(hello(deviceLabel(), if (on) tools else emptyList(), sealedSms = on, status = status))
                        // Phase 23.1: this phone approves sends and payments with its fingerprint.
                        if (!keySent) keySent = registerApprovalKey(link)
                        // Phase 24.2/24.3: keep the agent's device mesh current while online.
                        while (on) {
                            kotlinx.coroutines.delay(STATUS_EVERY_MS)
                            val st = runCatching { kotlinx.coroutines.withContext(Dispatchers.IO) { com.namma.agent.device.DeviceStatus.build(context) } }.getOrNull() ?: continue
                            link.socket.send(jsonOf("type" to "phone_status", "label" to deviceLabel(), "status" to st))
                        }
                    }
                }
                link.socket.events.collect { msg ->
                    if (msg.s("type") != "phone_tool_call") return@collect
                    launch(Dispatchers.Default) {
                        val on = runCatching { app.store.phoneBridgeNow() }.getOrDefault(true)
                        link.socket.send(when {
                            !on -> refuse(msg, "Using this phone is turned off in its settings.")
                            msg.s("name") == SEALED_SMS -> sealedSms(msg)
                            else -> runCall(tools, msg)
                        })
                    }
                }
            }
        }
    }

    /** The bank's OTP messages for the server's sealed reader (23.4) — server code only, never the model. */
    private fun sealedSms(msg: JsonObject): JsonObject {
        val since = ((msg["args"] as? JsonObject)?.get("since") as? kotlinx.serialization.json.JsonPrimitive)?.content?.toDoubleOrNull() ?: 0.0
        val rows = NotificationTools(context).sealedOtpTexts((since * 1000).toLong())
        val out = JsonArray(rows.map { jsonOf("from" to it.from, "text" to it.text, "ts" to it.time / 1000.0) })
        return jsonOf("type" to "phone_tool_result", "id" to msg.s("id"), "ok" to true, "result" to out.toString())
    }

    /** Register this phone's Keystore approval key with the linked server (true once done or not possible). */
    private suspend fun registerApprovalKey(link: Link): Boolean {
        if (!com.namma.agent.device.ApprovalKey.supported) return true
        val pub = runCatching { com.namma.agent.device.ApprovalKey.publicKey() }.getOrNull() ?: return true
        val prefs = context.getSharedPreferences("namma_approvals", Context.MODE_PRIVATE)
        val id = prefs.getString("install_id", null) ?: ("phone-" + java.util.UUID.randomUUID().toString().take(12)).also {
            prefs.edit().putString("install_id", it).apply()
        }
        return runCatching {
            link.api.post("/api/approvals/keys", jsonOf("device_id" to id, "public_key" to pub, "label" to deviceLabel()))
            true
        }.getOrDefault(false)
    }

    companion object {
        const val SEALED_SMS = "sealed_sms"
        private val OFFERED_GROUPS = setOf("apps", PlatformTools.GROUP)
        private val OFFERED_EXTRA = setOf("device_info")
        const val CALL_TIMEOUT_MS = 85_000L
        const val STATUS_EVERY_MS = 120_000L

        /** The phone tools offered to the linked agent (by group; each name once). */
        fun bridgedTools(phoneTools: List<PhoneTool>, own: List<PhoneTool>): List<PhoneTool> =
            (phoneTools.filter { it.group in OFFERED_GROUPS || it.name in OFFERED_EXTRA } + own).distinctBy { it.name }

        fun hello(label: String, tools: List<PhoneTool>, sealedSms: Boolean = false, status: JsonObject? = null): JsonObject = jsonOf(
            "type" to "phone_hello", "label" to label, "status" to status,
            "tools" to JsonArray(tools.map {
                jsonOf("name" to it.name, "description" to it.description, "parameters" to it.parameters, "destructive" to it.destructive,
                    // What other people wrote (notifications, the clipboard): the server treats it as a taint source.
                    "untrusted" to PhoneGate.untrusted(it.name, it.group))
            } + listOfNotNull(if (sealedSms) SEALED_SPEC else null)),
        )

        /** Internal: the server's code may call it; the model never sees it (23.4). */
        val SEALED_SPEC: JsonObject = jsonOf(
            "name" to SEALED_SMS, "internal" to true, "destructive" to false, "untrusted" to true,
            "description" to "Recent bank one-time-code messages, for the sealed OTP reader only.",
            "parameters" to jsonOf("type" to "object", "properties" to jsonOf("since" to jsonOf("type" to "number"))),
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
