package com.namma.agent.assist

import android.graphics.Bitmap
import com.namma.agent.data.AppState
import com.namma.agent.data.LinkState
import com.namma.agent.data.Link
import com.namma.agent.data.ServerProfile
import com.namma.agent.data.friendly
import com.namma.agent.data.jsonOf
import com.namma.agent.data.s
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.util.UUID

/** What the assist gesture handed over. Held in memory only, dropped when the sheet closes. */
class ScreenContext(val app: String?, val text: String, val screenshot: Bitmap?, val protected: Boolean) {
    val access: ScreenAccess get() = when {
        protected -> ScreenAccess.Protected
        text.isNotBlank() || screenshot != null -> ScreenAccess.Available
        else -> ScreenAccess.None
    }
}

/**
 * One sheet's conversation with the agent: the paired agent when reachable, the
 * on-device agent when it isn't (and the phone has one set up).
 */
class AskController(private val app: AppState) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val _state = MutableStateFlow(AskState())
    val state: StateFlow<AskState> = _state
    private val _online = MutableStateFlow(false)
    val online: StateFlow<Boolean> = _online
    private val _onDevice = MutableStateFlow(false)
    val onDevice: StateFlow<Boolean> = _onDevice
    private var link: Link? = null
    private var ownLink = false
    private var listen: Job? = null
    /** Completes once [open] has picked the agent (null: none is set up). */
    private val picked = CompletableDeferred<Link?>()

    /** Pick the agent for this sheet and follow its events. */
    fun open() {
        if (link != null) return
        scope.launch {
            // Opened cold (long-press with the app not running), the saved servers aren't
            // read yet: without this wait the sheet found no agent and said
            // "Reconnecting" for good.
            app.ready.first { it }
            val active = app.link.value
            active?.socket?.nudge()
            val deviceProfile = app.store.snapshot().first.firstOrNull { it.isDevice }
            val route = chooseRoute(active?.isDevice == true, active?.socket?.state?.value, deviceProfile != null)
            val l = if (route == AskRoute.DeviceFallback && deviceProfile != null) {
                ownLink = true
                Link(deviceProfile, "", ServerProfile.DEVICE_URL, app.device)
            } else active
            link = l
            _onDevice.value = l?.isDevice == true
            picked.complete(l)
            if (l == null) { _online.value = false; return@launch }
            l.socket.start()
            listen = launch { l.socket.events.collect { msg -> _state.value = reduceAsk(_state.value, msg) } }
            launch { l.socket.state.collect { _online.value = it == LinkState.Online } }
        }
    }

    /** Send a question; [screen] only when the user ticked "Use screen". */
    fun ask(question: String, screen: ScreenContext?) {
        val q = question.trim()
        if (q.isEmpty() || _state.value.busy) return
        val prev = _state.value
        val ref = if (prev.sessionId == null) UUID.randomUUID().toString() else null
        _state.value = AskState(status = AskState.Status.Thinking, ref = ref ?: prev.ref, sessionId = prev.sessionId)
        scope.launch {
            // A tap that beats the agent being picked waits for it instead of being dropped.
            val l = link ?: picked.await()
            if (l == null) {
                _state.value = _state.value.copy(status = AskState.Status.Error,
                    error = "No agent is set up yet. Open the app to link one.")
                return@launch
            }
            try {
                var shotPath: String? = null
                val usable = screen?.takeIf { it.access == ScreenAccess.Available }
                val bmp = usable?.screenshot
                if (bmp != null) {
                    val bytes = withContext(Dispatchers.Default) {
                        ByteArrayOutputStream().also { bmp.compress(Bitmap.CompressFormat.JPEG, 85, it) }.toByteArray()
                    }
                    shotPath = l.api.upload("/api/upload", "screen.jpg", "image/jpeg", bytes).s("path").ifBlank { null }
                }
                val text = composeAsk(q, usable?.app, usable?.text, shotPath, l.isDevice)
                val ok = l.socket.send(jsonOf("type" to "user_input", "text" to text, "session_id" to prev.sessionId,
                    "client_ref" to ref, "turn_ref" to (ref ?: UUID.randomUUID().toString()), "mode" to "agent"))
                if (!ok) _state.value = _state.value.copy(status = AskState.Status.Error,
                    error = "Not connected to your agent yet. Try again in a moment.")
            } catch (e: Exception) {
                _state.value = _state.value.copy(status = AskState.Status.Error, error = e.friendly())
            }
        }
    }

    /** Upload something shared to the app and ask about it. */
    fun askAboutFile(question: String, name: String, mime: String, bytes: ByteArray) {
        scope.launch {
            val l = link ?: picked.await() ?: return@launch
            try {
                val path = l.api.upload("/api/upload", name, mime, bytes).s("path")
                val how = when {
                    l.isDevice && mime.startsWith("image/") -> "I shared an image saved in your workspace at $path ($name)."
                    l.isDevice -> "I shared a file saved in your workspace at $path ($name). Use read_file on it."
                    mime.startsWith("image/") -> "I shared an image saved at $path ($name). Look at it."
                    else -> "I shared a file saved at $path ($name). Use read_document on it."
                }
                ask("$how ${question.ifBlank { "What is this?" }}", null)
            } catch (e: Exception) {
                _state.value = _state.value.copy(status = AskState.Status.Error, error = e.friendly())
            }
        }
    }

    fun stop() {
        val sid = _state.value.sessionId ?: return
        link?.socket?.send(jsonOf("type" to "stop", "session_id" to sid))
    }

    /** Start over (a new chat next time). */
    fun reset() { _state.value = AskState() }

    /** Is this chat on the agent the app is using (so the app can open it)? */
    val openableInApp: Boolean get() = !ownLink

    fun close() {
        listen?.cancel()
        if (ownLink) link?.socket?.stop()
        link = null
        scope.cancel()
    }
}
