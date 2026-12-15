package com.namma.agent.ui.screens

import androidx.compose.ui.platform.testTag
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.border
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
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.sp
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.namma.agent.BuildConfig
import com.namma.agent.LocalApp
import com.namma.agent.data.Api
import com.namma.agent.data.LinkState
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.friendly
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.obj
import com.namma.agent.data.objs
import com.namma.agent.data.parseTime
import com.namma.agent.data.relativeTime
import com.namma.agent.data.s
import com.namma.agent.data.strings
import com.namma.agent.ui.Nav
import com.namma.agent.ui.chat.DeskButton
import com.namma.agent.ui.components.ConfirmDialog
import com.namma.agent.ui.components.EmptyState
import com.namma.agent.ui.components.ListRow
import com.namma.agent.ui.components.Medallion
import com.namma.agent.ui.components.OnlineGreen
import com.namma.agent.ui.components.RowGroup
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.components.StatusDot
import com.namma.agent.ui.components.T
import com.namma.agent.ui.components.TouchTarget
import com.namma.agent.ui.rememberActions
import com.namma.agent.ui.rememberLoaded
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

// ── The hub: the desktop Settings sections, grouped the same way ─────────────

private data class Section(val id: String, val label: String, val hint: String, val icon: @Composable () -> ImageVector)

private val GROUPS: List<Pair<String, List<Section>>> = listOf(
    "General" to listOf(
        Section("behavior", "Behavior", "Mode, auto mode, limits, browser") { T.AdjustmentsHorizontal },
        Section("persona", "Persona", "Who your agent is, and the specialists") { T.UserCircle },
        Section("appearance", "Appearance", "Theme and dark mode") { T.Palette },
        Section("voice", "Voice", "Read-aloud voice, speed and languages") { T.Volume },
        Section("notifications", "Notifications", "Messages from your agent on this phone") { T.Bell },
        Section("assistant", "Assistant", "Default assistant, Quick Settings tile, widget, bubble") { T.Sparkles },
        Section("phone", "This phone", "What your agent can do on this phone") { T.DeviceMobile },
    ),
    "Intelligence" to listOf(
        Section("model", "Model", "Providers, API keys and your models") { T.Cpu },
    ),
    "Capabilities" to listOf(
        Section("skills", "Skills", "Procedures it has learned") { T.Sparkles },
        Section("toolsets", "Toolsets", "Turn groups of tools on or off") { T.Tool },
        Section("connectors", "Connectors", "Google, Microsoft, GitHub, Notion… signed in once") { T.Link },
        Section("mcp", "MCP", "Tool servers, from the catalogue") { T.Plug },
        Section("routines", "Routines & watchers", "Scheduled runs and event triggers") { T.CalendarRepeat },
        Section("packs", "Packs", "Shareable bundles of skills and tools") { T.Package },
    ),
    "Channels" to listOf(
        Section("messaging", "Messaging", "Telegram, WhatsApp, Discord, Slack, Signal") { T.Messages },
        Section("devices", "Devices", "Phones and computers with access") { T.Devices },
        Section("servers", "Servers", "The agents this phone is linked to") { T.Server },
    ),
    "System" to listOf(
        Section("memory", "Memory", "Recall, consolidation, approvals") { T.Brain },
        Section("security", "Security", "Trust, sandbox and the secrets vault") { T.ShieldCheck },
        Section("rules", "Rules", "What runs, what asks, what's never done") { T.ListCheck },
        Section("vault", "Vault", "Logins and cards the agent uses without seeing") { T.Lock },
        Section("checkpoints", "Checkpoints", "Undo file changes the agent made") { T.History },
        Section("learning", "Learning", "Self-review and Learning Room nudges") { T.ChartLine },
        Section("status", "Status", "What's running in the background") { T.Activity },
        Section("about", "About", "Versions") { T.InfoCircle },
    ),
)

/** On-device mode: the phone's own settings (the rest belong to a desktop/server agent). */
private val DEVICE_GROUPS: List<Pair<String, List<Section>>> = listOf(
    "On this phone" to listOf(
        Section("model", "Model", "The provider and API key the phone calls") { T.Cpu },
        Section("tools", "Phone tools", "What the agent can do here, and what asks first") { T.Tool },
        Section("phone", "This phone", "Sound, photos, apps and the notifications it may read") { T.DeviceMobile },
        Section("connectors", "Connectors", "Google, Microsoft 365, Todoist, Spotify and more, signed in on this phone") { T.Link },
        Section("mcp", "MCP servers", "Remote tool servers, signed in on this phone") { T.Plug },
        Section("vault", "Vault", "Logins and one-time codes, sealed on this phone") { T.Lock },
        Section("rules", "Rules", "What runs, what asks, what's never done, and why") { T.ListCheck },
        Section("routines", "Routines & watchers", "Scheduled runs, event triggers and their history, on this phone") { T.CalendarRepeat },
        Section("proactivity", "Proactivity", "Brief, quiet hours, message budget, follow-ups and bills") { T.Bell },
        Section("memory", "Memory", "Recall, approvals for facts the agent saves") { T.Brain },
        Section("skills", "Skills", "Procedures the agent saved; turn drafts on here") { T.Bolt },
        Section("persona", "Persona", "Who the assistant is on this phone") { T.UserCircle },
        Section("integrations", "Integrations", "Home Assistant and Telegram, set up on this phone") { T.Home },
        Section("behavior", "Behavior", "Name, default mode, auto mode") { T.AdjustmentsHorizontal },
        Section("voice", "Voice", "Read-aloud voice, speed and languages") { T.Volume },
        Section("appearance", "Appearance", "Theme and dark mode") { T.Palette },
        Section("assistant", "Assistant", "Default assistant, Quick Settings tile, widget, bubble") { T.Sparkles },
    ),
    "Agents" to listOf(
        Section("servers", "Agents", "This phone, your computer, your server: switch any time") { T.Server },
    ),
    "System" to listOf(
        Section("about", "About", "Versions") { T.InfoCircle },
    ),
)

