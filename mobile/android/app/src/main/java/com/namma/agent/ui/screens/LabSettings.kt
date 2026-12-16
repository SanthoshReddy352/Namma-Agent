package com.namma.agent.ui.screens

import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.namma.agent.LocalApp
import com.namma.agent.data.b
import com.namma.agent.data.jsonOf
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.device.Situation
import com.namma.agent.ui.Nav
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.rememberActions
import com.namma.agent.ui.rememberLoaded
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * Phase 24: Settings → Lab. Early features, each off until turned on.
 * On this phone: the situation summary (24.3). Linked to a computer or server, the
 * agent's own Lab switches are listed below too (the same ones as its web Settings → Lab).
 */
@Composable
internal fun LabSettings(nav: Nav) {
    val app = LocalApp.current
    val ctx = LocalContext.current
    val linked = app.link.value?.isDevice == false
    var tick by remember { mutableIntStateOf(0) }
    var situationOn by remember { mutableStateOf(Situation.enabled(ctx)) }
    var shadowOn by remember { mutableStateOf(Situation.shadowEnabled(ctx)) }
    SubScreen("Lab", nav) {
        LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
            item { Hint("Early features that may change or break. Each stays off until you turn it on, and you can turn it off again at any time.") }
            item { SectionLabel("On this phone") }
            item {
                ToggleRow("Situation summary", situationOn,
                    "Keeps a private timeline on this phone (calendar, Do Not Disturb, a car or earbuds on Bluetooth, movement, " +
                        "and whether you're at Home or Work). Only one line, like \"Driving · meeting at 10:00\", goes to your agent, " +
                        "so it holds messages until a better moment. Turning it off deletes the timeline.") {
                    Situation.setEnabled(ctx, it); situationOn = it; tick++
                }
            }
            if (situationOn) {
                item { SituationPanel(tick) { tick++ } }
            }
            if (com.namma.agent.flavor.FlavorTools.FULL) item {
                // 24.1: the Shadow Display (full build + Shizuku).
                ToggleRow("Shadow display", shadowOn,
                    "Lets the agent open an allowed app on a second screen and work in it while you keep using your phone. " +
                        "You see it as a small floating card you can drag; ask the agent to hand it over and it moves to your screen. " +
                        "Needs Shizuku, and the app must be allowed in Hands mode. Some phones don't support it; then hands mode is used.") {
                    Situation.setShadowEnabled(ctx, it); shadowOn = it
                }
            }
            if (linked) {
                item { SectionLabel("Your agent's Lab") }
                item { ServerLab() }
            }
        }
    }
}

@Composable
private fun SituationPanel(tick: Int, onChange: () -> Unit) {
    val ctx = LocalContext.current
    val t = NammaTheme.tokens
    var line by remember { mutableStateOf<String?>(null) }
    var rows by remember { mutableStateOf<List<Pair<Long, String>>>(emptyList()) }
    var places by remember { mutableStateOf<Set<String>>(emptySet()) }
    var note by remember { mutableStateOf("") }
    LaunchedEffect(tick) {
        withContext(Dispatchers.IO) {
            line = runCatching { Situation.current(ctx)?.first }.getOrNull()
            rows = runCatching { Situation.timeline(ctx) }.getOrDefault(emptyList()).reversed().take(30)
            places = Situation.places(ctx).keys
        }
    }
    val fmt = remember { DateTimeFormatter.ofPattern("EEE HH:mm") }
    Text("Right now: " + (line?.ifBlank { "nothing notable" } ?: "…"), style = MaterialTheme.typography.bodyLarge,
        modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
    Text("Home and Work are matched on this phone only; their location is never sent. " +
        (if (places.isEmpty()) "None saved yet." else "Saved: " + places.sorted().joinToString(", ") + "."),
        style = MaterialTheme.typography.bodySmall, color = t.fgMuted, modifier = Modifier.padding(horizontal = 20.dp))
    Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp)) {
        TextButton(onClick = {
            note = if (Situation.savePlace(ctx, "home")) "Saved this spot as Home." else "No recent location. Allow location for the app, open Maps once, and try again."
            onChange()
        }) { Text("I'm at home") }
        TextButton(onClick = {
            note = if (Situation.savePlace(ctx, "work")) "Saved this spot as Work." else "No recent location. Allow location for the app, open Maps once, and try again."
            onChange()
        }) { Text("I'm at work") }
        if (places.isNotEmpty()) TextButton(onClick = { Situation.forgetPlaces(ctx); note = "Forgot Home and Work."; onChange() }) { Text("Forget") }
    }
    if (note.isNotBlank()) Text(note, style = MaterialTheme.typography.bodySmall, color = t.fgMuted, modifier = Modifier.padding(horizontal = 20.dp))
    SectionLabel("Timeline (last 48 hours, on this phone)")
    if (rows.isEmpty()) Hint("Nothing recorded yet. A line is added when your situation changes.")
    rows.forEach { (ts, text) ->
        Text(Instant.ofEpochMilli(ts).atZone(ZoneId.systemDefault()).format(fmt) + "  " + text,
            style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(horizontal = 20.dp, vertical = 2.dp))
    }
    if (rows.isNotEmpty()) TextButton(onClick = { Situation.clear(ctx); onChange() }, modifier = Modifier.padding(horizontal = 12.dp)) {
        Text("Delete the timeline")
    }
}

@Composable
private fun ServerLab() {
    val actions = rememberActions()
    val data = rememberLoaded { it.get("/api/lab") }
    val o = data.value
    if (o == null) { Hint(data.error ?: "Loading…"); return }
    fun save(body: kotlinx.serialization.json.JsonObject) = actions.run(after = { data.reload() }) { it.post("/api/lab", body) }
    ToggleRow("Turn on Lab features", o.b("enabled"), "The master switch on your agent") { save(jsonOf("enabled" to it)) }
    o.objs("features").forEach { f ->
        val where = when (f.s("where")) { "phone" -> "Runs on your phone"; "desktop" -> "Runs on your computer"; else -> "Runs on your agent" }
        ToggleRow(f.s("label"), f.b("on"), f.s("description") + " ($where)") {
            if (o.b("enabled")) save(jsonOf("features" to jsonOf(f.s("id") to it)))
        }
    }
    // 24.4: the agent's browser, live, once the cloud browser feature is on.
    val cloudOn = o.b("enabled") && o.objs("features").any { it.s("id") == "cloud_browser" && it.b("on") }
    val link by LocalApp.current.link.collectAsState()
    val socket = link?.takeIf { !it.isDevice }?.socket
    var watching by remember { mutableStateOf(false) }
    if (cloudOn && socket != null) {
        TextButton(onClick = { watching = !watching }) { Text(if (watching) "Close live view" else "Open the agent's browser, live") }
        if (watching) LiveBrowserPanel(socket)
    }
}
