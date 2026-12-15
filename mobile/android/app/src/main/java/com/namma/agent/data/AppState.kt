package com.namma.agent.data

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import com.namma.agent.BuildConfig
import com.namma.agent.device.DeviceAgent
import com.namma.agent.device.DeviceApi
import com.namma.agent.device.DeviceSocket
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import java.util.UUID

/**
 * A live connection to the active agent. For a remote agent, [url] is the route
 * in use (the profile's own address or one of its alternatives); for the
 * on-device agent, the API and socket are answered in-process.
 */
class Link(val profile: ServerProfile, token: String, val url: String = profile.url, device: DeviceAgent? = null) {
    val api: Api = if (device != null) DeviceApi(device) else Api(url, token)
    val socket: ChatSocket = if (device != null) DeviceSocket(device, api) else ChatSocket(api)
    val isDevice: Boolean get() = profile.isDevice
}

/**
 * App-wide state: the linked agents, which one is active, and the live link to
 * it. Screens read [link] and talk to the agent through it.
 */
class AppState(context: Context) {
    private val appContext = context.applicationContext
    val store = ServerStore(appContext)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    private val _link = MutableStateFlow<Link?>(null)
    val link: StateFlow<Link?> = _link
    private val _ready = MutableStateFlow(false)
    /** False until the stored profiles have been read once (drives the splash). */
    val ready: StateFlow<Boolean> = _ready
    private val _config = MutableStateFlow<JsonObject?>(null)
    val config: StateFlow<JsonObject?> = _config
    private val _models = MutableStateFlow<List<JsonObject>>(emptyList())
    val models: StateFlow<List<JsonObject>> = _models
    private val _modelsKnown = MutableStateFlow(false)
    /** True once [models] holds the agent's real answer (not just the empty default), so a first-run setup never flashes. */
    val modelsKnown: StateFlow<Boolean> = _modelsKnown
    private val _onboarding = MutableStateFlow<JsonObject?>(null)
    /** GET /api/onboarding — `show_provider_onboarding` means the agent has no working model yet. */
    val onboarding: StateFlow<JsonObject?> = _onboarding

    /** Read-aloud prefs, cached for the engine (it asks synchronously, per utterance). */
    @Volatile private var voicePrefs = com.namma.agent.voice.VoicePrefs()
    private var voiceStarted = false

    /** Read-aloud for the whole app: one TextToSpeech engine, kept warm across screens. */
    val voice: com.namma.agent.voice.ReadAloud by lazy {
        voiceStarted = true
        com.namma.agent.voice.ReadAloud(appContext) { voicePrefs }
    }

    /** The on-device agent (created on first use; its data lives in this app's private storage). */
    val device: DeviceAgent by lazy { DeviceAgent(appContext) }

    val servers = store.servers
    private val phoneBridge by lazy { PhoneBridge(appContext, this, scope) }
    private var routeJob: Job? = null

    init {
        scope.launch {
            combine(store.servers, store.activeId) { list, id -> list.firstOrNull { it.id == id } ?: list.firstOrNull() }
                .distinctUntilChanged { a, b -> a?.id == b?.id && a?.tokenEnc == b?.tokenEnc && a?.url == b?.url }
                .collect { profile ->
                    val old = _link.value
                    val next = profile?.let { newLink(it, it.url) }
                    // Switching agents (this phone ⇄ a server): fetch the new one's
                    // config, models and onboarding *first*, then swap everything in
                    // one go — the UI never shows a blank, half-switched agent.
                    // (First launch keeps the quick path so the splash never waits.)
                    val pre = if (old != null && next != null) kotlinx.coroutines.withTimeoutOrNull(4000) { fetchLook(next) } else null
                    old?.socket?.stop()
                    _config.value = pre?.config
                    _models.value = pre?.models.orEmpty()
                    _modelsKnown.value = pre?.models != null
                    _onboarding.value = pre?.onboarding
                    _link.value = next
                    _switching.value = null
                    _ready.value = true
                    if (next != null) { if (pre == null) refreshConfig(next) else if (!next.isDevice) scope.launch { learnRoutes(next) } }
                    watchRoutes()
                }
        }
        watchNetwork()
        // Phase 21.0: offer this phone's tools to the linked agent while connected.
        phoneBridge.start()
        scope.launch {
            store.voicePrefs.collect { p ->
                val changed = p != voicePrefs
                voicePrefs = p
                if (changed && voiceStarted) voice.retune()
            }
        }
    }