@Composable
fun SettingsHub(nav: Nav, sheet: Boolean = false) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val link by app.link.collectAsState()
    val groups = if (link?.isDevice == true) DEVICE_GROUPS else GROUPS
    val config by app.config.collectAsState()
    val state = link?.socket?.state?.collectAsState()?.value ?: LinkState.Offline
    var query by rememberSaveable { mutableStateOf("") }
    LazyColumn(Modifier.fillMaxSize().then(if (sheet) Modifier else Modifier.statusBarsPadding())
        .testTag("settings-list"), contentPadding = PaddingValues(bottom = 140.dp)) {
        if (!sheet) item {
            Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 16.dp, bottom = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text("Settings", style = MaterialTheme.typography.headlineMedium, modifier = Modifier.weight(1f))
            }
        }
        item {
            if (t.ember) {
                // A search pill, like the rest of Ember.
                Row(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 6.dp).heightIn(min = 52.dp).clip(RoundedCornerShape(50))
                    .border(1.dp, t.border, RoundedCornerShape(50)).padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(T.Search, null, Modifier.size(20.dp), tint = t.fgMuted)
                    Spacer(Modifier.width(12.dp))
                    Box(Modifier.weight(1f)) {
                        if (query.isEmpty()) Text("Search settings", style = MaterialTheme.typography.bodyLarge, color = t.fgSubtle)
                        androidx.compose.foundation.text.BasicTextField(query, { query = it }, singleLine = true,
                            textStyle = MaterialTheme.typography.bodyLarge.copy(color = t.fg), cursorBrush = androidx.compose.ui.graphics.SolidColor(t.fg),
                            modifier = Modifier.fillMaxWidth().semantics { contentDescription = "Search settings" })
                    }
                }
            }
        }
        if (t.ember) {
            item { SectionLabel("You") }
            item { com.namma.agent.ui.OwnerRow() }
            item { SectionLabel("Your agent") }
        }
        item {
            Surface(onClick = { nav.settings("servers") }, shape = RoundedCornerShape(if (t.ember) 22.dp else 16.dp), color = if (t.ember) t.surface else t.surface.copy(alpha = 0.92f),
                border = if (t.ember) null else BorderStroke(1.dp, t.border), modifier = Modifier.fillMaxWidth().padding(horizontal = if (t.ember) 14.dp else 16.dp)) {
                Row(Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                    if (t.ember) com.namma.agent.ui.components.NammaOrb(44.dp) else Medallion(44.dp, glow = false)
                    Spacer(Modifier.width(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(app.assistantName, style = MaterialTheme.typography.titleLarge)
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            StatusDot(if (state == LinkState.Online) OnlineGreen else t.fgSubtle)
                            Spacer(Modifier.width(6.dp))
                            Text(listOfNotNull(link?.profile?.host, config?.s("model")?.ifBlank { null }).joinToString(" · "),
                                style = MaterialTheme.typography.labelMedium, color = t.fgMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    Icon(T.ChevronRight, "Servers", tint = t.fgSubtle)
                }
            }
        }
        if (!t.ember) item {
            OutlinedTextField(query, { query = it }, singleLine = true, placeholder = { Text("Search settings") },
                leadingIcon = { Icon(T.Search, null) }, shape = RoundedCornerShape(12.dp),
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp))
        }
        groups.forEach { (group, sections) ->
            val q = query.trim().lowercase()
            val shown = if (q.isEmpty()) sections else sections.filter { "${it.label} ${it.hint} $group".lowercase().contains(q) }
            if (shown.isNotEmpty()) {
                item(key = "g-$group") { SectionLabel(group) }
                item(key = "s-$group") {
                    RowGroup {
                        shown.forEachIndexed { idx, sct ->
                            ListRow(sct.label, sct.hint, sct.icon(), onClick = { nav.settings(sct.id) },
                                trailing = { Icon(T.ChevronRight, null, tint = t.fgSubtle) })
                            if (idx < shown.lastIndex) {
                                if (t.ember) com.namma.agent.ui.components.GapDivider()
                                else HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun SettingsSection(section: String, nav: Nav) {
    val app = LocalApp.current
    // Agents is the same screen either way: switching agents from it must never rebuild it.
    if (section == "servers") { ServersScreen(nav); return }
    // "connectors:<id>": Connectors, with that connector's sign-in already open.
    if (section.startsWith("connectors:")) { ConnectorsSettings(nav, focus = android.net.Uri.decode(section.substringAfter(":"))); return }
    if (app.link.value?.isDevice == true) {
        when (section) {
            "model" -> DeviceModelSettings(nav)
            "tools", "toolsets" -> DeviceToolsSettings(nav)
            "connectors" -> ConnectorsSettings(nav)
            "mcp" -> McpSettings(nav)
            "vault" -> VaultSettings(nav)
            "rules" -> RulesSettings(nav)
            "routines" -> AutomationsScreen(nav)
            "proactivity" -> ProactivitySettings(nav)
            "memory" -> MemorySettings(nav)
            "skills" -> SkillsScreen(nav)
            "persona" -> SubScreen("Persona", nav) { AgentsScreen(nav, embedded = true) }
            "integrations" -> IntegrationsSettings(nav)
            "behavior" -> DeviceBehaviorSettings(nav)
            "appearance" -> AppearanceScreen(nav)
            "voice" -> VoiceSettings(nav)
            "servers" -> ServersScreen(nav)
            "assistant" -> AssistantSettings(nav)
            "phone" -> PhoneSettings(nav)
            "about" -> AboutSettings(nav)
            else -> SubScreen("Settings", nav) {
                EmptyState(T.Server, "Not on the phone", "This setting belongs to an agent on your computer or server. Switch to it in Settings, Agents.")
            }
        }
        return
    }
    when (section) {
        "behavior" -> BehaviorSettings(nav)
        "persona" -> SubScreen("Persona", nav) { AgentsScreen(nav, embedded = true) }
        "appearance" -> AppearanceScreen(nav)
        "voice" -> VoiceSettings(nav)
        "notifications" -> NotificationSettings(nav)
        "assistant" -> AssistantSettings(nav)
        "phone" -> PhoneSettings(nav)
        "model" -> ModelSettings(nav)
        "skills" -> SkillsScreen(nav)
        "toolsets" -> ToolsScreen(nav)
        "mcp" -> McpSettings(nav)
        "routines" -> AutomationsScreen(nav)
        "packs" -> PacksSettings(nav)
        "messaging" -> MessagingSettings(nav)
        "devices" -> DevicesScreen(nav)
        "servers" -> ServersScreen(nav)
        "memory" -> MemorySettings(nav)
        "security" -> SecuritySettings(nav)
        "rules" -> RulesSettings(nav)
        "vault" -> VaultSettings(nav)
        "connectors" -> ConnectorsSettings(nav)
        "checkpoints" -> CheckpointsSettings(nav)
        "learning" -> LearningSettings(nav)
        "status" -> StatusSettings(nav)
        "about" -> AboutSettings(nav)
        else -> SubScreen("Settings", nav) { EmptyState(T.Settings, "Not found", "That settings page doesn't exist.") }
    }
}

// ── form building blocks (the desktop's Field / Toggle / Select) ────────────

private fun JsonObject.path(p: String): JsonElement? {
    var cur: JsonElement? = this
    for (k in p.split('.')) cur = (cur as? JsonObject)?.get(k) ?: return null
    return cur
}

private fun JsonObject.pBool(p: String, d: Boolean) = (path(p) as? JsonPrimitive)?.content?.toBooleanStrictOrNull() ?: d
private fun JsonObject.pNum(p: String, d: Double) = (path(p) as? JsonPrimitive)?.content?.toDoubleOrNull() ?: d
private fun JsonObject.pStr(p: String, d: String) = (path(p) as? JsonPrimitive)?.content ?: d

private fun nested(path: String, value: Any?): JsonObject {
    val keys = path.split('.')
    var cur: Any? = value
    for (k in keys.reversed()) cur = mapOf(k to cur)
    return jsonOf(*((cur as Map<*, *>).entries.map { it.key.toString() to it.value }.toTypedArray()))
}

@Composable
internal fun ToggleRow(label: String, checked: Boolean, sub: String? = null, onChange: (Boolean) -> Unit) {
    val t = NammaTheme.tokens
    Row(
        Modifier.fillMaxWidth().heightIn(min = 56.dp).toggleable(checked, role = Role.Switch, onValueChange = onChange).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(label, style = MaterialTheme.typography.bodyLarge)
            if (!sub.isNullOrBlank()) Text(sub, style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
        }
        Spacer(Modifier.width(12.dp))
        Switch(checked = checked, onCheckedChange = null)
    }
}

@Composable
internal fun NumberRow(label: String, value: Double, sub: String? = null, decimals: Boolean = false, onCommit: (Double) -> Unit) {
    val t = NammaTheme.tokens
    var text by remember(value) { mutableStateOf(if (decimals) value.toString() else value.toLong().toString()) }
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp)) {
        OutlinedTextField(
            value = text, onValueChange = { text = it.filter { c -> c.isDigit() || c == '.' } }, singleLine = true,
            label = { Text(label) }, supportingText = sub?.let { { Text(it, color = t.fgMuted) } },
            keyboardOptions = KeyboardOptions(keyboardType = if (decimals) KeyboardType.Decimal else KeyboardType.Number),
            trailingIcon = {
                val v = text.toDoubleOrNull()
                if (v != null && v != value) IconButton(onClick = { onCommit(v) }) { Icon(T.Check, "Save $label", tint = t.accent) }
            },
            modifier = Modifier.fillMaxWidth(),
        )
    }
}

/**
 * A setting picked from a list: the current value sits on the row as a pill;
 * tapping opens a sheet of choices. Short values (times, counts) are a grid
 * of chips, longer ones a list; the current one is filled in ink.
 */
@Composable
internal fun ChoiceRow(label: String, options: List<Pair<String, String>>, selected: String, sub: String? = null, onPick: (String) -> Unit) {
    val t = NammaTheme.tokens
    var open by remember { mutableStateOf(false) }
    val current = options.firstOrNull { it.first == selected }?.second ?: selected.ifBlank { "—" }
    Row(
        Modifier.fillMaxWidth().heightIn(min = 56.dp)
            .clickable(role = Role.Button, onClickLabel = "Change $label") { open = true }
            .padding(horizontal = 16.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(label, style = MaterialTheme.typography.bodyLarge)
            if (!sub.isNullOrBlank()) Text(sub, style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
        }
        Spacer(Modifier.width(12.dp))
        Row(
            Modifier.clip(androidx.compose.foundation.shape.CircleShape).background(t.surfaceHover)
                .padding(start = 14.dp, end = 10.dp, top = 8.dp, bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(current, style = MaterialTheme.typography.labelLarge.copy(fontWeight = androidx.compose.ui.text.font.FontWeight.SemiBold), color = t.fg)
            Spacer(Modifier.width(4.dp))
            Icon(T.ChevronDown, null, Modifier.size(15.dp), tint = t.fgMuted)
        }
    }
    if (open) ChoiceSheet(label, options, selected, onDismiss = { open = false }) { open = false; onPick(it) }
}

@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
private fun ChoiceSheet(label: String, options: List<Pair<String, String>>, selected: String, onDismiss: () -> Unit, onPick: (String) -> Unit) {
    val t = NammaTheme.tokens
    val tick = com.namma.agent.ui.components.rememberTick()
    val grid = options.all { it.second.length <= 6 }
    androidx.compose.material3.ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = androidx.compose.material3.rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = t.bg, contentColor = t.fg,
        shape = androidx.compose.foundation.shape.RoundedCornerShape(topStart = 30.dp, topEnd = 30.dp),
        dragHandle = { Box(Modifier.padding(top = 10.dp).size(40.dp, 5.dp).clip(androidx.compose.foundation.shape.CircleShape).background(t.fgSubtle.copy(alpha = 0.45f))) },
    ) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().padding(horizontal = 16.dp).padding(bottom = 16.dp)) {
            Text(label, style = MaterialTheme.typography.titleMedium.copy(fontWeight = androidx.compose.ui.text.font.FontWeight.SemiBold, fontSize = 19.sp),
                modifier = Modifier.fillMaxWidth().padding(top = 14.dp, bottom = 16.dp), textAlign = androidx.compose.ui.text.style.TextAlign.Center)
            if (grid) {
                val cols = 4
                options.chunked(cols).forEach { row ->
                    Row(Modifier.fillMaxWidth().padding(bottom = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        row.forEach { (id, lb) ->
                            val on = id == selected
                            Box(
                                Modifier.weight(1f).height(46.dp).clip(androidx.compose.foundation.shape.RoundedCornerShape(16.dp))
                                    .background(if (on) t.fg else t.surface)
                                    .selectable(on, role = Role.RadioButton) { tick(false); onPick(id) },
                                contentAlignment = Alignment.Center,
                            ) {
                                Text(lb, style = MaterialTheme.typography.labelLarge.copy(fontSize = 15.sp, fontWeight = androidx.compose.ui.text.font.FontWeight.SemiBold),
                                    color = if (on) t.bg else t.fg)
                            }
                        }
                        repeat(cols - row.size) { Spacer(Modifier.weight(1f)) }
                    }
                }
            } else {
                Column(Modifier.fillMaxWidth().clip(androidx.compose.foundation.shape.RoundedCornerShape(22.dp)).background(t.surface)) {
                    options.forEachIndexed { i, (id, lb) ->
                        val on = id == selected
                        if (i > 0) Box(Modifier.fillMaxWidth().height(1.dp).background(t.bg))
                        Row(
                            Modifier.fillMaxWidth().heightIn(min = 54.dp).selectable(on, role = Role.RadioButton) { tick(false); onPick(id) }
                                .padding(horizontal = 18.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(lb, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.weight(1f))
                            if (on) Icon(T.Check, null, Modifier.size(20.dp), tint = t.fg)
                        }
                    }
                }
            }
        }
    }
}

@Composable
internal fun Hint(text: String) {
    Text(text, style = MaterialTheme.typography.bodyMedium, color = NammaTheme.tokens.fgMuted, modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
}

/** GET /api/settings → {config, env_set}; every edit saves at once, like the desktop's autosave. */
@Composable
private fun rememberSettings(): Triple<JsonObject?, JsonObject?, (JsonObject, JsonObject?) -> Unit> {
    val data = rememberLoaded { it.get("/api/settings") }
    val actions = rememberActions()
    val app = LocalApp.current
    return Triple(data.value?.o("config"), data.value?.o("env_set")) { cfg, env ->
        actions.run(after = { data.reload(); app.refreshConfig() }) { api ->
            api.post("/api/settings", jsonOf("config" to cfg, "env" to (env ?: JsonObject(emptyMap()))))
        }
    }
}

// ── Behavior ─────────────────────────────────────────────────────────────────

@Composable
private fun BehaviorSettings(nav: Nav) {
    val (cfg, _, save) = rememberSettings()
    val app = LocalApp.current
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val autoSpeak by app.store.autoSpeak.collectAsState(initial = false)
    SubScreen("Behavior", nav) {
        if (cfg == null) { Box(Modifier.fillMaxSize(), Alignment.Center) { CircularProgressIndicator() }; return@SubScreen }
        LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
            item { SectionLabel("Conversation") }
            item {
                RowGroup {
                    ChoiceRow("Default mode", listOf("agent" to "Agent", "chat" to "Chat"), cfg.pStr("conversation.default_mode", "agent")) {
                        save(nested("conversation.default_mode", it), null)
                    }
                    ToggleRow("Auto mode", cfg.pBool("conversation.auto_approve", false), "Run tools (incl. shell) without asking") {
                        save(nested("conversation.auto_approve", it), null)
                    }
                    NumberRow("Tool step limit", cfg.pNum("conversation.tool_loop_limit", 0.0), "0 = unlimited") { save(nested("conversation.tool_loop_limit", it.toLong()), null) }
                    NumberRow("Sub-agent step limit", cfg.pNum("delegation.max_steps", 0.0), "Tool rounds per sub-agent. 0 = same as the tool step limit (25 when that's unlimited)") {
                        save(nested("delegation.max_steps", it.toLong()), null)
                    }
                    NumberRow("Turn token budget", cfg.pNum("conversation.turn_token_budget", 0.0), "0 = off — stop before another tool round once a turn used this many tokens") {
                        save(nested("conversation.turn_token_budget", it.toLong()), null)
                    }
                    NumberRow("History turns kept", cfg.pNum("conversation.max_history_turns", 12.0)) { save(nested("conversation.max_history_turns", it.toLong()), null) }
                }
            }
            item { SectionLabel("Model output") }
            item {
                RowGroup {
                    NumberRow("Max tokens", cfg.pNum("provider.max_tokens", 8192.0)) { save(nested("provider.max_tokens", it.toLong()), null) }
                    var temp by remember { mutableFloatStateOf(cfg.pNum("provider.temperature", 0.3).toFloat()) }
                    Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
                        Text("Temperature (%.2f)".format(temp), style = MaterialTheme.typography.bodyLarge)
                        Slider(value = temp, onValueChange = { temp = it }, valueRange = 0f..1f, steps = 19,
                            onValueChangeFinished = { save(nested("provider.temperature", (temp * 100).toInt() / 100.0), null) },
                            modifier = Modifier.semantics { contentDescription = "Temperature" })
                    }
                    NumberRow("Timeout (s)", cfg.pNum("provider.timeout_s", 60.0)) { save(nested("provider.timeout_s", it.toLong()), null) }
                }
            }
            item { SectionLabel("Browser (on the agent's computer)") }
            item {
                RowGroup {
                    ChoiceRow("Preferred browser", listOf("auto", "chrome", "chromium", "brave", "edge", "vivaldi", "opera", "firefox").map { it to it.replaceFirstChar { c -> c.uppercase() } },
                        cfg.pStr("browser.preferred", "auto")) { save(nested("browser.preferred", it), null) }
                    ToggleRow("Reuse my real browser profile (sign-ins)", cfg.pBool("browser.use_system_profile", true)) { save(nested("browser.use_system_profile", it), null) }
                    ToggleRow("Open videos fullscreen", cfg.pBool("browser.fullscreen", true)) { save(nested("browser.fullscreen", it), null) }
                    ToggleRow("Headless (no visible window)", cfg.pBool("browser.headless", false)) { save(nested("browser.headless", it), null) }
                }
            }
            item { SectionLabel("Voice on this phone") }
            item {
                RowGroup {
                    ToggleRow("Read replies aloud", autoSpeak, "Uses this phone's text-to-speech voice") { v -> scope.launch { app.store.setAutoSpeak(v) } }
                    ListRow("Voice, speed and languages", "Choose and preview the read-aloud voice", T.Volume, onClick = { nav.settings("voice") },
                        trailing = { Icon(T.ChevronRight, null) })
                    ListRow("Dictation", "Android's speech recogniser types into the composer. Install offline languages in Android settings.", T.Microphone)
                }
            }
        }
    }
}

// ── Notifications (this phone) ───────────────────────────────────────────────

@Composable
private fun NotificationSettings(nav: Nav) {
    val ctx = LocalContext.current
    val (cfg, _, save) = rememberSettings()
    val app = LocalApp.current
    val scope = rememberCoroutineScope()
    val speakNudges by app.store.speakNudges.collectAsState(initial = true)
    SubScreen("Notifications", nav) {
        LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
            item { Hint("Routine results, watcher alerts and reminders reach this phone's inbox. The app checks it in the background every 15 minutes and shows a notification; while the app is open they arrive live.") }
            item {
                RowGroup {
                    ListRow("Notification settings", "Sound, importance and lock screen for this app", T.Bell, onClick = {
                        runCatching { ctx.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, ctx.packageName)) }
                    }, trailing = { Icon(T.ExternalLink, null) })
                    ListRow("Open the inbox", "Everything your agent sent you", T.Notes, onClick = { nav.go("inbox") }, trailing = { Icon(T.ChevronRight, null) })
                }
            }
            item { SectionLabel("Nudges") }
            item {
                RowGroup {
                    ToggleRow("Say urgent nudges out loud", speakNudges,
                        "Only with earbuds, a headset or the car connected — never on the speaker") { v -> scope.launch { app.store.setSpeakNudges(v) } }
                }
            }
            item { Hint("While this phone is on Do Not Disturb, your agent holds everything but urgent nudges. Time-sensitive ones show in full on the lock screen.") }
            if (cfg != null) {
                item { SectionLabel("From the Learning Room") }
                item {
                    RowGroup {
                        ToggleRow("Tell me when I complete a module", cfg.pBool("learning.notify_progress", true)) { save(nested("learning.notify_progress", it), null) }
                    }
                }
            }
        }
    }
}

// ── Model: providers, keys, your models (ModelTab + ModelWizard) ────────────

@Composable
private fun ModelSettings(nav: Nav) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val actions = rememberActions()
    val data = rememberLoaded { api ->
        Triple(api.get("/api/configured_models").objs("models"), api.get("/api/active_model").s("model_id"), api.get("/api/configured_providers").objs("providers"))
    }
    var wizard by remember { mutableStateOf(false) }
    var removing by remember { mutableStateOf<JsonObject?>(null) }
    if (wizard) {
        ModelWizard(onDone = { wizard = false; data.reload(); app.refreshConfig() }, onCancel = { wizard = false })
        return
    }
    SubScreen("Model", nav) {
        Body(data) { (models, active, providers) ->
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item { SectionLabel("Default model") }
                item { Hint("New chats start on this model. Switch any chat from the composer's model chip.") }
                item {
                    RowGroup {
                        if (models.isEmpty()) ListRow("No models yet", "Add one below", T.Cpu)
                        models.forEach { m ->
                            Row(Modifier.fillMaxWidth().heightIn(min = 60.dp).selectable(m.s("id") == active, role = Role.RadioButton) {
                                actions.run("Default model updated", after = { data.reload(); app.refreshConfig() }) { it.post("/api/active_model", jsonOf("model_id" to m.s("id"))) }
                            }.padding(horizontal = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                                RadioButton(m.s("id") == active, null)
                                Spacer(Modifier.width(10.dp))
                                Column(Modifier.weight(1f)) {
                                    Text(m.s("label").ifBlank { m.s("model") }, style = MaterialTheme.typography.bodyLarge)
                                    Text(listOf(m.s("provider"), m.s("model")).filter { it.isNotBlank() }.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                                }
                                IconButton(onClick = { removing = m }) { Icon(T.Trash, "Remove ${m.s("label")}", tint = t.fgSubtle) }
                            }
                        }
                    }
                }
                item {
                    DeskButton("Add a model", icon = T.Plus, modifier = Modifier.fillMaxWidth().padding(16.dp)) { wizard = true }
                }
                item { SectionLabel("Connections") }
                item { Hint("Each provider has its own API key, kept in the agent's encrypted vault.") }
                item {
                    RowGroup {
                        if (providers.isEmpty()) ListRow("No providers yet", "Adding a model connects its provider", T.Plug)
                        providers.forEach { p ->
                            val keySet = p.b("key_set") || p.s("api_key_env").isBlank()
                            ListRow(p.s("label").ifBlank { p.s("id") },
                                listOf(p.s("type"), p.s("base_url"), if (keySet) "key saved" else "no key").filter { it.isNotBlank() }.joinToString(" · "),
                                T.Plug, iconTint = if (keySet) t.success else t.warning)
                        }
                    }
                }
            }
        }
    }
    removing?.let { m ->
        ConfirmDialog("Remove ${m.s("label").ifBlank { m.s("model") }}?", "Chats using it fall back to the default model.", "Remove", destructive = true,
            onConfirm = {
                val rest = data.value?.first.orEmpty().filter { it.s("id") != m.s("id") }
                actions.run("Removed", after = { data.reload(); app.refreshConfig() }) { it.post("/api/configured_models", jsonOf("models" to rest)) }
            }, onDismiss = { removing = null })
    }
}

/** First-run onboarding: the agent has no working model yet (ProviderOnboarding). */
@Composable
fun OnboardingScreen(onDone: () -> Unit, onSkip: () -> Unit) {
    ModelWizard(onDone = onDone, onCancel = onSkip, onboarding = true)
}

/**
 * Pick a provider → save its key → choose a model → test it (ModelWizard.jsx).
 * The key goes to the agent's vault; the model is saved only when the test passes.
 */
@Composable
fun ModelWizard(onDone: () -> Unit, onCancel: () -> Unit, onboarding: Boolean = false) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val catalog = rememberLoaded { it.get("/api/providers") }
    var step by remember { mutableStateOf(0) }
    var provider by remember { mutableStateOf<JsonObject?>(null) }
    var query by remember { mutableStateOf("") }
    var key by remember { mutableStateOf("") }
    var baseUrl by remember { mutableStateOf("") }
    var models by remember { mutableStateOf<List<String>>(emptyList()) }
    var model by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var msg by remember { mutableStateOf("") }
    val api: Api? = app.link.value?.api

    fun loadModels() {
        val p = provider ?: return
        busy = true; msg = ""
        scope.launch {
            try {
                val r = api!!.get("/api/models?type=${Uri.encode(p.s("type"))}&base_url=${Uri.encode(baseUrl)}")
                models = r.a("models").mapNotNull { e -> (e as? JsonPrimitive)?.content ?: e.obj().s("id").ifBlank { null } }
                if (r.s("error").isNotBlank() && models.isEmpty()) msg = r.s("error")
            } catch (e: Exception) { msg = e.friendly() } finally { busy = false }
        }
    }

    Column(Modifier.fillMaxSize().background(t.bg).statusBarsPadding().imePadding()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { if (step > 0) step-- else onCancel() }) { Icon(T.ArrowLeft, "Back") }
            Text(if (onboarding) "Welcome to ${app.assistantName}" else "Add a model", style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
            if (onboarding) TextButton(onClick = onCancel) { Text("Later") }
        }
        // Stepper
        Row(Modifier.padding(horizontal = 20.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            listOf("Provider", "Key", "Model", "Test").forEachIndexed { i, lb ->
                Text(lb, style = MaterialTheme.typography.labelMedium, color = if (i <= step) t.accent else t.fgSubtle,
                    modifier = Modifier.clip(RoundedCornerShape(6.dp)).background(if (i == step) t.accentWash else androidx.compose.ui.graphics.Color.Transparent).padding(horizontal = 8.dp, vertical = 4.dp))
            }
        }
        if (onboarding && step == 0) Text("Connect at least one AI model to get started. Your key stays on your agent.",
            style = MaterialTheme.typography.bodyMedium, color = t.fgMuted, modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
        when (step) {
            0 -> {
                OutlinedTextField(query, { query = it }, singleLine = true, placeholder = { Text("Search providers") }, leadingIcon = { Icon(T.Search, null) },
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp))
                val all = catalog.value?.objs("providers").orEmpty().filter { "${it.s("label")} ${it.s("id")} ${it.s("group")}".lowercase().contains(query.lowercase()) }
                val groups = catalog.value?.a("groups")?.strings().orEmpty().ifEmpty { all.map { it.s("group") }.distinct() }
                LazyColumn(Modifier.weight(1f), contentPadding = PaddingValues(bottom = 24.dp)) {
                    if (catalog.loading && catalog.value == null) item { Box(Modifier.fillMaxWidth().padding(32.dp), Alignment.Center) { CircularProgressIndicator() } }
                    groups.forEach { g ->
                        val items = all.filter { it.s("group") == g }
                        if (items.isNotEmpty()) {
                            item(key = "pg-$g") { SectionLabel(g) }
                            item(key = "pl-$g") {
                                RowGroup {
                                    items.forEach { p ->
                                        ListRow(p.s("label"), if (p.b("connected")) "connected" else if (p.b("needs_key")) "needs an API key" else "your own endpoint", T.Plug,
                                            iconTint = if (p.b("connected")) t.success else t.accent,
                                            onClick = {
                                                provider = p; baseUrl = p.s("base_url"); key = ""; models = emptyList(); model = ""; msg = ""
                                                step = if (p.b("needs_key") || p.b("needs_base_url")) 1 else { loadModels(); 2 }
                                            })
                                    }
                                }
                            }
                        }
                    }
                }
            }
            1 -> Column(Modifier.padding(16.dp).weight(1f), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                val p = provider!!
                Text(p.s("label"), style = MaterialTheme.typography.titleLarge)
                if (p.b("needs_base_url") || p.s("type").contains("compat")) OutlinedTextField(baseUrl, { baseUrl = it.trim() }, label = { Text("Base URL") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                if (p.b("needs_key")) {
                    OutlinedTextField(key, { key = it }, label = { Text(if (p.b("key_set")) "API key (saved — paste to replace)" else "API key") }, singleLine = true,
                        visualTransformation = PasswordVisualTransformation(), supportingText = { Text(p.s("key_env"), fontFamily = FontFamily.Monospace) },
                        modifier = Modifier.fillMaxWidth())
                    if (p.s("key_url").isNotBlank()) TextButton(onClick = { runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(p.s("key_url")))) } }) { Text("Get a key ↗") }
                    Text("Stored in the agent's encrypted vault, never in chat or config files.", style = MaterialTheme.typography.bodySmall, color = t.fgSubtle)
                }
                if (msg.isNotBlank()) Text(msg, color = t.danger)
                DeskButton(if (busy) "Saving…" else "Continue", enabled = !busy && (!p.b("needs_key") || key.isNotBlank() || p.b("key_set")), modifier = Modifier.fillMaxWidth()) {
                    busy = true; msg = ""
                    scope.launch {
                        try {
                            if (key.isNotBlank()) {
                                val r = api!!.post("/api/setup/secret", jsonOf("name" to p.s("key_env"), "value" to key.trim()))
                                if (r.s("ok") == "false") throw IllegalStateException(r.s("error").ifBlank { "Couldn't save the key." })
                            }
                            busy = false; step = 2; loadModels()
                        } catch (e: Exception) { msg = e.friendly(); busy = false }
                    }
                }
            }
            2 -> Column(Modifier.weight(1f)) {
                OutlinedTextField(model, { model = it }, singleLine = true, label = { Text("Model id") }, placeholder = { Text("Pick below or type one") },
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp))
                if (busy) Box(Modifier.fillMaxWidth().padding(24.dp), Alignment.Center) { CircularProgressIndicator() }
                if (msg.isNotBlank()) Text(msg, color = t.fgMuted, modifier = Modifier.padding(horizontal = 20.dp))
                LazyColumn(Modifier.weight(1f)) {
                    items(models.filter { it.contains(model, ignoreCase = true) }.take(200)) { m ->
                        ListRow(m, null, onClick = { model = m }, trailing = { if (m == model) Icon(T.Check, null, tint = t.accent) })
                    }
                }
                DeskButton("Test and save", enabled = model.isNotBlank(), modifier = Modifier.fillMaxWidth().padding(16.dp)) { step = 3 }
            }
            3 -> Column(Modifier.padding(16.dp).weight(1f), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                var result by remember { mutableStateOf<JsonObject?>(null) }
                LaunchedEffect(Unit) {
                    busy = true
                    result = try {
                        api!!.post("/api/setup/onboard", jsonOf("type" to provider!!.s("type"), "model" to model, "key" to "", "base_url" to baseUrl))
                    } catch (e: Exception) { jsonOf("ok" to false, "message" to e.friendly()) }
                    busy = false
                }
                Text("${provider?.s("label")} · $model", style = MaterialTheme.typography.titleMedium)
                when {
                    busy -> Row(verticalAlignment = Alignment.CenterVertically) { CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp); Spacer(Modifier.width(10.dp)); Text("Testing the model…") }
                    result?.b("ok") == true -> {
                        Row(verticalAlignment = Alignment.CenterVertically) { Icon(T.CircleCheck, null, tint = t.success); Spacer(Modifier.width(8.dp)); Text("It works — saved as your model.", color = t.success) }
                        DeskButton("Done", modifier = Modifier.fillMaxWidth()) { onDone() }
                    }
                    else -> {
                        Row(verticalAlignment = Alignment.CenterVertically) { Icon(T.AlertTriangle, null, tint = t.danger); Spacer(Modifier.width(8.dp)); Text(result?.s("message")?.ifBlank { null } ?: "The test failed.", color = t.danger) }
                        DeskButton("Back", ghost = true, modifier = Modifier.fillMaxWidth()) { step = 2 }
                    }
                }
            }
        }
    }
}

