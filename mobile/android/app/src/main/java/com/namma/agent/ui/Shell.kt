package com.namma.agent.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.spring
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Stable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.layout.layout
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.namma.agent.LocalApp
import com.namma.agent.data.LinkState
import com.namma.agent.data.b
import com.namma.agent.data.objs
import com.namma.agent.data.parseTime
import com.namma.agent.data.relativeTime
import com.namma.agent.data.s
import com.namma.agent.ui.components.BadgeStack
import com.namma.agent.ui.components.ChromeCircle
import com.namma.agent.ui.components.ConfirmDialog
import com.namma.agent.ui.components.GapDivider
import com.namma.agent.ui.components.NammaOrb
import com.namma.agent.ui.components.OnlineGreen
import com.namma.agent.ui.components.OrbMood
import com.namma.agent.ui.components.PillButton
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.components.ServiceBadge
import com.namma.agent.ui.components.StatusDot
import com.namma.agent.ui.components.T
import com.namma.agent.ui.components.TextInputDialog
import com.namma.agent.ui.components.pressScale
import com.namma.agent.ui.components.rememberTick
import com.namma.agent.ui.screens.SettingsHub
import androidx.navigation.compose.composable
import com.namma.agent.ui.components.TabPage
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

/** What the home conversation is doing, so the orb can show it. */
@Stable
class OrbSignal {
    var mood by mutableStateOf(OrbMood.Idle)
    var level by mutableFloatStateOf(0f)
}

