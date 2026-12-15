package com.namma.agent.ui.screens

import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.foundation.clickable
import androidx.compose.runtime.LaunchedEffect
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.namma.agent.LocalApp
import com.namma.agent.data.b
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import com.namma.agent.data.l
import com.namma.agent.data.o
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.data.strings
import com.namma.agent.data.a
import com.namma.agent.ui.Nav
import com.namma.agent.ui.chat.DeskButton
import com.namma.agent.ui.components.ChatBackdrop
import com.namma.agent.ui.components.ConfirmDialog
import com.namma.agent.ui.components.EmptyState
import com.namma.agent.ui.components.ListRow
import com.namma.agent.ui.components.Medallion
import com.namma.agent.ui.components.RowGroup
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.components.T
import com.namma.agent.ui.components.TextInputDialog
import com.namma.agent.ui.rememberActions
import com.namma.agent.ui.rememberLoaded
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

// Screens for the agent running ON this phone (no desktop / VPS behind it).

/** Add a model the phone calls directly: provider → key → model (listed live) → test. */
@Composable
fun DeviceModelSetup(onDone: () -> Unit, onCancel: (() -> Unit)?, firstRun: Boolean = false) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val presets = remember { app.device.settings().objs("presets") }
    var preset by rememberSaveable { mutableStateOf(presets.first().s("id")) }
    val p = presets.first { it.s("id") == preset }
    var baseUrl by rememberSaveable(preset) { mutableStateOf(p.s("base_url")) }
    var key by rememberSaveable { mutableStateOf("") }
    var showKey by remember { mutableStateOf(false) }
    var model by rememberSaveable(preset) { mutableStateOf("") }
    var label by rememberSaveable { mutableStateOf("") }
    var found by remember { mutableStateOf<List<String>>(emptyList()) }
    var busy by remember { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    var modelMenu by remember { mutableStateOf(false) }
    var presetMenu by remember { mutableStateOf(false) }

    fun listModels() {
        busy = "list"; error = null
        scope.launch {
            val r = app.device.let { com.namma.agent.device.DeviceApi(it) }
                .post("/api/device/models/list", jsonOf("type" to p.s("type"), "base_url" to baseUrl, "api_key" to key))
            busy = ""
            if (r.b("ok")) { found = r.a("models").strings(); if (found.isEmpty()) error = "The provider listed no models — type the model's id." ; else modelMenu = true }
            else error = r.s("error")
        }
    }

    fun save() {
        busy = "save"; error = null
        scope.launch {
            val api = com.namma.agent.device.DeviceApi(app.device)
            val r = api.post("/api/device/models", jsonOf("action" to "add", "provider" to p.s("id"), "type" to p.s("type"),
                "base_url" to baseUrl, "model" to model, "label" to label, "api_key" to key))
            if (!r.b("ok")) { busy = ""; error = r.s("error").ifBlank { "Couldn't save." }; return@launch }
            val test = api.post("/api/device/models/test", jsonOf("id" to r.s("id")))
            busy = ""
            if (test.b("ok")) { app.refreshConfig(); onDone() }
            else {
                // Keep it (the key may just be rate-limited) but say what happened.
                error = "Saved, but the test call failed: ${test.s("error")}"
                app.refreshConfig()
            }
        }
    }

    Box(Modifier.fillMaxSize()) {
        if (firstRun) ChatBackdrop(mode = "setup", page = true)
        Column(
            Modifier.fillMaxSize().systemBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 22.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (onCancel != null) IconButton(onClick = onCancel) { Icon(T.ArrowLeft, "Back") } else Spacer(Modifier.size(20.dp))
            if (firstRun) Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { Medallion(72.dp, solid = true) }
            Text(if (firstRun) "Give ${app.device.assistantName()} a brain" else "Add a model", style = MaterialTheme.typography.headlineSmall,
                textAlign = if (firstRun) TextAlign.Center else TextAlign.Start, modifier = Modifier.fillMaxWidth().semantics { heading() })
            Text("The agent on this phone calls the model provider directly with your API key. The key is sealed with this phone's keystore and never leaves it except to the provider.",
                style = MaterialTheme.typography.bodyMedium, color = t.fgMuted)

            ExposedDropdownMenuBox(expanded = presetMenu, onExpandedChange = { presetMenu = it }) {
                OutlinedTextField(p.s("label"), {}, readOnly = true, label = { Text("Provider") },
                    trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(presetMenu) },
                    modifier = Modifier.fillMaxWidth().menuAnchor(MenuAnchorType.PrimaryNotEditable))
                ExposedDropdownMenu(expanded = presetMenu, onDismissRequest = { presetMenu = false }) {
                    presets.forEach { o ->
                        DropdownMenuItem(text = { Text(o.s("label")) }, onClick = { preset = o.s("id"); found = emptyList(); presetMenu = false })
                    }
                }
            }
            if (p.s("id") == "custom" || p.s("base_url").isBlank()) {
                OutlinedTextField(baseUrl, { baseUrl = it.trim() }, label = { Text("Base URL (OpenAI-compatible)") },
                    placeholder = { Text("https://my-server.example.com/v1") }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri), modifier = Modifier.fillMaxWidth())
            }
            com.namma.agent.ui.components.SecureField(key, { key = it.trim() }, label = if (p.b("needs_key")) "API key" else "API key (if it needs one)",
                supporting = "Sealed with this phone's Keystore. It never goes into a chat.", modifier = Modifier.fillMaxWidth())
            if (p.s("key_url").isNotBlank()) TextButton(onClick = {
                runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(p.s("key_url")))) }
            }) { Text("Get a key ↗") }

            Box {
                OutlinedTextField(model, { model = it.trim() }, label = { Text("Model") }, singleLine = true,
                    placeholder = { Text("Tap the list to see this key's models") },
                    trailingIcon = {
                        if (busy == "list") CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        else IconButton(onClick = { listModels() }, enabled = baseUrl.isNotBlank() && (key.isNotBlank() || !p.b("needs_key"))) {
                            Icon(T.ListDetails, "List this provider's models")
                        }
                    },
                    modifier = Modifier.fillMaxWidth())
                androidx.compose.material3.DropdownMenu(modelMenu, { modelMenu = false }, modifier = Modifier.heightIn(max = 360.dp)) {
                    found.forEach { id -> DropdownMenuItem(text = { Text(id) }, onClick = { model = id; modelMenu = false }) }
                }
            }
            OutlinedTextField(label, { label = it.take(40) }, label = { Text("Name (optional)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
            error?.let { Text(it, color = t.danger, style = MaterialTheme.typography.bodyMedium) }
            DeskButton(if (busy == "save") "Saving and testing…" else "Save and test", icon = T.Check,
                enabled = busy.isEmpty() && model.isNotBlank() && baseUrl.isNotBlank() && (key.isNotBlank() || !p.b("needs_key")),
                modifier = Modifier.fillMaxWidth()) { save() }
            if (error?.startsWith("Saved") == true) TextButton(onClick = onDone, modifier = Modifier.fillMaxWidth()) { Text("Continue anyway") }
            if (firstRun && onCancel == null) TextButton(onClick = onDone, modifier = Modifier.fillMaxWidth()) { Text("Later") }
            Spacer(Modifier.size(24.dp))
        }
    }
}