// ── MCP with the catalogue ─────────────────────────────────────────────────

@Composable
private fun McpSettings(nav: Nav) {
    var adding by remember { mutableStateOf(false) }
    if (!adding) {
        Box(Modifier.fillMaxSize()) {
            McpScreen(nav)
            DeskButton("Add from catalogue", icon = T.Plus, modifier = Modifier.align(Alignment.BottomCenter).padding(24.dp)) { adding = true }
        }
        return
    }
    val actions = rememberActions()
    val data = rememberLoaded { it.get("/api/mcp/catalog").objs("presets") }
    var preset by remember { mutableStateOf<JsonObject?>(null) }
    var byUrl by remember { mutableStateOf(false) }
    SubScreen("MCP catalogue", nav, actions = {
        TextButton(onClick = { byUrl = true }) { Text("Add by URL") }
        TextButton(onClick = { adding = false }) { Text("Done") }
    }) {
        Body(data) { presets ->
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item { Hint("Tool servers your agent can run. Tip: Setup mode in a chat can do this for you, step by step.") }
                items(presets, key = { it.s("id") }) { p ->
                    ListRow(p.s("title"), "${p.s("category")} · ${p.s("description")}", T.Plug, maxSubtitleLines = 3, onClick = { preset = p })
                }
            }
        }
    }
    if (byUrl) {
        var name by remember { mutableStateOf("") }
        var url by remember { mutableStateOf("https://") }
        AlertDialog(onDismissRequest = { byUrl = false }, title = { Text("Add a remote MCP server") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(name, { name = it }, label = { Text("Name") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(url, { url = it }, label = { Text("Server URL") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    Text("If it asks you to sign in, a Sign in button appears next to it.", style = MaterialTheme.typography.bodySmall)
                }
            },
            confirmButton = {
                TextButton(enabled = name.isNotBlank() && url.startsWith("https://"), onClick = {
                    actions.run("Added $name", after = { byUrl = false; adding = false }) {
                        val r = it.post("/api/mcp/server/add", jsonOf("server" to jsonOf("name" to name.trim(), "url" to url.trim())))
                        if (r["ok"] != null && !r.b("ok")) throw IllegalStateException(r.s("error").ifBlank { "Couldn't add it" })
                    }
                }) { Text("Add") }
            },
            dismissButton = { TextButton(onClick = { byUrl = false }) { Text("Cancel") } })
    }
    preset?.let { p ->
        val params = p.objs("params")
        val values = remember(p) { mutableMapOf<String, String>() }
        AlertDialog(onDismissRequest = { preset = null }, title = { Text("Add ${p.s("title")}") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(p.s("description"), style = MaterialTheme.typography.bodyMedium)
                    params.forEach { prm ->
                        var v by remember { mutableStateOf("") }
                        OutlinedTextField(v, { v = it; values[prm.s("key")] = it }, label = { Text(prm.s("label") + if (prm.b("required")) " *" else "") },
                            supportingText = { Text(prm.s("help").ifBlank { if (prm.s("type") == "paths") "Separate several with commas" else "" }) }, modifier = Modifier.fillMaxWidth())
                    }
                    if (p.a("secrets").isNotEmpty()) Text("It needs a key — after adding, Setup mode asks for it in a secure field.", style = MaterialTheme.typography.bodySmall)
                }
            },
            confirmButton = {
                TextButton(onClick = {
                    val prm = params.associate { pr ->
                        val raw = values[pr.s("key")].orEmpty()
                        pr.s("key") to (if (pr.s("type") == "paths") raw.split(',').map { it.trim() }.filter { it.isNotEmpty() } else raw)
                    }
                    actions.run("Added ${p.s("title")}", after = { preset = null; adding = false }) { it.post("/api/mcp/preset", jsonOf("preset" to p.s("id"), "params" to prm)) }
                }) { Text("Add") }
            },
            dismissButton = { TextButton(onClick = { preset = null }) { Text("Cancel") } })
    }
}

@Composable
private fun PacksSettings(nav: Nav) {
    SubScreen("Packs", nav) {
        LazyColumn {
            item { Hint("Packs are shareable bundles of skills and tools. Export and install them from the desktop app (Settings → Packs) — files live on the agent's computer.") }
            item { RowGroup { ListRow("Skills", "Browse and toggle what's installed", T.Sparkles, onClick = { nav.settings("skills") }) } }
        }
    }
}

// ── Messaging ────────────────────────────────────────────────────────────────

private data class ChannelField(val env: String, val label: String, val secret: Boolean = true)
private val CHANNELS = listOf(
    "Telegram" to listOf(ChannelField("NAMMA_TELEGRAM_TOKEN", "Bot token"), ChannelField("NAMMA_TELEGRAM_CHAT_ID", "Chat id", false)),
    "Discord" to listOf(ChannelField("NAMMA_DISCORD_BOT_TOKEN", "Bot token (two-way)"), ChannelField("NAMMA_DISCORD_CHANNEL_ID", "Channel id (optional)", false),
        ChannelField("NAMMA_DISCORD_WEBHOOK_URL", "Webhook URL (outbound)")),
    "Slack" to listOf(ChannelField("NAMMA_SLACK_BOT_TOKEN", "Bot token (xoxb-, replies)"), ChannelField("NAMMA_SLACK_APP_TOKEN", "App token (xapp-, Socket Mode)"),
        ChannelField("NAMMA_SLACK_WEBHOOK_URL", "Webhook URL (outbound)")),
    "Signal" to listOf(ChannelField("NAMMA_SIGNAL_API_URL", "API URL", false), ChannelField("NAMMA_SIGNAL_NUMBER", "Sender number (E.164)", false),
        ChannelField("NAMMA_SIGNAL_RECIPIENT", "Recipient / group id", false)),
)

@Composable
private fun MessagingSettings(nav: Nav) {
    val (cfg, envSet, save) = rememberSettings()
    val t = NammaTheme.tokens
    val actions = rememberActions()
    val status = rememberLoaded { it.get("/api/comms/status") }
    val wa = rememberLoaded { it.get("/api/whatsapp/status") }
    var editing by remember { mutableStateOf<ChannelField?>(null) }
    SubScreen("Messaging", nav) {
        LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
            item {
                val st = status.value
                val running = st?.b("running") == true
                Surface(shape = RoundedCornerShape(16.dp), color = t.surface.copy(alpha = 0.92f), border = BorderStroke(1.dp, t.border), modifier = Modifier.fillMaxWidth().padding(16.dp)) {
                    Column(Modifier.padding(16.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            StatusDot(if (running) OnlineGreen else t.fgSubtle); Spacer(Modifier.width(8.dp))
                            Text(if (running) "Gateway running" else "Gateway stopped", style = MaterialTheme.typography.titleMedium)
                        }
                        val av = st?.a("available")?.strings().orEmpty()
                        Text(if (av.isEmpty()) "No channel is configured yet — add a token below." else "Configured: " + av.joinToString(", "),
                            style = MaterialTheme.typography.bodyMedium, color = t.fgMuted, modifier = Modifier.padding(top = 4.dp))
                        Spacer(Modifier.size(10.dp))
                        if (running) DeskButton("Stop gateway", ghost = true) { actions.run("Gateway stopped", after = { status.reload() }) { it.post("/api/comms/stop") } }
                        else DeskButton("Start gateway", enabled = av.isNotEmpty()) { actions.run("Gateway started", after = { status.reload() }) { it.post("/api/comms/start") } }
                    }
                }
            }
            if (cfg != null) item {
                RowGroup {
                    ToggleRow("Reply to inbound Telegram messages", cfg.pBool("comms.inbound_enabled", true)) { save(nested("comms.inbound_enabled", it), null) }
                    ChoiceRow("Risky tools from my chats", listOf("auto" to "Run (owner)", "ask" to "Ask with buttons"), cfg.pStr("comms.approvals", "auto"),
                        "On Telegram, \"Ask\" shows Allow / Deny before shell or file changes") { save(nested("comms.approvals", it), null) }
                }
            }
            CHANNELS.forEach { (ch, fields) ->
                item(key = "ch-$ch") { SectionLabel(ch) }
                item(key = "cf-$ch") {
                    RowGroup {
                        fields.forEach { f ->
                            val set = envSet?.b(f.env) == true
                            ListRow(f.label, if (set) "Set · tap to replace" else "Not set", if (f.secret) T.Key else T.Pencil,
                                iconTint = if (set) t.success else t.accent, onClick = { editing = f })
                        }
                    }
                }
            }
            item { SectionLabel("WhatsApp") }
            item {
                val w = wa.value
                RowGroup {
                    ListRow("Backend: " + (if (w?.s("mode") == "qr") "linked phone (QR)" else "Business Cloud API"),
                        if (w?.b("inbound_ready") == true) "Answering messages" else "Not answering yet", T.Messages)
                    if (w?.s("mode") == "qr") {
                        val q = w.o("qr")
                        ListRow("Link state: ${q.s("state").ifBlank { "idle" }}", "Scan the QR from the desktop app or Settings → Messaging on a computer", T.Qrcode)
                    } else {
                        val c = w?.o("cloud")
                        ListRow("Cloud API", if (c?.b("configured") == true) "Configured" else "Missing: " + c?.a("missing")?.strings().orEmpty().joinToString(", "), T.Cloud)
                    }
                }
            }
            item { SectionLabel("Who can do what") }
            item { Hint("Owner: full access. Trusted: risky tools refused. Untrusted: chat only.") }
            val trust = status.value?.o("trust")
            if (trust != null) item {
                RowGroup {
                    trust.keys.forEach { ch ->
                        ChoiceRow(ch.replaceFirstChar { it.uppercase() }, listOf("owner" to "Owner", "trusted" to "Trusted", "untrusted" to "Untrusted"), trust.s(ch)) { lv ->
                            actions.run(after = { status.reload() }) { it.post("/api/comms/trust", jsonOf("channel" to ch, "level" to lv)) }
                        }
                    }
                }
            }
        }
    }
    editing?.let { f ->
        var v by remember(f) { mutableStateOf("") }
        AlertDialog(onDismissRequest = { editing = null }, title = { Text(f.label) },
            text = {
                Column {
                    OutlinedTextField(v, { v = it }, singleLine = true, label = { Text(f.env, fontFamily = FontFamily.Monospace) },
                        visualTransformation = if (f.secret) PasswordVisualTransformation() else androidx.compose.ui.text.input.VisualTransformation.None, modifier = Modifier.fillMaxWidth())
                    Text("Saved to the agent's environment; restart the gateway to apply.", style = MaterialTheme.typography.bodySmall, color = t.fgSubtle)
                }
            },
            confirmButton = { TextButton(onClick = { save(JsonObject(emptyMap()), jsonOf(f.env to v.trim())); editing = null }) { Text("Save") } },
            dismissButton = { TextButton(onClick = { editing = null }) { Text("Cancel") } })
    }
}