// ── The drawer: your chats and the places that aren't tabs ──────────────────

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun ChatDrawer(
    current: String?, onOpen: (String) -> Unit, onNew: () -> Unit, onPlace: (String) -> Unit,
    places: List<Triple<String, String, ImageVector>>, reloadKey: Any?,
) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val link by app.link.collectAsState()
    val linkState = link?.socket?.state?.collectAsState()?.value ?: LinkState.Offline
    // Refresh in place when asked (opening the drawer): keying the loader on
    // reloadKey would start from empty and rebuild the list mid-slide.
    val data = rememberLoaded { it.get("/api/sessions").objs("sessions") }
    val firstKey = remember { reloadKey }
    LaunchedEffect(reloadKey) { if (reloadKey != firstKey) data.reload() }
    val actions = rememberActions()
    var query by rememberSaveable { mutableStateOf("") }
    var deleting by remember { mutableStateOf<JsonObject?>(null) }
    val tick = rememberTick()
    Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().padding(start = 14.dp, end = 10.dp)) {
        Row(Modifier.fillMaxWidth().padding(start = 6.dp, top = 18.dp, bottom = 14.dp), verticalAlignment = Alignment.CenterVertically) {
            NammaOrb(36.dp, disc = false)
            Spacer(Modifier.width(10.dp))
            Column(Modifier.weight(1f)) {
                Text(app.assistantName, style = MaterialTheme.typography.titleLarge.copy(fontSize = 21.sp), maxLines = 1, overflow = TextOverflow.Ellipsis)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    StatusDot(when (linkState) { LinkState.Online -> OnlineGreen; LinkState.Unauthorized -> t.danger; else -> t.fgSubtle }, Modifier.size(6.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(when (linkState) { LinkState.Online -> if (link?.isDevice == true) "On this phone" else "Connected"; LinkState.Connecting -> "Connecting…"; else -> "Offline" },
                        style = MaterialTheme.typography.labelMedium, color = t.fgMuted)
                }
            }
        }
        Box(Modifier.fillMaxWidth().height(1.dp).background(t.border.copy(alpha = 0.6f)))
        Spacer(Modifier.height(10.dp))
        DrawerRow("New chat", T.Pencil, selected = current == null) { tick(false); onNew() }
        // Search, as a soft pill.
        Row(Modifier.fillMaxWidth().padding(vertical = 8.dp).height(46.dp).clip(CircleShape)
            .background(t.surface).padding(horizontal = 14.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(T.Search, null, Modifier.size(18.dp), tint = t.fgSubtle)
            Spacer(Modifier.width(10.dp))
            Box(Modifier.weight(1f)) {
                if (query.isEmpty()) Text("Search chats", style = MaterialTheme.typography.bodyLarge, color = t.fgSubtle)
                BasicTextField(query, { query = it }, singleLine = true, textStyle = MaterialTheme.typography.bodyLarge.copy(color = t.fg),
                    cursorBrush = SolidColor(t.fg), modifier = Modifier.fillMaxWidth().semantics { contentDescription = "Search chats" })
            }
        }
        val list = data.value.orEmpty()
        val q = query.trim().lowercase()
        val shown = if (q.isEmpty()) list else list.filter { (it.s("title") + " " + it.s("summary")).lowercase().contains(q) }
        LazyColumn(Modifier.weight(1f), contentPadding = PaddingValues(bottom = 12.dp)) {
            item { Text("Recent", style = MaterialTheme.typography.labelLarge, color = t.fgSubtle, modifier = Modifier.padding(start = 10.dp, top = 10.dp, bottom = 6.dp)) }
            if (shown.isEmpty()) item {
                Text(if (data.loading) "Loading…" else if (list.isEmpty()) "No conversations yet." else "No chats match.",
                    style = MaterialTheme.typography.bodyMedium, color = t.fgMuted, modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp))
            }
            items(shown, key = { it.s("id") }) { s ->
                val sel = s.s("id") == current
                val source = remember { MutableInteractionSource() }
                Column(
                    Modifier.fillMaxWidth().padding(vertical = 2.dp).pressScale(source, 0.97f).clip(RoundedCornerShape(18.dp))
                        .then(if (sel) Modifier.background(t.surface).border(1.dp, t.border, RoundedCornerShape(18.dp)) else Modifier)
                        .semantics { selected = sel }
                        .combinedClickable(source, indication = androidx.compose.material3.ripple(), onClickLabel = "Open chat",
                            onLongClickLabel = "Delete chat", onLongClick = { tick(true); deleting = s }) { tick(false); onOpen(s.s("id")) }
                        .padding(horizontal = 14.dp, vertical = 10.dp),
                ) {
                    Text(s.s("title").ifBlank { "Untitled chat" }, style = MaterialTheme.typography.bodyLarge.copy(fontWeight = if (sel) FontWeight.SemiBold else FontWeight.Normal),
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(relativeTime(parseTime(s.s("updated_at"))), style = MaterialTheme.typography.labelMedium, color = t.fgSubtle)
                }
            }
        }
        Box(Modifier.fillMaxWidth().height(1.dp).background(t.border.copy(alpha = 0.6f)))
        Spacer(Modifier.height(6.dp))
        places.forEach { (route, label, icon) -> DrawerRow(label, icon, selected = false) { tick(false); onPlace(route) } }
        Spacer(Modifier.height(8.dp))
    }
    deleting?.let { s ->
        ConfirmDialog("Delete this chat?", "“${s.s("title").ifBlank { "Untitled chat" }}” is removed from your agent. This can't be undone.", "Delete", destructive = true,
            onConfirm = { actions.run("Chat deleted", after = { data.reload(); if (s.s("id") == current) onNew() }) { it.delete("/api/sessions/${s.s("id")}") } },
            onDismiss = { deleting = null })
    }
}

@Composable
private fun DrawerRow(label: String, icon: ImageVector, selected: Boolean, onClick: () -> Unit) {
    val t = NammaTheme.tokens
    val source = remember { MutableInteractionSource() }
    Row(
        Modifier.fillMaxWidth().heightIn(min = 52.dp).pressScale(source, 0.97f).clip(RoundedCornerShape(18.dp))
            .then(if (selected) Modifier.background(t.surface).border(1.dp, t.border, RoundedCornerShape(18.dp)) else Modifier)
            .clickable(source, indication = androidx.compose.material3.ripple(), role = Role.Button) { onClick() }
            .padding(horizontal = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, Modifier.size(21.dp), tint = t.fg)
        Spacer(Modifier.width(14.dp))
        Text(label, style = MaterialTheme.typography.bodyLarge.copy(fontSize = 17.sp))
    }
}

// ── The orb's page: what the assistant can use ──────────────────────────────

@Composable
fun AbilitiesPage(signal: OrbSignal, onClose: () -> Unit, onGo: (String) -> Unit) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val link by app.link.collectAsState()
    val config by app.config.collectAsState()
    val onDevice = link?.isDevice == true
    val name = app.assistantName
    val data = rememberLoaded { it.get("/api/connectors").objs("connectors") }
    val list = data.value.orEmpty()
    val connected = list.filter { it.b("connected") }
    val available = list.filter { !it.b("connected") && !it.b("needs_client") }.ifEmpty { list.filter { !it.b("connected") } }
    val opened = com.namma.agent.ui.components.LocalPourProgress.current
    Box(Modifier.fillMaxSize().background(t.bg)) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 40.dp)) {
        // Room for the fixed top row: the orb stays in its own spot, as it is in the bar.
        item { Spacer(Modifier.fillMaxWidth().statusBarsPadding().height(76.dp)) }
        item {
            // The name and model rise up under the orb as the page opens.
            Column(Modifier.fillMaxWidth().padding(top = 4.dp, bottom = 6.dp).graphicsLayer {
                val v = opened()
                translationY = (1f - v) * 72.dp.toPx()
            }, horizontalAlignment = Alignment.CenterHorizontally) {
                Text(name, style = MaterialTheme.typography.headlineMedium.copy(fontWeight = FontWeight.SemiBold), textAlign = TextAlign.Center,
                    modifier = Modifier.semantics { heading() })
                val model = config?.s("model").orEmpty()
                val where = if (onDevice) "on this phone" else link?.profile?.displayName.orEmpty()
                val line = listOf(model, where).filter { it.isNotBlank() }.joinToString(" · ")
                if (line.isNotBlank()) Text(line, style = MaterialTheme.typography.bodyMedium, color = t.fgMuted, textAlign = TextAlign.Center,
                    maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(horizontal = 32.dp, vertical = 4.dp))
            }
        }
        item { SectionLabel("What $name can use") }
        item {
            val rows = buildList {
                add(Cap("Connectors", if (connected.isEmpty()) "Sign in once to Google, Microsoft and more" else "${connected.size} connected",
                    "settings/connectors", T.Link, connected.map { it.s("title") }))
                if (onDevice) add(Cap("Phone tools", "What it can do on this phone, and what asks first", "settings/tools", T.DeviceMobile))
                else add(Cap("Tools", "Groups of tools it may use", "settings/toolsets", T.Tool))
                add(Cap("Skills", "Procedures it has learned", "settings/skills", T.Sparkles))
                add(Cap("MCP servers", "Remote tool servers", "settings/mcp", T.Plug))
                add(Cap("Memory", "What it remembers about you", "memory", T.Brain))
                if (onDevice) add(Cap("This phone", "Sound, photos, apps and notifications", "settings/phone", T.Bolt))
            }
            CapGroup(rows, onGo)
        }
        if (available.isNotEmpty()) {
            item {
                Row(Modifier.fillMaxWidth().padding(end = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.weight(1f)) { SectionLabel("Suggested") }
                    Row(Modifier.padding(top = 14.dp).clip(CircleShape).clickable(role = Role.Button) { onGo("settings/connectors") }
                        .padding(horizontal = 10.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                        Icon(T.Search, null, Modifier.size(17.dp), tint = t.fgMuted)
                        Spacer(Modifier.width(6.dp))
                        Text("All connectors", style = MaterialTheme.typography.bodyLarge.copy(fontSize = 15.sp), color = t.fgMuted)
                    }
                }
            }
            item {
                Column(Modifier.fillMaxWidth().padding(horizontal = 14.dp).clip(RoundedCornerShape(22.dp))) {
                    available.take(6).forEachIndexed { i, c ->
                        if (i > 0) GapDivider()
                        Row(Modifier.fillMaxWidth().background(t.surface).padding(horizontal = 16.dp, vertical = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                            ServiceBadge(c.s("title"), 38.dp)
                            Spacer(Modifier.width(14.dp))
                            Column(Modifier.weight(1f)) {
                                Text(c.s("title"), style = MaterialTheme.typography.bodyLarge.copy(fontSize = 17.sp))
                                val d = c.s("description")
                                if (d.isNotBlank()) Text(d, style = MaterialTheme.typography.bodySmall, color = t.fgMuted, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            }
                            Spacer(Modifier.width(10.dp))
                            PillButton("Connect") { onGo("settings/connectors:" + android.net.Uri.encode(c.s("id"))) }
                        }
                    }
                }
            }
        }
        item { Spacer(Modifier.navigationBarsPadding()) }
    }
    // The fixed top row: Close on the left; the orb (drawn by the pour, never moved) in the middle.
    Box(Modifier.fillMaxWidth().background(t.bg).statusBarsPadding().padding(horizontal = 14.dp, vertical = 6.dp).height(64.dp)) {
        ChromeCircle(T.ArrowLeft, "Close", Modifier.align(Alignment.CenterStart), onClick = onClose)
    }
    }
}

private data class Cap(val title: String, val sub: String, val route: String, val icon: ImageVector, val badges: List<String> = emptyList())

@Composable
private fun CapGroup(rows: List<Cap>, onGo: (String) -> Unit) {
    val t = NammaTheme.tokens
    Column(Modifier.fillMaxWidth().padding(horizontal = 14.dp).clip(RoundedCornerShape(22.dp))) {
        rows.forEachIndexed { i, c ->
            if (i > 0) GapDivider()
            val source = remember { MutableInteractionSource() }
            Row(
                Modifier.fillMaxWidth().background(t.surface)
                    .clickable(source, indication = androidx.compose.material3.ripple(), role = Role.Button, onClickLabel = "Open ${c.title}") { onGo(c.route) }
                    .padding(start = 20.dp, end = 14.dp, top = 14.dp, bottom = 14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(Modifier.weight(1f)) {
                    Text(c.title, style = MaterialTheme.typography.bodyLarge.copy(fontSize = 18.sp))
                    Text(c.sub, style = MaterialTheme.typography.bodyMedium, color = t.fgMuted, maxLines = 2, overflow = TextOverflow.Ellipsis)
                }
                Spacer(Modifier.width(10.dp))
                if (c.badges.isNotEmpty()) BadgeStack(c.badges, 30.dp)
                else Box(Modifier.size(46.dp).clip(CircleShape).background(if (t.dark) Color(0xFF111111) else t.bg), contentAlignment = Alignment.Center) {
                    Icon(c.icon, null, Modifier.size(22.dp), tint = t.fg)
                }
                Spacer(Modifier.width(8.dp))
                Icon(T.ChevronRight, null, Modifier.size(18.dp), tint = t.fgSubtle)
            }
        }
    }
}

// ── Settings as a sheet ─────────────────────────────────────────────────────

/**
 * Settings rise as a sheet over the app (the page behind sinks back a little).
 * Drag the handle down, or tap Done, to put it away.
 */
@Composable
fun SettingsSheet(visible: Boolean, pos: androidx.compose.animation.core.Animatable<Float, androidx.compose.animation.core.AnimationVector1D>, nav: Nav, onDismiss: () -> Unit, away: Boolean = false, target: Pair<Int, String>? = null) {
    val t = NammaTheme.tokens
    val density = LocalDensity.current
    val scope = rememberCoroutineScope()
    val drag = remember { Animatable(0f) }
    val tick = rememberTick()
    // While a page outside Settings is open (a chat, the inbox) the sheet stays
    // composed (scroll kept), just faded and unplaced, so coming back never
    // replays the slide-up.
    val awayFade by androidx.compose.animation.core.animateFloatAsState(if (away) 0f else 1f,
        androidx.compose.animation.core.tween(if (away) 160 else 240, delayMillis = if (away) 0 else 60), label = "sheetAway")
    // Built on first open, then kept built while hidden (just unplaced): every
    // later open is pure movement, with no frame spent composing Settings.
    val shown = pos
    var built by remember { mutableStateOf(false) }
    if (visible) built = true
    // Settings has its own back stack inside the sheet: a page opens over the
    // list (out of the row you tapped) and Back folds it into the list that's
    // really there underneath.
    val inner = androidx.navigation.compose.rememberNavController()
    val innerNav = remember(inner, nav) {
        Nav(inner, outer = nav, onExit = onDismiss,
            local = { it.startsWith("automations/") || it.startsWith("automation-run/") })
    }
    // While the sheet is out of sight (a page from it is open on the main stack),
    // its pages don't listen for Back: Back belongs to what you're looking at.
    val lifecycleOwner = androidx.lifecycle.compose.LocalLifecycleOwner.current
    val parkedBack = remember(lifecycleOwner) {
        object : androidx.activity.OnBackPressedDispatcherOwner {
            override val lifecycle get() = lifecycleOwner.lifecycle
            override val onBackPressedDispatcher = androidx.activity.OnBackPressedDispatcher()
        }
    }
    val liveBack = androidx.activity.compose.LocalOnBackPressedDispatcherOwner.current
    // Back on the list: the sheet follows the back swipe down, and lets go
    // either way. (A page inside it is popped by its own NavHost first.)
    androidx.activity.compose.PredictiveBackHandler(enabled = visible && !away) { events ->
        try {
            events.collect { e -> shown.snapTo(1f - e.progress) }
            onDismiss()
        } catch (c: kotlin.coroutines.cancellation.CancellationException) {
            scope.launch { shown.animateTo(1f, com.namma.agent.ui.components.pushSpring()) }
            throw c
        }
    }
    androidx.compose.runtime.LaunchedEffect(visible) {
        // One spring each way, like an iOS sheet: no bounce, no fade. It starts
        // after the first frame, so building the sheet never eats its opening.
        if (visible) { drag.snapTo(0f); androidx.compose.runtime.withFrameNanos { }; shown.animateTo(1f, com.namma.agent.ui.components.pushSpring()) }
        else {
            shown.animateTo(0f, com.namma.agent.ui.components.pushSpring())
            // Put away: the next open starts at the list.
            runCatching { toHub(inner) }
        }
    }
    if (!built) return
    // Opened at a page (the connectors button, a link): show that page.
    androidx.compose.runtime.LaunchedEffect(target) {
        val section = target?.second ?: return@LaunchedEffect
        runCatching {
            // Opened straight at a page (Connectors from the chat, a link): that page is
            // the sheet's only page, so Back closes Settings and lands where you were.
            if (section.isNotBlank()) inner.navigate("settings/$section") { popUpTo(inner.graph.id) { inclusive = true } }
            else toHub(inner)
        }
    }
    val state = rememberDraggableState { d -> scope.launch { drag.snapTo((drag.value + d).coerceAtLeast(0f)) } }
    Box(Modifier.fillMaxSize()
        .layout { m, c ->
            val pl = m.measure(c)
            layout(pl.width, pl.height) {
                val v = shown.value
                if (v > 0.001f && (!away || awayFade > 0.01f)) pl.placeWithLayer(0, 0) {
                    translationY = (1f - v) * pl.height
                    alpha = awayFade
                }
            }
        }
        .statusBarsPadding().padding(top = 10.dp)) {
        Box(
            Modifier.fillMaxSize()
                .graphicsLayer { translationY = drag.value }
                .clip(RoundedCornerShape(topStart = 30.dp, topEnd = 30.dp))
                .background(t.bg)
                .then(if (!t.dark) Modifier.border(1.dp, t.border, RoundedCornerShape(topStart = 30.dp, topEnd = 30.dp)) else Modifier),
        ) {
            CompositionLocalProvider(
                com.namma.agent.ui.components.LocalOrbsAwake provides visible,
                androidx.activity.compose.LocalOnBackPressedDispatcherOwner provides (if ((away || !visible) || liveBack == null) parkedBack else liveBack),
            ) {
            androidx.navigation.compose.NavHost(
                inner, startDestination = "hub",
                enterTransition = { androidx.compose.animation.EnterTransition.None },
                exitTransition = { androidx.compose.animation.ExitTransition.KeepUntilTransitionsFinished },
                popEnterTransition = { androidx.compose.animation.EnterTransition.None },
                popExitTransition = { androidx.compose.animation.ExitTransition.KeepUntilTransitionsFinished },
            ) {
                composable("hub") {
                    TabPage {
                        Column(Modifier.fillMaxSize().background(t.bg)) {
                            // Handle + header: the drag zone.
                            Column(Modifier.fillMaxWidth().draggable(state, Orientation.Vertical, onDragStopped = { v ->
                                val far = with(density) { 120.dp.toPx() }
                                if (drag.value > far || v > 1600f) { tick(false); onDismiss() }
                                else scope.launch { drag.animateTo(0f, spring(dampingRatio = 0.7f, stiffness = 500f)) }
                            })) {
                                Box(Modifier.align(Alignment.CenterHorizontally).padding(top = 10.dp).size(40.dp, 5.dp).clip(CircleShape).background(t.fgSubtle.copy(alpha = 0.45f)))
                                Box(Modifier.fillMaxWidth().height(64.dp).padding(horizontal = 14.dp)) {
                                    Text("Settings", style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold, fontSize = 19.sp),
                                        modifier = Modifier.align(Alignment.Center).semantics { heading() })
                                    Box(Modifier.align(Alignment.CenterEnd).clip(CircleShape).background(t.chrome)
                                        .border(1.dp, if (t.dark) Color.White.copy(alpha = 0.06f) else t.border, CircleShape)
                                        .clickable(role = Role.Button, onClickLabel = "Close settings") { tick(false); onDismiss() }
                                        .padding(horizontal = 18.dp, vertical = 10.dp)) {
                                        Text("Done", style = MaterialTheme.typography.labelLarge.copy(fontSize = 16.sp, fontWeight = FontWeight.SemiBold))
                                    }
                                }
                            }
                            Box(Modifier.weight(1f)) { SettingsHub(innerNav, sheet = true) }
                        }
                    }
                }
                // Routines → All activity (and a run) open inside the sheet: Back returns to Routines.
                push(inner, "automations/{kind}/{id}") { e ->
                    com.namma.agent.ui.screens.AutomationHistoryScreen(e.arguments?.getString("kind").orEmpty(), e.arguments?.getString("id").orEmpty(), innerNav)
                }
                push(inner, "automation-run/{id}") { e -> com.namma.agent.ui.screens.AutomationRunScreen(e.arguments?.getString("id").orEmpty(), innerNav) }
                push(inner, "settings/{section}") { e ->
                    Box(Modifier.fillMaxSize().background(t.bg)) {
                        com.namma.agent.ui.screens.SettingsSection(e.arguments?.getString("section").orEmpty(), innerNav)
                    }
                }
            }
            }
        }
    }
}

/** Back to the Settings list (rebuilt if the sheet was opened straight at a page). */
private fun toHub(inner: androidx.navigation.NavHostController) {
    if (!inner.popBackStack("hub", inclusive = false))
        inner.navigate("hub") { popUpTo(inner.graph.id) { inclusive = true } }
}

/** "You": your name for the account badge (kept on this phone only). */
@Composable
fun OwnerRow() {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val scope = rememberCoroutineScope()
    val owner by app.store.ownerName.collectAsState(initial = "")
    var editing by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().padding(horizontal = 14.dp).clip(RoundedCornerShape(22.dp)).background(t.surface)
        .clickable(role = Role.Button, onClickLabel = "Change your name") { editing = true }.padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(42.dp).clip(CircleShape).background(if (t.dark) Color(0xFF111111) else t.bg), contentAlignment = Alignment.Center) {
            val ini = com.namma.agent.ui.components.initialsOf(owner)
            if (ini.isNotBlank()) Text(ini, fontWeight = FontWeight.SemiBold, fontSize = 16.sp) else Icon(T.UserCircle, null, tint = t.fg)
        }
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Text(owner.ifBlank { "Add your name" }, style = MaterialTheme.typography.bodyLarge.copy(fontSize = 17.sp))
            Text("For your badge at the top. Stays on this phone.", style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
        }
        Icon(T.Pencil, null, Modifier.size(18.dp), tint = t.fgSubtle)
    }
    if (editing) TextInputDialog("Your name", "Name", owner, onConfirm = { n -> scope.launch { app.store.setOwnerName(n) } }, onDismiss = { editing = false })
}