@Composable
fun DeviceModelSettings(nav: Nav) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val actions = rememberActions()
    val data = rememberLoaded { it.get("/api/device/settings") }
    var adding by remember { mutableStateOf(false) }
    var removing by remember { mutableStateOf<JsonObject?>(null) }
    var changing by remember { mutableStateOf<JsonObject?>(null) }
    if (adding) { DeviceModelSetup(onDone = { adding = false; data.reload() }, onCancel = { adding = false }); return }
    SubScreen("Model", nav, subtitle = "On this phone") {
        Body(data) { s ->
            val active = s.s("active_model")
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item { Hint("Models the agent on this phone can call. New chats use the default; switch any chat from the composer.") }
                item {
                    RowGroup {
                        val models = s.objs("models")
                        if (models.isEmpty()) ListRow("No model yet", "Add one to start chatting", T.Cpu)
                        models.forEach { m ->
                            Row(Modifier.fillMaxWidth().heightIn(min = 60.dp).selectable(m.s("id") == active, role = Role.RadioButton) {
                                actions.run("Default model updated", after = { data.reload(); app.refreshConfig() }) {
                                    it.post("/api/device/models", jsonOf("action" to "activate", "id" to m.s("id")))
                                }
                            }.padding(horizontal = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                                RadioButton(m.s("id") == active, null)
                                Spacer(Modifier.width(10.dp))
                                Column(Modifier.weight(1f)) {
                                    Text(m.s("label").ifBlank { m.s("model") }, style = MaterialTheme.typography.bodyLarge)
                                    Text(listOf(m.s("provider"), m.s("model"), if (m.b("key_set")) "key sealed" else "no key").filter { it.isNotBlank() }
                                        .joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                                }
                                IconButton(onClick = { changing = m }) { Icon(T.Refresh, "Change the model of ${m.s("label").ifBlank { m.s("model") }}", tint = t.fgMuted) }
                                IconButton(onClick = { removing = m }) { Icon(T.Trash, "Remove ${m.s("label").ifBlank { m.s("model") }}", tint = t.fgSubtle) }
                            }
                        }
                    }
                }
                item { DeskButton("Add a model", icon = T.Plus, modifier = Modifier.fillMaxWidth().padding(16.dp)) { adding = true } }
            }
        }
    }
    changing?.let { m -> ChangeModelSheet(m, onDone = { changing = null; data.reload(); app.refreshConfig() }) }
    removing?.let { m ->
        ConfirmDialog("Remove ${m.s("label").ifBlank { m.s("model") }}?", "Its key is deleted from this phone.", "Remove", destructive = true,
            onConfirm = { actions.run("Removed", after = { data.reload(); app.refreshConfig() }) { it.post("/api/device/models", jsonOf("action" to "remove", "id" to m.s("id"))) } },
            onDismiss = { removing = null })
    }
}