// ── Memory settings ──────────────────────────────────────────────────────────

@Composable
private fun MemorySettings(nav: Nav) {
    val actions = rememberActions()
    val t = NammaTheme.tokens
    val data = rememberLoaded { api -> api.get("/api/memory/settings") to api.get("/api/memory/pending").objs("items") }
    fun saveS(k: String, v: Any) = actions.run(after = { data.reload() }) { it.post("/api/memory/settings", jsonOf("settings" to mapOf(k to v))) }
    SubScreen("Memory", nav) {
        Body(data) { (m, pending) ->
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item {
                    RowGroup {
                        ToggleRow("Recall prefetch", m.b("prefetch", true), "Automatically bring relevant memories into each turn") { saveS("prefetch", it) }
                        ToggleRow("Consolidate in the background", m.b("consolidate_background", true), "When idle and once daily at ${m.s("daily_at")}") { saveS("consolidate_background", it) }
                        ToggleRow("Hold inferred facts for my approval", m.b("write_approval", false), "Facts the agent infers wait below until you approve them") { saveS("write_approval", it) }
                    }
                }
                item {
                    DeskButton("Consolidate now", ghost = true, icon = T.Refresh, modifier = Modifier.padding(16.dp)) {
                        actions.run("Consolidating…", after = { data.reload() }) { it.post("/api/memory/consolidate") }
                    }
                }
                item { SectionLabel("Waiting for approval (${pending.size})") }
                if (pending.isEmpty()) item { Hint("Nothing waiting.") }
                items(pending, key = { "p" + it.s("id") }) { p ->
                    ListRow(p.s("text"), p.s("kind"), maxSubtitleLines = 1, trailing = {
                        Row {
                            IconButton(onClick = { actions.run(after = { data.reload() }) { it.post("/api/memory/pending/resolve", jsonOf("item_id" to p.s("id"), "approve" to true)) } }) { Icon(T.Check, "Approve", tint = t.success) }
                            IconButton(onClick = { actions.run(after = { data.reload() }) { it.post("/api/memory/pending/resolve", jsonOf("item_id" to p.s("id"), "approve" to false)) } }) { Icon(T.X, "Reject", tint = t.danger) }
                        }
                    })
                }
            }
        }
    }
}

