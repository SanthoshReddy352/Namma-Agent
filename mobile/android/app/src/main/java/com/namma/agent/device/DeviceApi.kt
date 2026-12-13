package com.namma.agent.device

import android.net.Uri
import com.namma.agent.data.Api
import com.namma.agent.data.ApiException
import com.namma.agent.data.ChatSocket
import com.namma.agent.data.LinkState
import com.namma.agent.data.ServerProfile
import com.namma.agent.data.b
import com.namma.agent.data.jsonOf
import com.namma.agent.data.obj
import com.namma.agent.data.s
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/**
 * The app's REST calls, answered by the on-device agent instead of a server.
 * It speaks the same paths and shapes the server does for everything the
 * on-device mode offers (chats, models, memory, sub-agent runs, uploads); the
 * rest are server features (Projects, the Learning Room, MCP, messaging…) and
 * say so instead of pretending.
 */
class DeviceApi(private val agent: DeviceAgent) : Api(ServerProfile.DEVICE_URL, "") {

    override fun url(path: String): String = path

    override suspend fun get(path: String): JsonObject = route("GET", path, null)
    override suspend fun post(path: String, body: JsonElement?): JsonObject = route("POST", path, body.obj())
    override suspend fun patch(path: String, body: JsonElement?): JsonObject = route("PATCH", path, body.obj())
    override suspend fun delete(path: String): JsonObject = route("DELETE", path, null)

    override suspend fun upload(path: String, fileName: String, mime: String, bytes: ByteArray): JsonObject = withContext(Dispatchers.IO) {
        if (path != "/api/upload") throw notHere()
        if (bytes.size > 25 * 1024 * 1024) throw ApiException(413, "That file is too large (25 MB max on the phone).")
        jsonOf("ok" to true, "path" to agent.saveUpload(fileName, bytes), "name" to fileName, "size" to bytes.size)
    }

    private fun vaultOverview() = jsonOf("ok" to true, "backend" to "Android Keystore", "entries" to agent.vault.list(),
        "types" to DeviceVault.TYPES)

    private fun vaultRoute(method: String, handle: String, b: JsonObject): JsonObject = try {
        when (method) {
            "GET" -> vaultOverview()
            "POST" -> jsonOf("added" to agent.vault.add(b).s("handle")) + vaultOverview()
            "PATCH" -> jsonOf("updated" to agent.vault.update(handle, b).s("handle")) + vaultOverview()
            "DELETE" -> { val ok = agent.vault.delete(handle); vaultOverview() + jsonOf("ok" to ok, "deleted" to if (ok) handle else "") }
            else -> throw notHere()
        }
    } catch (e: DeviceVault.VaultError) {
        vaultOverview() + jsonOf("ok" to false, "error" to (e.message ?: "refused"))
    }

    private operator fun JsonObject.plus(o: JsonObject) = JsonObject(toMap() + o.toMap())

    private fun notHere() = ApiException(404, "Not available when the agent runs on this phone — that's a desktop/server feature.")