private val GROUP_LABELS = linkedMapOf(
    "device" to "This phone", "web" to "Web", "files" to "Files (private workspace)", "apps" to "Apps (you confirm in the app)",
    "reminders" to "Notifications & reminders", "automations" to "Routines & watchers", "memory" to "Memory", "planning" to "Planning", "agents" to "Sub-agents",
    "platform" to "Phone controls (sound, photos, apps)", "notifications" to "Reading notifications (apps you allowed)",
    "health" to "Steps and sleep (Health Connect)", "location" to "Location, place reminders and movement",
)

@Composable
fun DeviceToolsSettings(nav: Nav) {
    val actions = rememberActions()
    val t = NammaTheme.tokens
    val data = rememberLoaded { it.get("/api/device/settings") }
    SubScreen("Phone tools", nav, subtitle = "What the agent can do on this phone") {
        Body(data) { s ->
            val tools = s.objs("tools")
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item {
                    Hint("Different from the desktop: no shell and no access to the whole file system. Messages, calls and events open the right app with the details filled in — you tap Send or Save there. Tools marked “asks first” wait for your OK.")
                }
                GROUP_LABELS.forEach { (group, title) ->
                    val inGroup = tools.filter { it.s("group") == group }
                    if (inGroup.isNotEmpty()) {
                        item(key = "g-$group") { SectionLabel(title) }
                        item(key = "r-$group") {
                            RowGroup {
                                inGroup.forEachIndexed { i, tool ->
                                    ToggleRow(tool.s("name").replace('_', ' ').replaceFirstChar { it.uppercase() } + if (tool.b("destructive")) " · asks first" else "",
                                        tool.b("enabled"), sub = tool.s("description")) { on ->
                                        actions.run(after = { data.reload() }) { it.post("/api/device/settings", jsonOf("tool" to jsonOf("name" to tool.s("name"), "enabled" to on))) }
                                    }
                                    if (i < inGroup.lastIndex) HorizontalDivider(Modifier.padding(start = 16.dp), color = t.borderSoft)
                                }
                            }
                        }
                    }
                }
                item {
                    Text("Workspace: ${s.s("workspace")}", style = MaterialTheme.typography.bodySmall, color = t.fgSubtle,
                        modifier = Modifier.padding(20.dp))
                }
            }
        }
    }
}

