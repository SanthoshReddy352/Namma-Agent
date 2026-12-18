package com.namma.agent.ui.screens

import com.namma.agent.ui.components.T
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.google.zxing.BarcodeFormat
import com.journeyapps.barcodescanner.BarcodeEncoder
import com.namma.agent.BuildConfig
import com.namma.agent.LocalApp
import com.namma.agent.data.LinkState
import com.namma.agent.data.ServerProfile
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import com.namma.agent.data.l
import com.namma.agent.data.o
import com.namma.agent.data.objs
import com.namma.agent.data.parseTime
import com.namma.agent.data.relativeTime
import com.namma.agent.data.s
import com.namma.agent.data.strings
import com.namma.agent.ui.Nav
import com.namma.agent.ui.Refreshable
import com.namma.agent.ui.components.AppTopBar
import com.namma.agent.ui.components.Avatar
import com.namma.agent.ui.components.Chip
import com.namma.agent.ui.components.ConfirmDialog
import com.namma.agent.ui.components.EmptyState
import com.namma.agent.ui.components.ErrorState
import com.namma.agent.ui.components.ListRow
import com.namma.agent.ui.components.OnlineGreen
import com.namma.agent.ui.components.LoadingState
import com.namma.agent.ui.components.RowGroup
import com.namma.agent.ui.components.ScreenTitle
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.components.StatusDot
import com.namma.agent.ui.components.TextInputDialog
import com.namma.agent.ui.components.TouchTarget
import com.namma.agent.ui.rememberActions
import com.namma.agent.ui.rememberLoaded
import com.namma.agent.ui.theme.Palettes
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

@Composable
internal fun SubScreen(title: String, nav: Nav, subtitle: String? = null, showBack: Boolean = true, actions: @Composable () -> Unit = {}, content: @Composable () -> Unit) {
    Scaffold(containerColor = androidx.compose.ui.graphics.Color.Transparent,
        topBar = { AppTopBar(title, subtitle, onBack = if (showBack) ({ nav.back() }) else null, actions = actions) }) { pad ->
        Box(Modifier.padding(pad).fillMaxSize()) { content() }
    }
}

@Composable
internal fun <T> Body(data: com.namma.agent.ui.Loaded<T>, content: @Composable (T) -> Unit) {
    Refreshable(data) {
        val v = data.value
        when {
            data.loading && v == null -> LoadingState()
            data.error != null && v == null -> ErrorState(data.error!!, { data.reload() })
            v != null -> content(v)
        }
    }
}

// ── Tools ───────────────────────────────────────────────────────────────────

@Composable
fun ToolsScreen(nav: Nav) {
    val actions = rememberActions()
    val data = rememberLoaded { it.get("/api/tools").objs("tools") }
    var open by rememberSaveable { mutableStateOf("") }
    SubScreen("Tools", nav) {
        Body(data) { tools ->
            val groups = tools.groupBy { it.s("category").ifBlank { "general" } }.toSortedMap()
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item { Text("Turn whole toolsets on or off. Fewer tools means faster, cheaper replies.", style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(20.dp)) }
                groups.forEach { (cat, list) ->
                    val on = list.count { it.b("enabled", true) }
                    item(key = "cat-$cat") {
                        ListRow(cat.replace('_', ' ').replaceFirstChar { it.uppercase() }, "$on of ${list.size} on · tap to see tools",
                            T.Package, onClick = { open = if (open == cat) "" else cat },
                            trailing = {
                                Switch(checked = on > 0, onCheckedChange = { v ->
                                    actions.run(after = { data.reload() }) { it.post("/api/toolset/toggle", jsonOf("category" to cat, "enabled" to v)) }
                                }, modifier = Modifier.semantics { contentDescription = "$cat toolset" })
                            })
                    }
                    if (open == cat) items(list, key = { "t-" + it.s("name") }) { t ->
                        ListRow(t.s("name"), (if (t.b("destructive")) "Asks first · " else "") + t.s("description").ifBlank { t.s("unavailable") }, maxSubtitleLines = 2,
                            trailing = {
                                Switch(checked = t.b("enabled", true), onCheckedChange = { v ->
                                    actions.run(after = { data.reload() }) { it.post("/api/tools/toggle", jsonOf("name" to t.s("name"), "enabled" to v)) }
                                }, modifier = Modifier.semantics { contentDescription = t.s("name") })
                            })
                    }
                }
            }
        }
    }
}