    private fun newLink(p: ServerProfile, url: String): Link =
        if (p.isDevice) Link(p, "", ServerProfile.DEVICE_URL, device) else Link(p, TokenVault.open(p.tokenEnc), url)

    /** Phase 20: tell the active server whether the phone is on Do Not Disturb. */
    fun reportDnd(ctx: android.content.Context) {
        val l = _link.value ?: return
        if (l.isDevice) return
        scope.launch { com.namma.agent.work.NudgeAlerts.reportDnd(ctx.applicationContext, l.api) }
    }

    /** Feedback on a nudge to the server that sent it (a notification tap or button). */
    fun nudgeFeedback(serverId: String, nudgeId: String, outcome: String) {
        scope.launch {
            // 25.4: the phone's own agent keeps its own budget and weights.
            if (serverId == com.namma.agent.device.DeviceNudges.SERVER_ID) { runCatching { device.proactive.feedback(nudgeId, outcome) }; return@launch }
            val (servers, _) = store.snapshot()
            val s = servers.firstOrNull { it.id == serverId && !it.isDevice } ?: return@launch
            runCatching {
                Api(s.url, TokenVault.open(s.tokenEnc))
                    .post("/api/proactivity/nudges/$nudgeId/feedback", jsonOf("outcome" to outcome))
            }
        }
    }

    private class Look(val config: JsonObject?, val models: List<JsonObject>?, val onboarding: JsonObject?)

    /** An agent's config, models and onboarding, fetched together (null where a call failed). */
    private suspend fun fetchLook(l: Link): Look = kotlinx.coroutines.coroutineScope {
        val cfg = async { runCatching { l.api.get("/api/config") }.getOrNull() }
        val models = async { runCatching { l.api.get("/api/configured_models").objs("models") }.getOrNull() }
        val onb = async { runCatching { l.api.get("/api/onboarding") }.getOrNull() }
        Look(cfg.await(), models.await(), onb.await())
    }

    fun refreshConfig(l: Link? = _link.value) {
        l ?: return
        scope.launch {
            runCatching { l.api.get("/api/config") }.onSuccess { cfg ->
                _config.value = cfg
                val name = cfg.s("assistant_name")
                if (name.isNotBlank() && name != l.profile.assistantName) {
                    store.upsert(l.profile.copy(assistantName = name), makeActive = false)
                }
            }
            runCatching { l.api.get("/api/configured_models") }.onSuccess { _models.value = it.objs("models"); _modelsKnown.value = true }
            runCatching { l.api.get("/api/onboarding") }.onSuccess { _onboarding.value = it }
            if (!l.isDevice) learnRoutes(l)
        }
    }

    // ── several routes to one agent ────────────────────────────────────────
    // A phone linked at home (through the desktop's relay or the LAN listener)
    // can still reach the same agent away from home when it has a public
    // address. The server tells us its addresses; when the one in use stops
    // answering we probe the others and move the link to the first that does.

    private suspend fun learnRoutes(l: Link) {
        val urls = runCatching { l.api.get("/api/devices").o("urls") }.getOrNull() ?: return
        val alt = altUrlsFrom(urls, except = l.profile.url)
        val current = store.snapshot().first.firstOrNull { it.id == l.profile.id } ?: return
        val merged = (alt + current.altUrls.filter { it !in alt }).take(6)
        if (merged != current.altUrls) store.upsert(current.copy(altUrls = merged), makeActive = false)
    }

    /** While the link is offline for a while, look for another route (every 20 s). */
    private fun watchRoutes() {
        routeJob?.cancel()
        routeJob = scope.launch {
            var offlineTicks = 0
            while (isActive) {
                delay(10_000)
                val l = _link.value ?: continue
                if (l.isDevice) continue
                when (l.socket.state.value) {
                    LinkState.Online, LinkState.Unauthorized -> offlineTicks = 0
                    else -> if (++offlineTicks >= 2) { offlineTicks = 0; failover() }
                }
            }
        }
    }