@Composable
fun DeviceBehaviorSettings(nav: Nav) {
    val app = LocalApp.current
    val actions = rememberActions()
    val data = rememberLoaded { it.get("/api/device/settings") }
    var renaming by remember { mutableStateOf(false) }
    SubScreen("Behavior", nav, subtitle = "On this phone") {
        Body(data) { s ->
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item { SectionLabel("Assistant") }
                item {
                    RowGroup {
                        ListRow("Name", s.s("assistant_name"), T.UserCircle, onClick = { renaming = true }, trailing = { Icon(T.Pencil, "Rename") })
                    }
                }
                item { SectionLabel("Conversation") }
                item {
                    RowGroup {
                        ChoiceRow("Default mode", listOf("agent" to "Agent", "chat" to "Chat"), s.s("default_mode").ifBlank { "agent" },
                            sub = "Agent uses the phone tools; Chat just talks.") { m ->
                            actions.run(after = { data.reload(); app.refreshConfig() }) { it.post("/api/device/settings", jsonOf("default_mode" to m)) }
                        }
                        ToggleRow("Auto mode", s.b("auto_approve"), sub = "Run tools marked “asks first” (delete a file, read the clipboard, save to Downloads) without asking.") { on ->
                            actions.run(after = { data.reload() }) { it.post("/api/device/settings", jsonOf("auto_approve" to on)) }
                        }
                        NumberRow("Tool step limit", s.i("step_limit").toDouble(),
                            "Tool rounds per turn. 0 = default (${s.i("default_step_limit")}), up to 100.") { n ->
                            actions.run(after = { data.reload() }) { it.post("/api/device/settings", jsonOf("step_limit" to n.toLong())) }
                        }
                        NumberRow("Sub-agent step limit", s.i("sub_step_limit").toDouble(),
                            "Tool rounds per sub-agent. 0 = default (${s.i("default_sub_step_limit")}), up to 100.") { n ->
                            actions.run(after = { data.reload() }) { it.post("/api/device/settings", jsonOf("sub_step_limit" to n.toLong())) }
                        }
                    }
                }
            }
        }
    }
    if (renaming) TextInputDialog("Assistant name", "Name", data.value?.s("assistant_name").orEmpty(),
        onConfirm = { n -> actions.run(after = { data.reload(); app.refreshConfig() }) { it.post("/api/device/settings", jsonOf("assistant_name" to n)) } },
        onDismiss = { renaming = false })
}

/** Memory on this phone: the facts the agent keeps about you (remember / recall). */
@Composable
fun DeviceMemoryScreen(nav: Nav) {
    val t = NammaTheme.tokens
    var tab by rememberSaveable { mutableStateOf("facts") }
    Column(Modifier.fillMaxSize().statusBarsPadding()) {
        com.namma.agent.ui.components.ScreenTitle("Memory", "What the agent on this phone remembers about you")
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf("facts" to "Facts & notes", "core" to "Core memory", "docs" to "Documents").forEach { (id, label) ->
                androidx.compose.material3.FilterChip(selected = tab == id, onClick = { tab = id }, label = { Text(label) })
            }
        }
        Box(Modifier.weight(1f)) {
            when (tab) {
                "core" -> DeviceCoreMemory()
                "docs" -> DeviceDocuments()
                else -> DeviceFacts()
            }
        }
    }
}

@Composable
private fun DeviceFacts() {
    val t = NammaTheme.tokens
    val actions = rememberActions()
    var query by rememberSaveable { mutableStateOf("") }
    val data = rememberLoaded(query) { it.get("/api/memory/facts?q=" + Uri.encode(query)).objs("facts") }
    var adding by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf<JsonObject?>(null) }
    Column(Modifier.fillMaxSize()) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(end = 8.dp)) {
            OutlinedTextField(query, { query = it }, singleLine = true, placeholder = { Text("Search memory") }, leadingIcon = { Icon(T.Search, null) },
                shape = RoundedCornerShape(12.dp), modifier = Modifier.weight(1f).padding(horizontal = 16.dp, vertical = 8.dp))
            IconButton(onClick = { adding = true }) { Icon(T.Plus, "Remember something") }
        }
        Box(Modifier.weight(1f)) {
            Body(data) { facts ->
                if (facts.isEmpty()) EmptyState(T.Brain, if (query.isBlank()) "Nothing remembered yet" else "No match",
                    "Tell the agent things like “remember I'm vegetarian”, or add a fact with +.")
                else LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 140.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    items(facts, key = { it.l("id") }) { f ->
                        Surface(shape = RoundedCornerShape(12.dp), color = t.surface.copy(alpha = 0.92f), border = BorderStroke(1.dp, t.border)) {
                            Row(Modifier.fillMaxWidth().padding(start = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f).padding(vertical = 12.dp)) {
                                    if (f.s("title").isNotBlank()) Text(f.s("title"), style = MaterialTheme.typography.titleSmall)
                                    Text(f.s("content"), style = MaterialTheme.typography.bodyLarge, maxLines = 6)
                                    if (f.s("kind") == "note") Text("Note", style = MaterialTheme.typography.labelSmall, color = t.fgMuted)
                                }
                                IconButton(onClick = { deleting = f }) { Icon(T.Trash, "Forget this", tint = t.fgSubtle) }
                            }
                        }
                    }
                }
            }
        }
    }
    if (adding) TextInputDialog("Remember", "A fact about you", "", onConfirm = { text ->
        actions.run("Remembered", after = { data.reload() }) {
            val r = it.post("/api/memory/facts", jsonOf("content" to text))
            if (!r.b("ok")) throw IllegalStateException(r.s("error"))
        }
    }, onDismiss = { adding = false })
    deleting?.let { f ->
        ConfirmDialog("Forget this?", f.s("content"), "Forget", destructive = true,
            onConfirm = { actions.run(after = { data.reload() }) { it.delete("/api/memory/facts/${f.l("id")}") } }, onDismiss = { deleting = null })
    }
}