// ── Skills ──────────────────────────────────────────────────────────────────

@Composable
fun SkillsScreen(nav: Nav) {
    val actions = rememberActions()
    val data = rememberLoaded { it.get("/api/skills").objs("skills") }
    SubScreen("Skills", nav) {
        Body(data) { skills ->
            if (skills.isEmpty()) EmptyState(T.Bolt, "No skills yet", "Skills are procedures your agent learns as it works for you.")
            else LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                items(skills, key = { it.s("name") }) { s ->
                    ListRow(s.s("name"), s.s("description"), maxSubtitleLines = 3,
                        trailing = {
                            Switch(checked = s.b("enabled", true), enabled = s.b("supported", true), onCheckedChange = { v ->
                                actions.run(after = { data.reload() }) { it.post("/api/skills/toggle", jsonOf("name" to s.s("name"), "enabled" to v)) }
                            }, modifier = Modifier.semantics { contentDescription = s.s("name") })
                        })
                }
            }
        }
    }
}

// ── MCP ─────────────────────────────────────────────────────────────────────

@Composable
fun McpScreen(nav: Nav) {
    val actions = rememberActions()
    val data = rememberLoaded { it.get("/api/mcp").objs("servers") }
    val ctx = androidx.compose.ui.platform.LocalContext.current
    // Back from a browser sign-in: show the server connected.
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { data.reload() }
    fun signIn(name: String) = actions.run(after = { data.reload() }) { api ->
        val r = api.post("/api/mcp/servers/${java.net.URLEncoder.encode(name, "UTF-8").replace("+", "%20")}/sign-in")
        if (!r.b("ok") || r.s("authorize_url").isBlank()) throw IllegalStateException(r.s("error").ifBlank { "Couldn't start the sign-in" })
        val uri = android.net.Uri.parse(r.s("authorize_url"))
        runCatching { androidx.browser.customtabs.CustomTabsIntent.Builder().build().launchUrl(ctx, uri) }
            .recoverCatching { ctx.startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, uri)) }
    }
    SubScreen("MCP servers", nav, actions = {
        TextButton(onClick = { actions.run("Reconnecting servers", after = { data.reload() }) { it.post("/api/mcp/reload") } }) { Text("Reload") }
    }) {
        Body(data) { servers ->
            if (servers.isEmpty()) EmptyState(T.Plug, "No MCP servers", "Add one from the catalogue, or ask your agent to set one up for you.")
            else LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                items(servers, key = { it.s("name") }) { s ->
                    val state = s.s("state")
                    ListRow(s.s("name"), listOf(state, "${s.a("tools").size} tools", s.s("error")).filter { it.isNotBlank() }.joinToString(" · "),
                        leading = { StatusDot(when (state) { "connected" -> OnlineGreen; "error", "failed" -> MaterialTheme.colorScheme.error; else -> MaterialTheme.colorScheme.outline }) },
                        trailing = {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                if (state == "needs_sign_in") TextButton(onClick = { signIn(s.s("name")) }) { Text("Sign in") }
                                Switch(checked = s.b("enabled", true), onCheckedChange = { v ->
                                    actions.run(after = { data.reload() }) { it.post("/api/mcp/server/toggle", jsonOf("name" to s.s("name"), "enabled" to v)) }
                                }, modifier = Modifier.semantics { contentDescription = s.s("name") })
                            }
                        })
                }
            }
        }
    }
}

// ── Messaging ───────────────────────────────────────────────────────────────