    /** The phone changed networks (Wi-Fi ↔ mobile data): check the route right away. */
    private fun watchNetwork() {
        val cm = appContext.getSystemService(ConnectivityManager::class.java) ?: return
        runCatching {
            cm.registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: Network) {
                    scope.launch {
                        delay(1500)
                        val l = _link.value ?: return@launch
                        if (!l.isDevice && l.socket.state.value != LinkState.Online) failover() else l.socket.nudge()
                    }
                }
            })
        }
    }

    private var failingOver = false

    /** Probe the profile's routes in order and move the link to the first that answers. */
    suspend fun failover(): Boolean {
        val l = _link.value ?: return false
        if (l.isDevice || failingOver) return false
        val profile = store.snapshot().first.firstOrNull { it.id == l.profile.id } ?: return false
        if (profile.routes.size < 2) { l.socket.nudge(); return false }
        failingOver = true
        try {
            for (route in profile.routes) {
                val ok = runCatching { Api.probe(route, timeoutMs = 4000).s("product") == "namma-agent" }.getOrDefault(false)
                if (!ok) continue
                val cur = _link.value ?: return false
                if (cur.profile.id != profile.id) return false
                if (route == cur.url) { cur.socket.nudge(); return true }
                cur.socket.stop()
                val next = newLink(profile, route)
                _link.value = next
                next.socket.start()
                refreshConfig(next)
                return true
            }
            return false
        } finally {
            failingOver = false
        }
    }

    val assistantName: String
        get() = _config.value?.s("assistant_name")?.ifBlank { null } ?: _link.value?.profile?.assistantName?.ifBlank { null } ?: "Assistant"

    /** Pair with a server and make it active. Returns an error message or null. */
    suspend fun pair(rawUrl: String, code: String, deviceName: String): String? {
        val url = normalizeServerUrl(rawUrl)
        if (url.isBlank()) return "Enter your server's address."
        return try {
            val res = Api.pair(url, code, deviceName, BuildConfig.VERSION_NAME)
            val token = res.s("token")
            if (token.isBlank()) return res.s("error").ifBlank { "Pairing failed." }
            val existing = store.snapshot().first.firstOrNull { it.url == url }
            store.upsert(
                ServerProfile(
                    id = existing?.id ?: UUID.randomUUID().toString(),
                    url = url,
                    tokenEnc = TokenVault.seal(token),
                    deviceId = res.o("device").s("id"),
                    assistantName = res.s("name"),
                    label = existing?.label ?: "",
                    // The agent's other addresses (public URL, LAN), so this phone still
                    // reaches it on another network.
                    altUrls = altUrlsFrom(res.o("urls"), except = url),
                )
            )
            null
        } catch (e: Exception) {
            e.friendly()
        }
    }

    /** Add a server that doesn't need a key (a local desktop with auth off). */
    suspend fun addOpen(rawUrl: String): String? {
        val url = normalizeServerUrl(rawUrl)
        return try {
            val info = Api.probe(url)
            if (info.s("product") != "namma-agent") return "That address isn't a Namma Agent server."
            if (info.b("auth_required")) return "This server needs a pairing code."
            store.upsert(ServerProfile(id = UUID.randomUUID().toString(), url = url, assistantName = info.s("name")))
            null
        } catch (e: Exception) {
            e.friendly()
        }
    }

    /** Use the agent that runs on this phone (one profile; created the first time). */
    suspend fun useDevice() {
        val existing = store.snapshot().first.firstOrNull { it.isDevice }
        store.upsert(existing ?: ServerProfile(
            id = "device", url = ServerProfile.DEVICE_URL, kind = ServerProfile.KIND_DEVICE,
            assistantName = device.assistantName(),
        ))
    }

    /** The agent being switched to while its settings load (shown on its row at once), else null. */
    private val _switching = MutableStateFlow<String?>(null)
    val switching: StateFlow<String?> = _switching
    fun switchTo(id: String) = scope.launch {
        if (id == _link.value?.profile?.id) return@launch
        _switching.value = id
        store.setActive(id)
    }

    fun forget(id: String) = scope.launch {
        // Best effort: tell the server to revoke this device's key first.
        val l = _link.value
        if (l != null && l.profile.id == id && !l.isDevice && l.profile.deviceId.isNotBlank()) {
            runCatching { l.api.delete("/api/devices/${l.profile.deviceId}") }
        }
        store.remove(id)
    }

    fun rename(profile: ServerProfile, label: String) = scope.launch {
        store.upsert(profile.copy(label = label.trim()), makeActive = false)
    }
}