// ── Security ──────────────────────────────────────────────────────────────────

@Composable
private fun SecuritySettings(nav: Nav) {
    val actions = rememberActions()
    val t = NammaTheme.tokens
    val data = rememberLoaded { api -> api.get("/api/security/overview") to api.get("/api/secrets") }
    var adding by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf<String?>(null) }
    SubScreen("Security", nav) {
        Body(data) { (ov, sec) ->
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item { SectionLabel("Protection") }
                item {
                    RowGroup {
                        val sb = ov.o("sandbox")
                        ListRow("Shell sandbox", if (sb.b("enabled")) "On · ${sb.s("mechanism")} · ${sb.i("memory_mb")} MB cap" else "Off", T.ShieldCheck, iconTint = if (sb.b("enabled")) t.success else t.warning)
                        val ug = ov.o("urlguard")
                        ListRow("URL guard", if (ug.b("enabled")) "On · private addresses ${if (ug.b("allow_private_urls")) "allowed" else "blocked"}" else "Off", T.World)
                        ListRow("Shell backend", ov.o("shell_backend").s("detail"), T.Code)
                    }
                }
                item { SectionLabel("Secrets vault · ${sec.s("backend")}") }
                item {
                    RowGroup {
                        val names = sec.a("names").strings()
                        if (names.isEmpty()) ListRow("No secrets yet", null, T.Lock)
                        names.forEach { n -> ListRow(n, "stored encrypted", T.Key, trailing = { IconButton(onClick = { deleting = n }) { Icon(T.Trash, "Delete $n", tint = t.fgSubtle) } }) }
                    }
                }
                item { DeskButton("Add a secret", icon = T.Plus, modifier = Modifier.padding(16.dp)) { adding = true } }
            }
        }
    }
    if (adding) {
        var n by remember { mutableStateOf("") }
        var v by remember { mutableStateOf("") }
        AlertDialog(onDismissRequest = { adding = false }, title = { Text("Add a secret") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(n, { n = it.uppercase().filter { c -> c.isLetterOrDigit() || c == '_' } }, label = { Text("Secret name") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(v, { v = it }, label = { Text("Secret value") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                }
            },
            confirmButton = { TextButton(enabled = n.isNotBlank() && v.isNotBlank(), onClick = {
                actions.run("Saved", after = { adding = false; data.reload() }) { it.post("/api/secrets", jsonOf("name" to n, "value" to v)) }
            }) { Text("Save") } },
            dismissButton = { TextButton(onClick = { adding = false }) { Text("Cancel") } })
    }
    deleting?.let { n ->
        ConfirmDialog("Delete $n?", "Tools that use it stop working until you add it again.", "Delete", destructive = true,
            onConfirm = { actions.run("Deleted", after = { data.reload() }) { it.delete("/api/secrets/$n") } }, onDismiss = { deleting = null })
    }
}

// ── Rules (Phase 17.7): the action gate's standing rules ─────────────────────

@Composable
private fun RulesSettings(nav: Nav) {
    val actions = rememberActions()
    val t = NammaTheme.tokens
    val data = rememberLoaded { it.get("/api/policy") }
    var adding by remember { mutableStateOf(false) }
    var removing by remember { mutableStateOf<String?>(null) }
    var auditOpen by remember { mutableStateOf<JsonObject?>(null) }
    fun save(body: JsonObject, done: String) =
        actions.run(done, after = { data.reload() }) { api ->
            val r = api.post("/api/policy", body)
            if (!r.b("ok")) throw IllegalStateException(r.a("errors").strings().joinToString(" · ").ifBlank { "Couldn't save" })
        }
    SubScreen("Rules", nav) {
        Body(data) { p ->
            val rules = p.objs("rules")
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item { SectionLabel("Checks") }
                item {
                    RowGroup {
                        // Phase 25.2: the phone has no quote check (it needs a second model call).
                        if (p.b("quote_check_available", true)) ToggleRow("Quote check", p.b("quote_check", true),
                            "Auto mode runs only what your own words ask for") { save(jsonOf("quote_check" to it), "Saved") }
                        ToggleRow("Ask when a target came from outside content", p.b("taint", true),
                            "A recipient, link, amount or path from an email or web page") { save(jsonOf("taint" to it), "Saved") }
                    }
                }
                item { SectionLabel("Your rules") }
                item {
                    RowGroup {
                        if (rules.isEmpty()) ListRow("No rules yet", "The built-in defaults below apply", T.ListCheck)
                        rules.forEach { r ->
                            ListRow(com.namma.agent.data.LEVEL_LABEL[r.s("level")] ?: r.s("level"),
                                com.namma.agent.data.ruleSummary(r) + (if (r.b("enabled", true)) "" else " · off"), T.ListCheck,
                                trailing = { IconButton(onClick = { removing = r.s("id") }) { Icon(T.Trash, "Remove rule: ${com.namma.agent.data.ruleSummary(r)}", tint = t.fgSubtle) } })
                        }
                    }
                }
                item { DeskButton("Add a rule", icon = T.Plus, modifier = Modifier.padding(16.dp)) { adding = true } }
                item { SectionLabel("Built in · can't be changed") }
                item {
                    RowGroup {
                        p.objs("hard_blocks").forEach { h -> ListRow("Never: " + h.s("label"), "Always handed to you", T.ShieldCheck, iconTint = t.danger) }
                        p.objs("builtin").forEach { r -> ListRow(com.namma.agent.data.LEVEL_LABEL[r.s("level")] ?: r.s("level"), r.s("note"), T.InfoCircle) }
                    }
                }
                // Phase 25.2: the phone's audit trail — each tool call and why the gate let it (or not).
                val recent = p.objs("recent")
                if (recent.isNotEmpty()) {
                    item { SectionLabel("Recent decisions") }
                    item {
                        RowGroup {
                            recent.take(30).forEach { a ->
                                val why = com.namma.agent.data.decisionWhy(a.o("decision"))
                                ListRow(a.s("tool") + " · " + (why?.headline ?: if (a.b("ok", true)) "Ran" else "Failed"),
                                    relativeTime(((a.d("at") ?: 0.0) * 1000).toLong()) + " · " + a.s("args"),
                                    if (why?.outcome == "block") T.ShieldCheck else T.ListCheck,
                                    iconTint = when (why?.outcome) { "block" -> t.danger; "ask" -> t.warning; else -> t.fgSubtle },
                                    onClick = { auditOpen = a })
                            }
                        }
                    }
                }
            }
            auditOpen?.let { a ->
                val why = com.namma.agent.data.decisionWhy(a.o("decision"))
                AlertDialog(onDismissRequest = { auditOpen = null }, title = { Text(a.s("tool")) },
                    text = {
                        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(why?.headline ?: "No gate record", style = MaterialTheme.typography.labelLarge)
                            why?.body?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
                            Text("Arguments: " + a.s("args"), style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                            Text("Result: " + a.s("summary"), style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                        }
                    },
                    confirmButton = { TextButton(onClick = { auditOpen = null }) { Text("Close") } })
            }
            if (adding) {
                var tool by remember { mutableStateOf("") }
                var recipient by remember { mutableStateOf("") }
                var level by remember { mutableStateOf("ask") }
                AlertDialog(onDismissRequest = { adding = false }, title = { Text("Add a rule") },
                    text = {
                        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedTextField(tool, { tool = it.trim() }, label = { Text("Tool (e.g. gmail_send or mcp_github_*)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                            OutlinedTextField(recipient, { recipient = it.trim() }, label = { Text("Recipient (optional)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                            com.namma.agent.data.LEVEL_LABEL.forEach { (k, label) ->
                                Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).selectable(level == k, role = Role.RadioButton) { level = k },
                                    verticalAlignment = Alignment.CenterVertically) {
                                    RadioButton(selected = level == k, onClick = null)
                                    Spacer(Modifier.width(8.dp))
                                    Text(label)
                                }
                            }
                        }
                    },
                    confirmButton = { TextButton(enabled = tool.isNotBlank(), onClick = {
                        val rule = jsonOf("id" to "rule-${System.currentTimeMillis().toString(36)}", "level" to level, "tool" to tool,
                            "recipient" to recipient.ifBlank { null }, "enabled" to true)
                        save(jsonOf("rules" to kotlinx.serialization.json.JsonArray(rules + rule)), "Rule added")
                        adding = false
                    }) { Text("Add") } },
                    dismissButton = { TextButton(onClick = { adding = false }) { Text("Cancel") } })
            }
            removing?.let { id ->
                ConfirmDialog("Remove the rule for ${rules.firstOrNull { it.s("id") == id }?.let { com.namma.agent.data.ruleSummary(it) } ?: "this tool"}?", "The next matching rule, or the built-in default, applies instead.", "Remove", destructive = true,
                    onConfirm = { save(jsonOf("rules" to kotlinx.serialization.json.JsonArray(rules.filter { it.s("id") != id })), "Rule removed"); removing = null },
                    onDismiss = { removing = null })
            }
        }
    }
}

// ── Vault (Phase 17.5): the linked agent's typed vault ───────────────────────
// Values typed here go straight to the agent's vault over the paired link; the
// phone keeps none of them. The agent only ever sees handles (vault://site/login).

private val VAULT_FORMS = mapOf(
    "login" to listOf(Triple("domain", "Site (e.g. amazon.in)", false), Triple("username", "Username or email", false), Triple("password", "Password", true)),
    "card" to listOf(Triple("number", "Card number", true), Triple("expiry", "Expiry (MM/YY)", false), Triple("name", "Name on card", false), Triple("domains", "Sites that may use it", false)),
    "totp" to listOf(Triple("domain", "Site (e.g. github.com)", false), Triple("seed", "Setup key (base32)", true), Triple("label", "Label", false)),
)
private val VAULT_TYPE = mapOf("login" to "Login", "card" to "Card", "totp" to "One-time code", "cookies" to "Signed-in session")

@Composable
private fun VaultSettings(nav: Nav) {
    val actions = rememberActions()
    val t = NammaTheme.tokens
    val data = rememberLoaded { it.get("/api/vault") }
    var adding by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf<String?>(null) }
    var history by remember { mutableStateOf<JsonObject?>(null) }
    var editing by remember { mutableStateOf<JsonObject?>(null) }
    SubScreen("Vault", nav) {
        Body(data) { v ->
            val onPhone = v.s("backend") == "Android Keystore"
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item {
                    Text(if (onPhone) "Sealed on this phone with an Android Keystore key. The assistant never sees these: it can put a username or the current one-time code on your clipboard for you to paste. Passwords and card numbers stay sealed, and a card's security code is never stored."
                        else "The assistant never sees these. It fills them on their own site only, over HTTPS — never in an embedded frame. A card's security code is never stored.",
                        style = MaterialTheme.typography.bodySmall, color = t.fgMuted, modifier = Modifier.padding(16.dp))
                }
                item { SectionLabel("Saved · ${v.s("backend")}") }
                item {
                    RowGroup {
                        val entries = v.objs("entries")
                        if (entries.isEmpty()) ListRow("Nothing saved yet", null, T.Lock)
                        entries.forEach { e ->
                            val fills = e.objs("fills")
                            val refused = fills.count { !it.b("ok", true) }
                            val detail = when (e.s("type")) {
                                "login" -> e.s("username"); "card" -> "•••• ${e.s("last4")} · ${e.s("expiry")}"
                                "totp" -> e.s("label"); else -> e.s("identity")
                            }
                            ListRow("${VAULT_TYPE[e.s("type")] ?: e.s("type")} · ${e.a("domains").strings().joinToString(", ")}",
                                listOf(detail, if (fills.isEmpty()) "no fills yet" else "${fills.size} fills" + if (refused > 0) ", $refused refused" else "")
                                    .filter { it.isNotBlank() }.joinToString(" · "),
                                T.Key, onClick = { history = e },
                                trailing = { IconButton(onClick = { deleting = e.s("handle") }) { Icon(T.Trash, "Delete ${e.s("handle")}", tint = t.fgSubtle) } })
                        }
                    }
                }
                item { DeskButton("Add to vault", icon = T.Plus, modifier = Modifier.padding(16.dp)) { adding = true } }
            }
        }
    }
    history?.let { e ->
        AlertDialog(onDismissRequest = { history = null }, title = { Text(e.s("handle")) },
            text = {
                val fills = e.objs("fills")
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    if (fills.isEmpty()) Text("Not used yet.")
                    fills.forEach { f ->
                        Text("${relativeTime((f.d("at") ?: 0.0).times(1000).toLong())} · ${f.s("domain").ifBlank { "unknown site" }} · ${f.s("field")} · " +
                            if (f.b("ok", true)) "filled" else "refused: ${f.s("reason")}",
                            style = MaterialTheme.typography.bodySmall, color = if (f.b("ok", true)) t.fgMuted else t.danger)
                    }
                }
            },
            confirmButton = { TextButton(onClick = { history = null }) { Text("Close") } },
            dismissButton = { TextButton(onClick = { editing = e; history = null }) { Text("Edit") } })
    }
    editing?.let { e ->
        val kind = e.s("type")
        // Every field starts blank and blank means "keep": a stored value is never shown.
        val vals = remember(e) { mutableStateMapOf<String, String>().apply {
            if (kind == "card") put("domains", e.a("domains").strings().joinToString(", "))
            if (kind == "totp") put("label", e.s("label"))
        } }
        AlertDialog(onDismissRequest = { editing = null }, title = { Text("Edit ${e.s("handle")}") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    // The placeholder only shows on a focused field, so say it up front
                    // (phone check 2026-12-14: the form looked like it had lost the entry).
                    Text("Leave a field blank to keep what's saved.", style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                    VAULT_FORMS[kind].orEmpty().forEach { (key, label, secret) ->
                        OutlinedTextField(vals[key].orEmpty(), { vals[key] = it }, label = { Text(label) }, singleLine = true,
                            placeholder = { Text(if (secret) "unchanged — type to replace" else "unchanged") },
                            visualTransformation = if (secret) PasswordVisualTransformation() else androidx.compose.ui.text.input.VisualTransformation.None,
                            modifier = Modifier.fillMaxWidth())
                    }
                }
            },
            confirmButton = { TextButton(onClick = {
                val changed = vals.filterValues { it.isNotBlank() }
                actions.run("Saved", after = { editing = null; data.reload() }) { api ->
                    val r = api.patch("/api/vault?handle=" + java.net.URLEncoder.encode(e.s("handle"), "UTF-8"),
                        jsonOf(*changed.map { (k, v) -> k to v }.toTypedArray()))
                    if (!r.b("ok")) throw IllegalStateException(r.s("error").ifBlank { "Couldn't save it" })
                }
            }) { Text("Save") } },
            dismissButton = { TextButton(onClick = { editing = null }) { Text("Cancel") } })
    }
    if (adding) {
        var kind by remember { mutableStateOf("login") }
        val vals = remember { mutableStateMapOf<String, String>() }
        AlertDialog(onDismissRequest = { adding = false }, title = { Text("Add to vault") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        VAULT_FORMS.keys.forEach { k ->
                            FilterChip(selected = kind == k, onClick = { kind = k; vals.clear() }, label = { Text(VAULT_TYPE[k] ?: k) })
                        }
                    }
                    VAULT_FORMS.getValue(kind).forEach { (key, label, secret) ->
                        OutlinedTextField(vals[key].orEmpty(), { vals[key] = it }, label = { Text(label) }, singleLine = true,
                            visualTransformation = if (secret) PasswordVisualTransformation() else androidx.compose.ui.text.input.VisualTransformation.None,
                            modifier = Modifier.fillMaxWidth())
                    }
                    if (kind == "card") Text("The security code (CVC) is never stored — you type it at checkout.", style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                }
            },
            confirmButton = { TextButton(onClick = {
                actions.run("Saved to the vault", after = { adding = false; data.reload() }) { api ->
                    val r = api.post("/api/vault", jsonOf("type" to kind, *vals.map { (k, v) -> k to v }.toTypedArray()))
                    if (!r.b("ok")) throw IllegalStateException(r.s("error").ifBlank { "Couldn't save it" })
                }
            }) { Text("Save") } },
            dismissButton = { TextButton(onClick = { adding = false }) { Text("Cancel") } })
    }
    deleting?.let { h ->
        ConfirmDialog("Delete $h?", "The assistant can no longer fill it. This can't be undone.", "Delete", destructive = true,
            onConfirm = { actions.run("Deleted", after = { data.reload() }) { it.delete("/api/vault?handle=" + java.net.URLEncoder.encode(h, "UTF-8")) }; deleting = null },
            onDismiss = { deleting = null })
    }
}