@Composable
fun CommsScreen(nav: Nav) {
    val actions = rememberActions()
    val data = rememberLoaded { it.get("/api/comms/status") }
    SubScreen("Messaging", nav) {
        Body(data) { st ->
            val running = st.b("running")
            val available = st.a("available").strings()
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item {
                    Surface(color = MaterialTheme.colorScheme.surfaceContainerLow, shape = MaterialTheme.shapes.large, modifier = Modifier.fillMaxWidth().padding(16.dp)) {
                        Column(Modifier.padding(16.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                StatusDot(if (running) OnlineGreen else MaterialTheme.colorScheme.outline)
                                Spacer(Modifier.width(8.dp))
                                Text(if (running) "Gateway running" else "Gateway stopped", style = MaterialTheme.typography.titleMedium)
                            }
                            Text(if (available.isEmpty()) "No channels configured yet. Add a bot token on your computer in Settings → Messaging."
                            else "Configured: " + available.joinToString(", "), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(top = 6.dp))
                            Spacer(Modifier.size(12.dp))
                            if (running) OutlinedButton(onClick = { actions.run("Gateway stopped", after = { data.reload() }) { it.post("/api/comms/stop") } },
                                modifier = Modifier.heightIn(min = TouchTarget)) { Text("Stop gateway") }
                            else Button(onClick = { actions.run("Gateway started", after = { data.reload() }) { it.post("/api/comms/start") } },
                                enabled = available.isNotEmpty(), modifier = Modifier.heightIn(min = TouchTarget)) { Text("Start gateway") }
                        }
                    }
                }
                item { SectionLabel("Who can do what") }
                item {
                    Text("Owner: full access. Trusted: risky tools are refused. Untrusted: chat only.", style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 20.dp))
                }
                val trust = st.o("trust")
                val levels = st.a("trust_levels").strings().ifEmpty { listOf("owner", "trusted", "untrusted") }
                items(trust.keys.toList(), key = { "trust-$it" }) { ch ->
                    Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
                        Text(ch.replaceFirstChar { it.uppercase() }, style = MaterialTheme.typography.bodyLarge)
                        SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
                            levels.forEachIndexed { i, lv ->
                                SegmentedButton(selected = trust.s(ch) == lv, shape = SegmentedButtonDefaults.itemShape(i, levels.size), modifier = Modifier.heightIn(min = TouchTarget),
                                    onClick = { actions.run(after = { data.reload() }) { it.post("/api/comms/trust", jsonOf("channel" to ch, "level" to lv)) } }) {
                                    Text(lv.replaceFirstChar { it.uppercase() })
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

// ── Automations ─────────────────────────────────────────────────────────────

@Composable
fun AutomationsScreen(nav: Nav) {
    val actions = rememberActions()
    val data = rememberLoaded { api -> api.get("/api/routines").objs("routines") to api.get("/api/watchers").objs("watchers") }
    SubScreen("Automations", nav) {
        Body(data) { (routines, watchers) ->
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item {
                    Text("Create them by asking in chat — \"every weekday at 8, send me a news brief\" or \"tell me when this page changes\". Results arrive here and in Notifications.",
                        style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(20.dp))
                }
                item {
                    ListRow("All activity", "Every routine, watcher, reminder and background task run", T.Activity,
                        onClick = { nav.go("automations/all/all") }, onClickLabel = "Open activity")
                }
                item { SectionLabel("Routines") }
                if (routines.isEmpty()) item { Text("No routines yet.", modifier = Modifier.padding(horizontal = 20.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
                items(routines, key = { "r" + it.s("id") }) { r -> AutomationRow(r, "routines", T.CalendarRepeat, actions, nav) { data.reload() } }
                item { SectionLabel("Watchers") }
                if (watchers.isEmpty()) item { Text("No watchers yet.", modifier = Modifier.padding(horizontal = 20.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
                items(watchers, key = { "w" + it.s("id") }) { w -> AutomationRow(w, "watchers", T.Eye, actions, nav) { data.reload() } }
            }
        }
    }
}

@Composable
private fun AutomationRow(o: JsonObject, kind: String, icon: androidx.compose.ui.graphics.vector.ImageVector, actions: com.namma.agent.ui.Actions, nav: Nav, reload: () -> Unit) {
    var confirm by remember { mutableStateOf(false) }
    val id = o.s("id")
    // The server and the phone both send a routine's schedule as an object: say it in words, not as JSON.
    val schedule = (o["schedule"] as? JsonObject)?.let { com.namma.agent.device.AutoSchedule.describe(it) } ?: o.s("schedule")
    val detail = listOf(schedule, o.s("cron"), o.s("kind"), o.s("target"), o.s("prompt").take(80), o.s("intent").take(80))
        .filter { it.isNotBlank() }.distinct().joinToString(" · ")
    // Phase 16.8: tap a row for its History; the pill and run line show how it's doing.
    Column {
    ListRow(o.s("name").ifBlank { o.s("title") }.ifBlank { "Untitled" }, detail, icon, maxSubtitleLines = 2,
        onClick = { nav.go("automations/${kind.dropLast(1)}/$id") }, onClickLabel = "Open history",
        trailing = {
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { actions.run("Running now — the result arrives in Notifications") { it.post("/api/$kind/$id/run") } }) { Text("Run") }
                Switch(checked = o.b("enabled", true), onCheckedChange = { v ->
                    actions.run(after = reload) { it.post("/api/$kind/toggle", jsonOf("id" to (id.toIntOrNull() ?: 0), "enabled" to v)) }
                }, modifier = Modifier.semantics { contentDescription = "Enabled" })
                IconButton(onClick = { confirm = true }) { Icon(T.Trash, "Delete") }
            }
        })
    Row(Modifier.padding(start = 66.dp, end = 16.dp, bottom = 10.dp), verticalAlignment = Alignment.CenterVertically) {
        RunStatusChip(o.s("last_status"), paused = o.s("paused_reason").isNotBlank())
        val line = com.namma.agent.data.AutomationRuns.runLine(o)
        if (line.isNotBlank()) {
            Spacer(Modifier.width(8.dp))
            Text(line, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.semantics { contentDescription = "Run summary: $line" })
        }
    }
    }
    if (confirm) ConfirmDialog("Delete this ${kind.dropLast(1)}?", "It stops running.", "Delete", destructive = true,
        onConfirm = { actions.run(after = reload) { it.delete("/api/$kind/$id") } }, onDismiss = { confirm = false })
}

// ── Memory: see MemoryScreen.kt (graph, entities, core memory, search) ──────

// ── Inbox ───────────────────────────────────────────────────────────────────

@Composable
fun InboxScreen(nav: Nav) {
    val app = LocalApp.current
    val actions = rememberActions()
    val data = rememberLoaded { it.get("/api/devices/inbox?limit=100").objs("notifications") }
    // Phase 20: nudges you rated here, so their buttons give way to a thank-you.
    val rated = remember { androidx.compose.runtime.mutableStateMapOf<String, String>() }
    LaunchedEffect(data.value) {
        val top = data.value?.firstOrNull()?.l("id") ?: return@LaunchedEffect
        app.link.value?.profile?.id?.let { app.store.setInboxSeen(it, top) }
    }
    SubScreen("Notifications", nav) {
        Body(data) { items ->
            if (items.isEmpty()) EmptyState(T.Bell, "Nothing yet",
                "Routine results, watcher alerts and reminders from your agent land here — even while the app is closed.")
            else LazyColumn(contentPadding = PaddingValues(16.dp, 8.dp, 16.dp, 40.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                items(items, key = { it.s("id") }) { n ->
                    Surface(color = MaterialTheme.colorScheme.surfaceContainerLow, shape = MaterialTheme.shapes.large, modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(16.dp)) {
                            Row {
                                if (n.s("kind") == "brief") Text("Brief · ", style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary)
                                Text(n.s("title").ifBlank { "Message" }, style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                                Text(relativeTime((n.l("created") * 1000)), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            Spacer(Modifier.size(6.dp))
                            // A brief's plain lines as sections; other messages are markdown.
                            if (n.s("kind") == "brief") com.namma.agent.ui.components.BriefBody(n.s("body"))
                            else com.namma.agent.ui.components.Markdown(n.s("body"))
                            val meta = com.namma.agent.data.nudgeMeta(n)
                            if (meta != null) {
                                if (meta.why.isNotBlank()) Text("Why: ${meta.why}", style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 6.dp))
                                val done = rated[meta.nudgeId]
                                if (done != null) Text(done, style = MaterialTheme.typography.labelSmall, modifier = Modifier.padding(top = 6.dp))
                                else Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                    TextButton(onClick = {
                                        actions.run { it.post("/api/proactivity/nudges/${meta.nudgeId}/feedback", jsonOf("outcome" to "acted")) }
                                        rated[meta.nudgeId] = "Thanks — noted."
                                    }) { Text("Useful") }
                                    TextButton(onClick = {
                                        actions.run { it.post("/api/proactivity/nudges/${meta.nudgeId}/feedback", jsonOf("outcome" to "not_useful")) }
                                        rated[meta.nudgeId] = "Noted — fewer like that."
                                    }) { Text("Not useful") }
                                    if (com.namma.agent.data.Nudges.routeFor(meta) == "tasks") TextButton(onClick = { nav.go("tasks") }) { Text("Open Tasks") }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

// ── Linked devices + pairing ────────────────────────────────────────────────

@Composable
fun DevicesScreen(nav: Nav) {
    val app = LocalApp.current
    val actions = rememberActions()
    val data = rememberLoaded { it.get("/api/devices") }
    var pairing by remember { mutableStateOf<JsonObject?>(null) }
    var revoke by remember { mutableStateOf<JsonObject?>(null) }
    var publicUrl by remember { mutableStateOf<String?>(null) }
    SubScreen("Linked devices", nav) {
        Body(data) { d ->
            val urls = d.o("urls")
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item {
                    Column(Modifier.padding(16.dp)) {
                        Button(onClick = { actions.run { api -> pairing = api.post("/api/devices/pairing", jsonOf("url" to (urls.s("public").ifBlank { app.link.value?.profile?.url.orEmpty() }))) } },
                            modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) {
                            Icon(T.Plus, null); Spacer(Modifier.width(8.dp)); Text("Pair another device")
                        }
                        if (!d.b("master_token") && urls.s("public").isNotBlank()) {
                            Row(Modifier.padding(top = 10.dp), verticalAlignment = Alignment.Top) {
                                Icon(T.AlertTriangle, null, tint = MaterialTheme.colorScheme.error, modifier = Modifier.size(18.dp))
                                Spacer(Modifier.width(6.dp))
                                Text("This server has a public address but no master access token. Linked devices still need their keys, but set server.auth_token for full protection.",
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                            }
                        }
                    }
                }
                item { SectionLabel("Address other devices use") }
                item {
                    ListRow(urls.s("public").ifBlank { "Not set" }, "Public URL — set it when the agent runs on a server or behind a tunnel",
                        T.Cloud, onClick = { publicUrl = urls.s("public") }, trailing = { Icon(T.Pencil, "Edit public URL") })
                }
                item { SectionLabel("Devices") }
                val me = d.s("me")
                val devices = d.objs("devices")
                if (devices.isEmpty()) item { Text("No devices linked yet.", modifier = Modifier.padding(horizontal = 20.dp)) }
                items(devices, key = { it.s("id") }) { dev ->
                    val seen = (dev.l("last_seen") * 1000)
                    ListRow(
                        dev.s("name") + if (dev.s("id") == me) " (this phone)" else "",
                        listOf(dev.s("platform").replaceFirstChar { it.uppercase() }, if (seen > 0) "active ${relativeTime(seen)}" else "", dev.s("last_ip")).filter { it.isNotBlank() }.joinToString(" · "),
                        if (dev.s("platform") == "android" || dev.s("platform") == "ios") T.DeviceMobile else T.Devices,
                        trailing = { TextButton(onClick = { revoke = dev }) { Text("Revoke", color = MaterialTheme.colorScheme.error) } },
                    )
                }
            }
        }
    }
    pairing?.let { PairingSheet(it, onDismiss = { pairing = null; data.reload() }) }
    revoke?.let { dev ->
        val mine = dev.s("id") == data.value?.s("me")
        ConfirmDialog("Revoke ${dev.s("name")}?",
            if (mine) "This phone loses access right away and you'll need a new pairing code to reconnect." else "Its key stops working immediately.",
            "Revoke", destructive = true,
            onConfirm = { actions.run("Revoked", after = { data.reload() }) { it.delete("/api/devices/${dev.s("id")}") } }, onDismiss = { revoke = null })
    }
    publicUrl?.let { cur ->
        TextInputDialog("Public URL", "https://agent.example.com", cur, confirm = "Save",
            supporting = "The address phones and other computers use to reach this agent (your Oracle VM's domain, a Cloudflare tunnel, …). Leave blank for local network only.",
            onConfirm = { v -> actions.run("Saved", after = { data.reload() }) { it.post("/api/gateway/settings", jsonOf("public_url" to v)) } },
            onDismiss = { publicUrl = null })
    }
}

@Composable
private fun PairingSheet(p: JsonObject, onDismiss: () -> Unit) {
    val link = p.s("qr_link").ifBlank { p.s("link") }   // a web link any camera app opens
    val qr = remember(link) { runCatching { BarcodeEncoder().encodeBitmap(link, BarcodeFormat.QR_CODE, 720, 720) }.getOrNull() }
    var left by remember { mutableStateOf(p.i("ttl", 600)) }
    LaunchedEffect(p) { while (left > 0) { delay(1000); left-- } }
    androidx.compose.material3.AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Pair a device") },
        text = {
            Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.fillMaxWidth()) {
                if (qr != null) Image(qr.asImageBitmap(), contentDescription = "Pairing QR code", modifier = Modifier.size(220.dp).clip(RoundedCornerShape(12.dp)).background(Color.White))
                Spacer(Modifier.size(12.dp))
                Text(p.s("display"), fontFamily = FontFamily.Monospace, fontSize = 30.sp, letterSpacing = 3.sp,
                    modifier = Modifier.semantics { contentDescription = "Code " + p.s("display").toCharArray().joinToString(" ") })
                Text(p.s("url"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.size(8.dp))
                Text(if (left > 0) "Expires in ${left / 60}:${"%02d".format(left % 60)} · works once" else "Expired — create a new code",
                    style = MaterialTheme.typography.labelMedium, textAlign = TextAlign.Center)
                Text("Scan with the Namma Agent app on the other device, or type the code there.",
                    style = MaterialTheme.typography.bodySmall, textAlign = TextAlign.Center, modifier = Modifier.padding(top = 6.dp))
            }
        },
        confirmButton = { TextButton(onClick = onDismiss, modifier = Modifier.heightIn(min = TouchTarget)) { Text("Done") } },
    )
}

// ── Servers ─────────────────────────────────────────────────────────────────

@Composable
fun ServersScreen(nav: Nav) {
    val app = LocalApp.current
    val scope = rememberCoroutineScope()
    val servers by app.servers.collectAsState(initial = emptyList())
    val link by app.link.collectAsState()
    val switching by app.switching.collectAsState()
    var renaming by remember { mutableStateOf<ServerProfile?>(null) }
    var forgetting by remember { mutableStateOf<ServerProfile?>(null) }
    var adding by remember { mutableStateOf(false) }
    if (adding) {
        ConnectScreen(prefill = null, canCancel = true, onDone = { adding = false })
        return
    }
    SubScreen("Servers", nav) {
        LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
            item {
                Text("Link this phone to several agents — your desktop at home, a server on Oracle Cloud — and switch between them.",
                    style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(20.dp))
            }
            items(servers, key = { it.id }) { s ->
                // The tapped agent shows as chosen at once, while its settings load.
                val active = s.id == (switching ?: link?.profile?.id)
                // The name never changes while you switch: the state shows beside it and fades.
                val status = when { s.id == switching -> 1; active -> 2; else -> 0 }
                ListRow(
                    s.displayName,
                    if (s.isDevice) "Runs on this phone: no computer or server needed"
                    else (listOf(s.url) + s.altUrls.map { "also $it" }).joinToString("\n"),
                    leading = { RadioButton(active, onClick = { app.switchTo(s.id) }, modifier = Modifier.semantics { contentDescription = "Use ${s.displayName}" }) },
                    onClick = { app.switchTo(s.id) },
                    trailing = {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Box(Modifier.width(64.dp), contentAlignment = Alignment.CenterEnd) {
                                androidx.compose.animation.AnimatedContent(
                                    targetState = status,
                                    transitionSpec = {
                                        androidx.compose.animation.fadeIn(androidx.compose.animation.core.tween(220, delayMillis = 60)) togetherWith
                                            androidx.compose.animation.fadeOut(androidx.compose.animation.core.tween(160))
                                    },
                                    label = "agentState",
                                ) { st ->
                                    when (st) {
                                        1 -> androidx.compose.material3.CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                                        2 -> Text("Active", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
                                        else -> Spacer(Modifier.size(1.dp))
                                    }
                                }
                            }
                            IconButton(onClick = { renaming = s }) { Icon(T.Pencil, "Rename") }
                            IconButton(onClick = { forgetting = s }) { Icon(T.Trash, "Unlink") }
                        }
                    },
                )
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.5f))
            }
            if (servers.none { it.isDevice }) item {
                ListRow("Run the agent on this phone", "No computer or server needed: it uses your model API key directly", T.DeviceMobile,
                    onClick = { scope.launch { app.useDevice() } }, trailing = { Icon(T.ChevronRight, null) })
            }
            item {
                FilledTonalButton(onClick = { adding = true }, modifier = Modifier.fillMaxWidth().padding(16.dp).heightIn(min = 56.dp)) {
                    Icon(T.Plus, null); Spacer(Modifier.width(8.dp)); Text("Add another agent")
                }
            }
        }
    }
    renaming?.let { s -> TextInputDialog("Rename", "Label", s.displayName, onConfirm = { app.rename(s, it) }, onDismiss = { renaming = null }) }
    forgetting?.let { s ->
        ConfirmDialog("Unlink ${s.displayName}?", "This phone's key is revoked on that agent and removed here.", "Unlink", destructive = true,
            onConfirm = { app.forget(s.id) }, onDismiss = { forgetting = null })
    }
}

// ── Appearance ──────────────────────────────────────────────────────────────

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AppearanceScreen(nav: Nav) {
    val app = LocalApp.current
    val scope = rememberCoroutineScope()
    val theme by app.store.theme.collectAsState(initial = "dynamic")
    val dark by app.store.dark.collectAsState(initial = "system")
    SubScreen("Appearance", nav) {
        LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
            item { SectionLabel("Mode") }
            item {
                SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
                    listOf("system" to "System", "light" to "Light", "dark" to "Dark").forEachIndexed { i, (id, label) ->
                        SegmentedButton(dark == id, { scope.launch { app.store.setDark(id) } }, SegmentedButtonDefaults.itemShape(i, 3),
                            modifier = Modifier.heightIn(min = TouchTarget)) { Text(label) }
                    }
                }
            }
            item { SectionLabel("Theme") }
            items(Palettes, key = { it.id }) { p ->
                Row(Modifier.fillMaxWidth().heightIn(min = 60.dp).selectable(com.namma.agent.ui.theme.normalizeThemeId(theme) == p.id, role = Role.RadioButton) { scope.launch { app.store.setTheme(p.id) } }
                    .padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(com.namma.agent.ui.theme.normalizeThemeId(theme) == p.id, null)
                    Spacer(Modifier.width(14.dp))
                    Box(Modifier.size(28.dp).clip(RoundedCornerShape(8.dp)).background(p.brand))
                    Spacer(Modifier.width(12.dp))
                    Text(p.label, style = MaterialTheme.typography.bodyLarge)
                }
            }
        }
    }
}