@Composable
private fun DeviceCoreMemory() {
    val t = NammaTheme.tokens
    val actions = rememberActions()
    val core = rememberLoaded { it.get("/api/memory/core") }
    var adding by remember { mutableStateOf<String?>(null) }
    Body(core) { c ->
        LazyColumn(contentPadding = PaddingValues(bottom = 140.dp)) {
            item { Text("Always in the agent's mind. Keep it short: the blocks have a size limit.", style = MaterialTheme.typography.bodySmall,
                color = t.fgMuted, modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp)) }
            listOf("user" to "About you", "agent" to "How it works with you").forEach { (block, label) ->
                val b = c.o(block)
                item(key = "h-$block") {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        SectionLabel("$label · ${b.i("pct")}% full", Modifier.weight(1f))
                        IconButton(onClick = { adding = block }) { Icon(T.Plus, "Add to $label") }
                    }
                }
                val entries = b.objs("entries")
                if (entries.isEmpty()) item(key = "e-$block") { Text("Empty.", modifier = Modifier.padding(horizontal = 20.dp), color = t.fgMuted) }
                items(entries, key = { "c-$block-" + it.l("id") }) { e ->
                    ListRow(e.s("text"), null, trailing = {
                        IconButton(onClick = { actions.run(after = { core.reload() }) { it.post("/api/memory/core", jsonOf("block" to block, "action" to "remove", "entry_id" to e.l("id"))) } }) {
                            Icon(T.Trash, "Remove")
                        }
                    })
                }
            }
        }
    }
    adding?.let { block ->
        TextInputDialog("Add to core memory", "Fact", "", onConfirm = { text ->
            actions.run("Saved", after = { core.reload() }) {
                val r = it.post("/api/memory/core", jsonOf("block" to block, "action" to "add", "text" to text))
                if (!r.b("ok")) throw IllegalStateException(r.s("error"))
            }
        }, onDismiss = { adding = null })
    }
}

@Composable
private fun DeviceDocuments() {
    val t = NammaTheme.tokens
    val actions = rememberActions()
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val data = rememberLoaded { it.get("/api/documents").objs("documents") }
    var deleting by remember { mutableStateOf<JsonObject?>(null) }
    val pick = androidx.activity.compose.rememberLauncherForActivityResult(androidx.activity.result.contract.ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        actions.run("Added", after = { data.reload() }) { api ->
            val cr = ctx.contentResolver
            val name = cr.query(uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c -> if (c.moveToFirst()) c.getString(0) else null } ?: "document"
            val text = cr.openInputStream(uri)?.use { it.readBytes().take(4_000_000).toByteArray().toString(Charsets.UTF_8) }.orEmpty()
            val r = api.post("/api/documents", jsonOf("name" to name, "text" to text, "mime" to (cr.getType(uri) ?: "")))
            if (!r.b("ok")) throw IllegalStateException(r.s("error"))
            if (r.b("quarantined")) actions.say("It looks like it carries instructions for an AI, so it stays out of search until you trust it.")
        }
    }
    Column(Modifier.fillMaxSize()) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(horizontal = 20.dp)) {
            Text("Text, Markdown and HTML files the agent can search (docs_search).", style = MaterialTheme.typography.bodySmall, color = t.fgMuted, modifier = Modifier.weight(1f))
            IconButton(onClick = { pick.launch(arrayOf("text/*")) }) { Icon(T.FileUpload, "Add a document") }
        }
        Body(data) { docs ->
            if (docs.isEmpty()) EmptyState(T.FileText, "No documents", "Add a text, Markdown or HTML file with the upload button.")
            else LazyColumn(contentPadding = PaddingValues(bottom = 140.dp)) {
                items(docs, key = { it.l("id") }) { d ->
                    ListRow(d.s("name"), if (d.b("quarantined")) "Held back: it looks like it carries instructions for an AI. Tap to trust it."
                        else "${d.i("chunks")} passages · ${d.i("chars") / 1000}k characters", T.FileText,
                        onClick = if (d.b("quarantined")) ({ actions.run("Trusted", after = { data.reload() }) { it.post("/api/documents/${d.l("id")}/trust") } }) else null,
                        trailing = { IconButton(onClick = { deleting = d }) { Icon(T.Trash, "Delete ${d.s("name")}", tint = t.fgSubtle) } }, maxSubtitleLines = 3)
                }
            }
        }
    }
    deleting?.let { d ->
        ConfirmDialog("Delete ${d.s("name")}?", "It's removed from the phone's documents.", "Delete", destructive = true,
            onConfirm = { actions.run(after = { data.reload() }) { it.delete("/api/documents/${d.l("id")}") }; deleting = null }, onDismiss = { deleting = null })
    }
}