// ── Checkpoints ───────────────────────────────────────────────────────────────

@Composable
private fun CheckpointsSettings(nav: Nav) {
    val actions = rememberActions()
    val data = rememberLoaded { it.get("/api/checkpoints") }
    var restore by remember { mutableStateOf<JsonObject?>(null) }
    SubScreen("Checkpoints", nav) {
        Body(data) { d ->
            val items = d.objs("items")
            val st = d.o("status")
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item { Hint("Before the agent changes a file it saves a checkpoint. ${st.i("count")} saved (${st.d("total_mb") ?: 0.0} MB of ${st.i("max_total_mb")} MB), kept ${st.i("max_age_days")} days.") }
                if (items.isEmpty()) item { EmptyState(T.History, "No checkpoints", "They appear when the agent edits files.") }
                items(items, key = { it.s("id") }) { c ->
                    ListRow(c.s("summary").ifBlank { c.s("path").ifBlank { c.s("id") } }, listOf(relativeTime(parseTime(c.s("created_at"))), c.s("tool")).filter { it.isNotBlank() }.joinToString(" · "),
                        T.History, trailing = { TextButton(onClick = { restore = c }) { Text("Restore") } })
                }
            }
        }
    }
    restore?.let { c ->
        ConfirmDialog("Restore this checkpoint?", "Files go back to how they were before that change.", "Restore",
            onConfirm = { actions.run("Restored", after = { data.reload() }) { it.post("/api/checkpoints/${c.s("id")}/restore") } }, onDismiss = { restore = null })
    }
}