    suspend fun route(method: String, raw: String, body: JsonObject?): JsonObject = withContext(Dispatchers.IO) {
        val uri = Uri.parse("http://device$raw")
        val path = uri.path.orEmpty().trimEnd('/')
        val seg = path.removePrefix("/api/").split('/')
        val q = { k: String -> uri.getQueryParameter(k).orEmpty() }
        val b = body ?: JsonObject(emptyMap())
        when {
            method == "GET" && path == "/api/config" -> agent.config()
            method == "GET" && path == "/api/health" -> jsonOf("ok" to true)
            method == "GET" && path == "/api/onboarding" -> jsonOf("needed" to false, "models_configured" to agent.models().size,
                "provider_ready" to agent.models().isNotEmpty(), "show_provider_onboarding" to false)
            method == "GET" && path == "/api/configured_models" -> jsonOf("models" to agent.models().map { it.toJson(it.keyEnc.isNotBlank()) })
            method == "GET" && path == "/api/active_model" -> jsonOf("model_id" to agent.activeModelId())
            method == "POST" && path == "/api/active_model" -> {
                val id = b.s("model_id")
                if (id.isNotBlank() && agent.models().none { it.id == id }) jsonOf("ok" to false, "error" to "no such model")
                else { agent.db.put("active_model", id); jsonOf("ok" to true, "model_id" to agent.activeModelId()) }
            }

            // chats
            method == "GET" && path == "/api/sessions" -> jsonOf("sessions" to agent.db.sessions())
            seg.size == 2 && seg[0] == "sessions" -> when (method) {
                "GET" -> agent.sessionDetail(seg[1]) ?: throw ApiException(404, "That chat doesn't exist.")
                "PATCH" -> { agent.db.setTitle(seg[1], b.s("title")); jsonOf("ok" to true) }
                "DELETE" -> { agent.db.deleteSession(seg[1]); jsonOf("ok" to true) }
                else -> throw notHere()
            }

            // sub-agent runs
            method == "GET" && path == "/api/runs" -> jsonOf("runs" to agent.runs(q("session_id")))
            method == "POST" && seg.size == 3 && seg[0] == "runs" && seg[2] == "cancel" -> jsonOf("ok" to agent.cancelRun(seg[1]))

            // persona: one built-in persona on the phone
            method == "GET" && path == "/api/personas" -> jsonOf("active" to "core", "assistant_name" to agent.assistantName(),
                "personas" to listOf(jsonOf("id" to "core", "name" to agent.assistantName(), "title" to "", "source" to "builtin", "portrait" to "")))
            method == "POST" && path == "/api/persona" -> jsonOf("ok" to true)

            // memory (facts on the phone)
            method == "GET" && path == "/api/memory/facts" -> jsonOf("facts" to agent.db.facts(q("q")))
            method == "POST" && path == "/api/memory/facts" -> {
                val text = b.s("content").trim()
                if (text.isEmpty()) jsonOf("ok" to false, "error" to "Write something to remember.") else jsonOf("ok" to true, "id" to agent.db.addFact(text))
            }
            method == "DELETE" && seg.size == 3 && seg[0] == "memory" && seg[1] == "facts" ->
                jsonOf("ok" to agent.db.deleteFact(seg[2].toLongOrNull() ?: -1))

            // on-device settings (Settings → Model / Phone tools)
            method == "GET" && path == "/api/device/settings" -> agent.settings()
            method == "POST" && path == "/api/device/settings" -> { agent.updateSettings(b); agent.settings() }
            method == "POST" && path == "/api/device/models" -> when (b.s("action")) {
                "add" -> try {
                    val m = agent.addModel(b.s("provider"), b.s("type"), b.s("base_url"), b.s("model"), b.s("label"), b.s("api_key"))
                    jsonOf("ok" to true, "id" to m.id)
                } catch (e: IllegalArgumentException) { jsonOf("ok" to false, "error" to e.message) }
                "remove" -> { agent.removeModel(b.s("id")); jsonOf("ok" to true) }
                "activate" -> { agent.db.put("active_model", b.s("id")); jsonOf("ok" to true) }
                else -> jsonOf("ok" to false, "error" to "unknown action")
            }
            method == "POST" && path == "/api/device/models/list" -> try {
                jsonOf("ok" to true, "models" to agent.listProviderModels(b.s("type"), b.s("base_url"), b.s("api_key")))
            } catch (e: Exception) { jsonOf("ok" to false, "error" to (e.message ?: "Couldn't list models."), "models" to emptyList<String>()) }
            method == "POST" && path == "/api/device/models/test" -> try {
                jsonOf("ok" to true, "reply" to agent.testModel(b.s("id")))
            } catch (e: Exception) { jsonOf("ok" to false, "error" to (e.message ?: "The test call failed.")) }

            // the workspace sheet's Files tab: the agent's private folder, newest first
            method == "GET" && path == "/api/device/files" -> {
                val root = agent.tools.workspace.canonicalFile
                val files = root.walkTopDown().filter { it.isFile }.sortedByDescending { it.lastModified() }.take(300).map { f ->
                    jsonOf("path" to f.relativeTo(root).path.replace('\\', '/'), "size" to f.length(), "modified" to f.lastModified() / 1000.0)
                }.toList()
                jsonOf("files" to files)
            }

            // harmless answers for screens shared with server mode
            method == "GET" && path == "/api/env_status" -> jsonOf("env_set" to jsonOf())
            method == "GET" && path == "/api/devices" -> jsonOf("devices" to emptyList<Any>(), "urls" to jsonOf(), "me" to "")
            // Phase 17.5: the phone's own vault, sealed with the Keystore. Same shapes as the server.
            path == "/api/vault" -> vaultRoute(method, q("handle"), b)
            method == "GET" && path == "/api/devices/inbox" -> jsonOf("notifications" to emptyList<Any>())
            else -> throw notHere()
        }
    }
}

/**
 * The live channel for the on-device agent: the same messages the server's
 * `/ws` takes (user_input, stop, approval_response) and the same events back.
 * Always online — there's no network hop.
 */
class DeviceSocket(private val agent: DeviceAgent, api: Api) : ChatSocket(api) {
    private val online = MutableStateFlow(LinkState.Online)
    override val events: SharedFlow<JsonObject> get() = agent.events
    override val state: StateFlow<LinkState> get() = online
    override fun start() = Unit
    override fun stop() = Unit
    override fun nudge() = Unit

    override fun send(msg: JsonObject): Boolean {
        when (msg.s("type")) {
            "user_input" -> agent.startTurn(msg.s("text"), msg.s("session_id").ifBlank { null }, msg.s("mode").ifBlank { "agent" },
                msg.s("client_ref"), msg.s("turn_ref"), msg.s("model").ifBlank { null })
            "stop" -> agent.stop(msg.s("session_id").ifBlank { null })
            "approval_response" -> agent.answerApproval(msg.s("id"), msg.b("approved"), msg.s("scope").ifBlank { "once" })
            "password_response" -> Unit
        }
        return true
    }
}