/**
 * Settings → Model → change (2026-12-15): another model from the same provider, keeping
 * the sealed key. The list comes from the provider with that key; the new model gets a
 * test call before the sheet closes, so a retired or tool-less model shows up here.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ChangeModelSheet(m: JsonObject, onDone: () -> Unit) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val scope = rememberCoroutineScope()
    var models by remember { mutableStateOf<List<String>?>(null) }
    var query by remember { mutableStateOf("") }
    var status by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    LaunchedEffect(m.s("id")) {
        val r = runCatching { app.link.value?.api?.post("/api/device/models/list", jsonOf("id" to m.s("id"))) }.getOrNull()
        models = r?.a("models")?.map { (it as kotlinx.serialization.json.JsonPrimitive).content }.orEmpty()
        if (r?.b("ok") != true) status = r?.s("error")?.ifBlank { null } ?: "Couldn't reach the provider."
    }
    ModalBottomSheet(onDismissRequest = { if (!busy) onDone() }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = t.bg) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 20.dp).imePadding(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("Change model", style = MaterialTheme.typography.headlineSmall)
            Text("${m.s("provider")} · now ${m.s("model")}. The saved key is kept.", style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
            OutlinedTextField(query, { query = it }, singleLine = true, placeholder = { Text("Search models") },
                leadingIcon = { Icon(T.Search, null) }, shape = RoundedCornerShape(14.dp), modifier = Modifier.fillMaxWidth())
            if (status.isNotBlank()) Text(status, style = MaterialTheme.typography.bodyMedium, color = if (status.startsWith("✓")) t.success else t.danger)
            val list = models
            if (list == null) Row(Modifier.fillMaxWidth().padding(24.dp), horizontalArrangement = Arrangement.Center) { CircularProgressIndicator() }
            else LazyColumn(Modifier.fillMaxWidth().heightIn(max = 420.dp)) {
                val shown = list.filter { query.isBlank() || it.contains(query.trim(), ignoreCase = true) }
                if (shown.isEmpty()) item { Text("No models match.", color = t.fgSubtle, modifier = Modifier.padding(12.dp)) }
                items(shown, key = { it }) { id ->
                    val current = id == m.s("model")
                    Row(Modifier.fillMaxWidth().heightIn(min = 52.dp).clickable(enabled = !busy && !current) {
                        busy = true; status = "Trying $id…"
                        scope.launch {
                            val api = app.link.value?.api
                            try {
                                val r = api?.post("/api/device/models", jsonOf("action" to "change", "id" to m.s("id"), "model" to id))
                                if (r?.b("ok") != true) { status = r?.s("error") ?: "Couldn't change it."; return@launch }
                                val test = api.post("/api/device/models/test", jsonOf("id" to m.s("id")))
                                if (test.b("ok")) { status = "✓ $id answered"; kotlinx.coroutines.delay(700); onDone() }
                                else status = "Changed, but the test call failed: " + test.s("error").take(200)
                            } catch (e: Exception) { status = e.message ?: "Couldn't change it." } finally { busy = false }
                        }
                    }.padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(id, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.weight(1f), color = if (current) t.fgSubtle else t.fg)
                        if (current) Text("now", style = MaterialTheme.typography.labelMedium, color = t.fgSubtle)
                    }
                }
            }
        }
    }
}