// ── Learning (self-review + nudges) ─────────────────────────────────────────

@Composable
private fun LearningSettings(nav: Nav) {
    val actions = rememberActions()
    val t = NammaTheme.tokens
    val data = rememberLoaded { api -> api.get("/api/learning_settings") to api.get("/api/self_review") }
    fun saveL(patch: Map<String, Any?>) = actions.run(after = { data.reload() }) { it.post("/api/learning_settings", jsonOf("settings" to patch)) }
    SubScreen("Learning", nav) {
        Body(data) { (s, review) ->
            val sr = s.o("self_review"); val ln = s.o("learning")
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item { SectionLabel("Weekly self-review") }
                item {
                    RowGroup {
                        ToggleRow("Run the review every week and deliver the report", sr.b("enabled")) { saveL(mapOf("self_review" to mapOf("enabled" to it))) }
                        ChoiceRow("Day", listOf("0" to "Monday", "1" to "Tuesday", "2" to "Wednesday", "3" to "Thursday", "4" to "Friday", "5" to "Saturday", "6" to "Sunday"),
                            sr.i("weekday").toString()) { saveL(mapOf("self_review" to mapOf("weekday" to it.toInt()))) }
                    }
                }
                item { DeskButton("Run a review now", ghost = true, icon = T.PlayerPlay, modifier = Modifier.padding(16.dp)) { actions.run("Review started", after = { data.reload() }) { it.post("/api/self_review/run") } } }
                val proposals = review.objs("proposals").filter { it.s("status").ifBlank { "pending" } == "pending" }
                if (proposals.isNotEmpty()) {
                    item { SectionLabel("Proposals") }
                    items(proposals, key = { "pr" + it.s("id") }) { p ->
                        ListRow(p.s("title").ifBlank { p.s("summary") }, p.s("detail").ifBlank { p.s("rationale") }, T.Sparkles, maxSubtitleLines = 3, trailing = {
                            Row {
                                IconButton(onClick = { actions.run(after = { data.reload() }) { it.post("/api/self_review/proposals/${p.s("id")}/accept") } }) { Icon(T.Check, "Accept", tint = t.success) }
                                IconButton(onClick = { actions.run(after = { data.reload() }) { it.post("/api/self_review/proposals/${p.s("id")}/reject") } }) { Icon(T.X, "Reject", tint = t.danger) }
                            }
                        })
                    }
                }
                item { SectionLabel("Learning Room") }
                item {
                    RowGroup {
                        ToggleRow("Tell me over messaging when I complete a module", ln.b("notify_progress", true)) { saveL(mapOf("learning" to mapOf("notify_progress" to it))) }
                        NumberRow("Nudge me about idle topics after (days)", ln.d("nudge_after_days") ?: 3.0, decimals = true) { saveL(mapOf("learning" to mapOf("nudge_after_days" to it))) }
                    }
                }
            }
        }
    }
}

