package com.namma.agent.device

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
        if (path == "/api/learning/from_document") return@withContext agent.learningFromDocument(fileName, mime, bytes)
        if (path != "/api/upload") throw notHere()
        if (bytes.size > 25 * 1024 * 1024) throw ApiException(413, "That file is too large (25 MB max on the phone).")
        jsonOf("ok" to true, "path" to agent.saveUpload(fileName, bytes), "name" to fileName, "size" to bytes.size)
    }

    private fun notHere() = ApiException(404, "Not available when the agent runs on this phone — that's a desktop/server feature.")

    /** Route modules, asked in order; the first that knows the path answers (Phase 25.0). */
    private val modules: List<DeviceRoutes> = listOf(
        CoreRoutes(agent), ChatRoutes(agent), MemoryRoutes(agent), DeviceSettingsRoutes(agent), VaultRoutes(agent), InboxRoutes(agent),
        ConnectorRoutes(agent), PolicyRoutes(agent), AutomationRoutes(agent), ProactiveRoutes(agent), McpRoutes(agent), IntegrationRoutes(agent),
        PaymentRoutes(agent), LearningRoutes(agent),
    )

    suspend fun route(method: String, raw: String, body: JsonObject?): JsonObject = withContext(Dispatchers.IO) {
        val req = DeviceRequest.parse(method, raw, body)
        for (m in modules) m.handle(req)?.let { return@withContext it }
        throw notHere()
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
            "approval_response" -> agent.answerApproval(msg.s("id"), msg.b("approved"), msg.s("scope").ifBlank { "once" },
                msg.s("nonce"), msg.s("signature"))
            "password_response" -> Unit
        }
        return true
    }
}
