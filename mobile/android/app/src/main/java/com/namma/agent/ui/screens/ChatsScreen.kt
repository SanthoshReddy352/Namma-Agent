package com.namma.agent.ui.screens

import androidx.compose.animation.animateColorAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SwipeToDismissBox
import androidx.compose.material3.SwipeToDismissBoxValue
import androidx.compose.material3.Text
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.material3.rememberSwipeToDismissBoxState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.namma.agent.LocalApp
import com.namma.agent.data.LinkState
import com.namma.agent.data.jsonOf
import com.namma.agent.data.objs
import com.namma.agent.data.parseTime
import com.namma.agent.data.relativeTime
import com.namma.agent.data.s
import com.namma.agent.ui.Nav
import com.namma.agent.ui.Refreshable
import com.namma.agent.ui.chat.DeskButton
import com.namma.agent.ui.components.ErrorState
import com.namma.agent.ui.components.LoadingState
import com.namma.agent.ui.components.Medallion
import com.namma.agent.ui.components.OnlineGreen
import com.namma.agent.ui.components.PersonaCoin
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.components.StatusDot
import com.namma.agent.ui.components.T
import com.namma.agent.ui.rememberActions
import com.namma.agent.ui.rememberLoaded
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.serialization.json.JsonObject

/** The desktop sidebar as a phone home: brand, New chat, search, recent chats, persona coins. */
@Composable
fun ChatsScreen(nav: Nav) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val link by app.link.collectAsState()
    val linkState = link?.socket?.state?.collectAsState()?.value ?: LinkState.Offline
    val data = rememberLoaded { it.get("/api/sessions").objs("sessions") }
    val personas = rememberLoaded { it.get("/api/personas") }
    val actions = rememberActions()
    var query by rememberSaveable { mutableStateOf("") }
    val name = app.assistantName

    Column(Modifier.fillMaxSize().statusBarsPadding()) {
        // Brand header (Sidebar.jsx): the coin, the name in serif, "Your personal agent".
        Row(Modifier.fillMaxWidth().padding(start = 18.dp, end = 8.dp, top = 12.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            Medallion(40.dp, glow = false, contentDescription = name)
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(name, style = MaterialTheme.typography.titleLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.clearAndSetSemantics {
                    contentDescription = when (linkState) { LinkState.Online -> "Connected"; LinkState.Connecting -> "Connecting"; LinkState.Unauthorized -> "This phone was unlinked"; else -> "Offline" }
                }) {
                    StatusDot(when (linkState) { LinkState.Online -> OnlineGreen; LinkState.Unauthorized -> t.danger; else -> t.fgSubtle }, Modifier.size(7.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(when (linkState) { LinkState.Online -> "Your personal agent"; LinkState.Connecting -> "Connecting…"; else -> "Offline" },
                        style = MaterialTheme.typography.labelMedium, color = t.fgMuted)
                }
            }
            // Phase 20: your tasks, follow-ups and commitments (a server's; not on-device).
            if (link?.isDevice != true) {
                IconButton(onClick = { nav.go("tasks") }) { Icon(T.ListCheck, "Tasks", tint = t.fgMuted) }
            }
            IconButton(onClick = { nav.go("inbox") }) { Icon(T.Bell, "Notifications from your agent", tint = t.fgMuted) }
        }
        DeskButton("New chat", icon = T.Pencil, modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp)) { nav.chat() }
        TextField(
            value = query, onValueChange = { query = it }, singleLine = true,
            placeholder = { Text("Search chats…", color = t.fgSubtle) },
            leadingIcon = { Icon(T.Search, null, Modifier.size(18.dp), tint = t.fgSubtle) },
            shape = RoundedCornerShape(10.dp),
            colors = TextFieldDefaults.colors(
                focusedIndicatorColor = Color.Transparent, unfocusedIndicatorColor = Color.Transparent,
                focusedContainerColor = t.surface.copy(alpha = 0.9f), unfocusedContainerColor = t.surface.copy(alpha = 0.9f),
            ),
            modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp),
        )
        Refreshable(data, Modifier.weight(1f)) {
            val list = data.value
            when {
                data.loading && list == null -> LoadingState()
                data.error != null && list == null -> ErrorState(data.error!!, { data.reload() })
                else -> {
                    val q = query.trim().lowercase()
                    val shown = list.orEmpty().let { l -> if (q.isEmpty()) l else l.filter { (it.s("title") + " " + it.s("summary")).lowercase().contains(q) } }
                    LazyColumn(contentPadding = PaddingValues(bottom = 180.dp)) {
                        item { SectionLabel("Recent") }
                        if (shown.isEmpty()) item {
                            Text(if (list.isNullOrEmpty()) "No conversations yet." else "No chats match.", style = MaterialTheme.typography.bodyMedium,
                                color = t.fgMuted, modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
                        }
                        items(shown, key = { it.s("id") }) { s ->
                            SessionRow(s, onOpen = { nav.chat(s.s("id")) }, onDelete = {
                                actions.run("Chat deleted", after = { data.reload() }) { it.delete("/api/sessions/${s.s("id")}") }
                            })
                        }
                        // The persona coin row at the bottom of the desktop sidebar.
                        val p = personas.value
                        if (p != null && p.objs("personas").size > 1) {
                            item { SectionLabel("Persona") }
                            item {
                                Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                                    p.objs("personas").forEach { pp ->
                                        Box(Modifier.clip(CircleShape).clickable(onClickLabel = "Use ${pp.s("name")}") {
                                            actions.run("${pp.s("name")} is now active", after = { personas.reload(); app.refreshConfig() }) {
                                                it.post("/api/persona", jsonOf("id" to pp.s("id")))
                                            }
                                        }) { PersonaCoin(pp.s("id"), pp.s("name"), 42.dp, portrait = pp.s("portrait"), active = pp.s("id") == p.s("active")) }
                                    }
                                    Box(Modifier.size(42.dp).clip(CircleShape).background(t.surface).clickable(onClickLabel = "Manage personas") { nav.settings("persona") },
                                        contentAlignment = Alignment.Center) { Icon(T.Plus, "Manage personas", tint = t.fgMuted) }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SessionRow(s: JsonObject, onOpen: () -> Unit, onDelete: () -> Unit) {
    val t = NammaTheme.tokens
    val title = s.s("title").ifBlank { "Untitled chat" }
    val state = rememberSwipeToDismissBoxState(confirmValueChange = { v ->
        if (v == SwipeToDismissBoxValue.EndToStart) { onDelete(); true } else false
    })
    SwipeToDismissBox(
        state = state,
        enableDismissFromStartToEnd = false,
        backgroundContent = {
            val bg by animateColorAsState(if (state.targetValue == SwipeToDismissBoxValue.EndToStart) t.danger.copy(alpha = 0.14f) else Color.Transparent, label = "swipe")
            // Rows are see-through (the paper backdrop shows), so only draw the
            // delete affordance while the row is actually being swiped.
            if (state.dismissDirection == SwipeToDismissBoxValue.EndToStart) {
                Box(Modifier.fillMaxSize().background(bg).padding(horizontal = 24.dp), contentAlignment = Alignment.CenterEnd) {
                    Icon(T.Trash, "Delete", tint = t.danger)
                }
            }
        },
        modifier = Modifier.semantics { customActions = listOf(CustomAccessibilityAction("Delete chat") { onDelete(); true }) },
    ) {
        Row(
            Modifier.fillMaxWidth().heightIn(min = 56.dp).clickable(onClickLabel = "Open chat", onClick = onOpen).padding(horizontal = 20.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(T.Message, null, Modifier.size(18.dp), tint = t.fgSubtle)
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(title, style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
                val sub = s.s("summary").take(100)
                if (sub.isNotBlank()) Text(sub, style = MaterialTheme.typography.bodySmall, color = t.fgMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            Text(relativeTime(parseTime(s.s("updated_at"))), style = MaterialTheme.typography.labelSmall, color = t.fgSubtle)
        }
    }
}