// ── Status / About ─────────────────────────────────────────────────────────

@Composable
private fun StatusSettings(nav: Nav) {
    val t = NammaTheme.tokens
    val data = rememberLoaded { it.get("/api/status") }
    SubScreen("Status", nav) {
        Body(data) { st ->
            val rows = listOf(
                Triple("Memory writer", st.o("memory").i("pending_writes") >= 0, "${st.o("memory").i("pending_writes")} pending writes"),
                Triple("Consolidator", st.o("memory").b("consolidator_running"), st.o("memory").s("last_consolidation").take(40)),
                Triple("Routines", st.o("routines").b("runner_running"), "${st.o("routines").i("enabled")}/${st.o("routines").i("total")} on"),
                Triple("Watchers", st.o("watchers").b("runner_running"), "${st.o("watchers").i("enabled")}/${st.o("watchers").i("total")} on"),
                Triple("Background tasks", st.o("background_tasks").i("running") > 0, "${st.o("background_tasks").i("running")} running · ${st.o("background_tasks").i("queued")} queued"),
                Triple("Self-review", st.o("self_review").b("runner_running"), "${st.o("self_review").i("pending_proposals")} proposals"),
                Triple("Reminders", st.o("reminders").b("running"), if (st.o("reminders").b("enabled")) "on" else "off"),
                Triple("Learning nudges", st.o("learning_nudger").b("running"), ""),
                Triple("Comms gateway", st.o("comms").b("running"), st.o("comms").a("available").strings().joinToString(", ")),
            )
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item {
                    RowGroup {
                        rows.forEach { (label, on, detail) ->
                            ListRow(label, detail.ifBlank { null }, leading = { StatusDot(if (on) OnlineGreen else t.fgSubtle) })
                        }
                    }
                }
                val usage = st.o("usage").o("total")
                item { SectionLabel("Usage") }
                item { RowGroup { ListRow("${usage.i("turns")} turns", "%,d tokens · %,d cached".format(usage.i("tokens"), usage.i("cached")), T.ChartLine) } }
            }
        }
    }
}

@Composable
private fun AboutSettings(nav: Nav) {
    val app = LocalApp.current
    val config by app.config.collectAsState()
    SubScreen("About", nav) {
        LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
            item {
                Column(Modifier.fillMaxWidth().padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Medallion(88.dp, solid = true)
                    Spacer(Modifier.size(14.dp))
                    Text(app.assistantName, style = MaterialTheme.typography.headlineSmall)
                    Text("Your personal agent", style = MaterialTheme.typography.bodyMedium, color = NammaTheme.tokens.fgMuted)
                }
            }
            item {
                RowGroup {
                    ListRow("Android app", BuildConfig.VERSION_NAME, T.DeviceMobile)
                    ListRow("Agent", config?.s("version")?.ifBlank { null } ?: "—", T.Server)
                    ListRow("Model", config?.s("model")?.ifBlank { null } ?: "—", T.Cpu)
                }
            }
        }
    }
}

@Suppress("unused")
private val keepTouch = TouchTarget
