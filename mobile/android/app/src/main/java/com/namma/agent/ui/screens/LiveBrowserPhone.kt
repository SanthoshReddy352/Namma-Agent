package com.namma.agent.ui.screens

import android.graphics.BitmapFactory
import android.util.Base64
import androidx.compose.foundation.Image
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import com.namma.agent.data.ChatSocket
import com.namma.agent.data.jsonOf
import com.namma.agent.data.s
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * Phase 24.4 (Lab: cloud browser): the agent's browser, live on the phone. Frames come
 * over the linked server's socket only while this panel is open. "Take over" pauses the
 * agent; your taps and typing then go to the page until you hand it back.
 */
object LiveView {
    data class State(val control: String = "agent", val request: String = "", val note: String = "")

    /** A server message → the panel's new state (pure; frames are handled apart). */
    fun reduce(st: State, m: JsonObject): State = when (m.s("type")) {
        "browser_state" -> st.copy(control = m.s("control").ifBlank { "agent" },
            note = m.s("note").ifBlank { m.s("error") }.ifBlank {
                if ((m["running"] as? JsonPrimitive)?.content == "false") "The agent's browser isn't open yet." else "" },
            request = (m["request"] as? JsonObject)?.s("reason") ?: st.request)
        "browser_control" -> st.copy(control = m.s("control").ifBlank { "agent" },
            request = (m["request"] as? JsonObject)?.s("reason") ?: "")
        "browser_handoff" -> st.copy(request = m.s("reason"))
        "browser_input_error" -> st.copy(note = m.s("error"))
        "browser_frame" -> st.copy(control = m.s("control").ifBlank { st.control })
        else -> st
    }

    /** A tap at (x, y) on a view of w × h → the server's click event (0..1 of the frame). */
    fun tap(x: Float, y: Float, w: Int, h: Int): JsonObject = jsonOf("type" to "browser_input",
        "event" to jsonOf("kind" to "click", "x" to (x / w.coerceAtLeast(1)).coerceIn(0f, 1f).toDouble(),
            "y" to (y / h.coerceAtLeast(1)).coerceIn(0f, 1f).toDouble()))

    fun text(t: String): JsonObject = jsonOf("type" to "browser_input", "event" to jsonOf("kind" to "text", "text" to t.take(500)))
    fun key(k: String): JsonObject = jsonOf("type" to "browser_input", "event" to jsonOf("kind" to "key", "key" to k))
    fun watch(on: Boolean): JsonObject = jsonOf("type" to "browser_watch", "on" to on)
    fun takeover(on: Boolean): JsonObject = jsonOf("type" to "browser_takeover", "on" to on)
}

@Composable
internal fun LiveBrowserPanel(socket: ChatSocket) {
    var st by remember { mutableStateOf(LiveView.State()) }
    var frame by remember { mutableStateOf<ImageBitmap?>(null) }
    var typed by remember { mutableStateOf("") }
    DisposableEffect(socket) {
        socket.send(LiveView.watch(true))
        onDispose { socket.send(LiveView.watch(false)) }
    }
    LaunchedEffect(socket) {
        socket.events.collect { m ->
            val type = m.s("type")
            if (!type.startsWith("browser_")) return@collect
            st = LiveView.reduce(st, m)
            if (type == "browser_frame") {
                val img = withContext(Dispatchers.Default) {
                    runCatching {
                        val bytes = Base64.decode(m.s("data"), Base64.DEFAULT)
                        BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()
                    }.getOrNull()
                }
                if (img != null) frame = img
            }
        }
    }
    val mine = st.control == "user"
    Column(Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
        Text(if (mine) "You have control" else "The agent's browser", style = MaterialTheme.typography.titleSmall)
        if (st.request.isNotBlank()) Text("The agent asks: ${st.request}", style = MaterialTheme.typography.bodySmall)
        val f = frame
        if (f != null) {
            Image(f, contentDescription = "The agent's browser page", contentScale = ContentScale.FillWidth,
                modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp).pointerInput(mine) {
                    if (mine) detectTapGestures { p -> socket.send(LiveView.tap(p.x, p.y, size.width, size.height)) }
                })
        } else {
            Text(st.note.ifBlank { "Waiting for the page…" }, style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.padding(vertical = 12.dp))
        }
        if (mine) {
            Row(Modifier.fillMaxWidth()) {
                OutlinedTextField(typed, { typed = it }, label = { Text("Tap a field above, then type") },
                    singleLine = true, modifier = Modifier.weight(1f))
            }
            Row {
                OutlinedButton(onClick = { if (typed.isNotEmpty()) { socket.send(LiveView.text(typed)); typed = "" } }) { Text("Send text") }
                OutlinedButton(onClick = { socket.send(LiveView.key("Enter")) }, modifier = Modifier.padding(start = 8.dp)) { Text("Enter") }
                Button(onClick = { socket.send(LiveView.takeover(false)) }, modifier = Modifier.padding(start = 8.dp)) { Text("Hand back") }
            }
        } else {
            OutlinedButton(onClick = { socket.send(LiveView.takeover(true)) }) { Text("Take over") }
        }
        if (st.note.isNotBlank() && frame != null) Text(st.note, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
    }
}
