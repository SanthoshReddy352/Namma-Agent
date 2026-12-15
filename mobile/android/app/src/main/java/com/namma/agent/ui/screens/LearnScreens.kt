package com.namma.agent.ui.screens

import com.namma.agent.ui.components.T
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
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
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.selection.selectable
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SuggestionChip
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.namma.agent.LocalApp
import com.namma.agent.data.a
import com.namma.agent.data.d
import com.namma.agent.data.friendly
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.data.strings
import com.namma.agent.ui.LocalSnackbar
import com.namma.agent.ui.Nav
import com.namma.agent.ui.Refreshable
import com.namma.agent.ui.components.AppTopBar
import com.namma.agent.ui.components.Chip
import com.namma.agent.ui.components.ConfirmDialog
import com.namma.agent.ui.components.EmptyState
import com.namma.agent.ui.components.ErrorState
import com.namma.agent.ui.components.LoadingState
import com.namma.agent.ui.components.ScreenTitle
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.components.TextInputDialog
import com.namma.agent.ui.components.TouchTarget
import com.namma.agent.ui.rememberActions
import com.namma.agent.ui.rememberLoaded
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject

const val BUILD_PROMPT = "[build path] Design the complete learning path for this topic now at the target depth and call " +
    "set_learning_plan with 5–9 focused modules (each a title + a one-line summary). " +
    "Do not teach a module yet — just create the path, then reply with one short sentence."

fun revisePrompt(notes: String) = "[build path] Revise the learning path based on this feedback, then call set_learning_plan with the " +
    "FULL updated ordered list of modules (preserve existing modules' ids and status where they still apply): «$notes». " +
    "Do not teach a module yet — just update the path, then reply with one short sentence."

private val DEPTHS = listOf(
    "curious" to ("Curious" to "A friendly overview — intuition over detail."),
    "solid" to ("Solid" to "A working understanding you can use and explain."),
    "deep" to ("Deep" to "Thorough — the why and the edge cases."),
    "expert" to ("Expert" to "Rigorous and complete, no hand-waving."),
)

@Composable
fun LearnScreen(nav: Nav) {
    val data = rememberLoaded { it.get("/api/learning").objs("topics") }
    var creating by remember { mutableStateOf<String?>(null) }

    Box(Modifier.fillMaxSize().statusBarsPadding()) {
        Column {
            ScreenTitle("Learning Room", "A teacher that builds a path and checks you understood")
            Refreshable(data) {
                val list = data.value
                when {
                    data.loading && list == null -> LoadingState()
                    data.error != null && list == null -> ErrorState(data.error!!, { data.reload() })
                    list.isNullOrEmpty() -> LearnEmpty { creating = it }
                    else -> LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 180.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        items(list, key = { it.s("id") }) { t -> TopicCard(t) { nav.go("topic/${t.s("id")}") } }
                    }
                }
            }
        }
        ExtendedFloatingActionButton(onClick = { creating = "" }, icon = { Icon(T.Plus, null) }, text = { Text("Learn something") },
            modifier = Modifier.align(Alignment.BottomEnd).padding(end = 20.dp, bottom = 108.dp))
    }
    creating?.let { seed -> NewTopicDialog(seed, onDismiss = { creating = null }) { id -> data.reload(); nav.go("topic/$id") } }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun LearnEmpty(onPick: (String) -> Unit) {
    EmptyState(T.School, "What do you want to learn?",
        "Pick a topic and how deep to go. You get a path of modules, lessons with diagrams, and questions that check you really got it.") {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf("How neural networks learn", "Personal finance basics", "Roman history in 10 modules", "Quantum computing, intuitively").forEach {
                SuggestionChip(onClick = { onPick(it) }, label = { Text(it) }, modifier = Modifier.heightIn(min = TouchTarget))
            }
        }
    }
}

@Composable
private fun TopicCard(t: JsonObject, onOpen: () -> Unit) {
    val prog = t.o("progress")
    val total = prog.i("total"); val done = prog.i("done")
    val plan = t.objs("plan")
    val next = plan.firstOrNull { it.s("id") == prog.s("current_module") } ?: plan.firstOrNull { it.s("status") != "done" }
    Card(onClick = onOpen, shape = MaterialTheme.shapes.large, colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow),
        modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(t.s("title"), style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis)
                Chip(t.s("depth").replaceFirstChar { it.uppercase() })
            }
            Spacer(Modifier.size(10.dp))
            LinearProgressIndicator(progress = { if (total > 0) done.toFloat() / total else 0f }, modifier = Modifier.fillMaxWidth()
                .semantics { contentDescription = "$done of $total modules done" })
            Spacer(Modifier.size(8.dp))
            Text(
                when { total == 0 -> "No path yet — open to build it"; next != null -> "Next: ${next.s("title")} · $done/$total"; else -> "All $total modules done 🎓" },
                style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun NewTopicDialog(seed: String, onDismiss: () -> Unit, onCreated: (String) -> Unit) {
    val app = LocalApp.current
    val ctx = LocalContext.current
    val snack = LocalSnackbar.current
    val scope = rememberCoroutineScope()
    var topic by remember { mutableStateOf(seed) }
    var depth by remember { mutableStateOf("solid") }
    var busy by remember { mutableStateOf(false) }
    val syllabus = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        val api = app.link.value?.api
        if (uri == null || api == null) return@rememberLauncherForActivityResult
        busy = true
        scope.launch {
            try {
                val (name, bytes) = withContext(Dispatchers.IO) {
                    var n = "syllabus"
                    ctx.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c -> if (c.moveToFirst()) n = c.getString(0) ?: n }
                    n to (ctx.contentResolver.openInputStream(uri)?.use { it.readBytes() } ?: ByteArray(0))
                }
                val r = api.upload("/api/learning/from_document", name, ctx.contentResolver.getType(uri) ?: "application/octet-stream", bytes)
                val id = r.o("topic").s("id")
                if (id.isNotBlank()) { onDismiss(); onCreated(id) }
                else snack.showSnackbar(r.a("reasons").strings().firstOrNull() ?: "Couldn't build a path from that document.")
            } catch (e: Exception) { snack.showSnackbar(e.friendly()) } finally { busy = false }
        }
    }
    val t = com.namma.agent.ui.theme.NammaTheme.tokens
    fun create() {
        val api = app.link.value?.api ?: return
        if (topic.isBlank() || busy) return
        busy = true
        scope.launch {
            try {
                val id = api.post("/api/learning", jsonOf("topic" to topic.trim(), "depth" to depth)).o("topic").s("id")
                onDismiss(); if (id.isNotBlank()) onCreated(id)
            } catch (e: Exception) { snack.showSnackbar(e.friendly()) } finally { busy = false }
        }
    }
    // A bottom sheet, not a dialog: on a phone the keyboard and thumbs live at the bottom.
    androidx.compose.material3.ModalBottomSheet(onDismissRequest = { if (!busy) onDismiss() },
        sheetState = androidx.compose.material3.rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = t.bg) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 24.dp).imePadding(),
            verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Text("Learn something new", style = MaterialTheme.typography.headlineSmall)
            OutlinedTextField(topic, { topic = it.take(120) }, placeholder = { Text("e.g. How vaccines train the immune system") },
                label = { Text("What do you want to learn?") }, singleLine = false, maxLines = 3,
                shape = androidx.compose.foundation.shape.RoundedCornerShape(14.dp),
                keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(
                    capitalization = androidx.compose.ui.text.input.KeyboardCapitalization.Sentences,
                    imeAction = androidx.compose.ui.text.input.ImeAction.Done),
                keyboardActions = androidx.compose.foundation.text.KeyboardActions(onDone = { create() }),
                modifier = Modifier.fillMaxWidth())
            Text("How deep?", style = MaterialTheme.typography.labelLarge)
            DEPTHS.chunked(2).forEach { row ->
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    row.forEach { (id, lb) ->
                        val on = depth == id
                        Surface(onClick = { depth = id }, shape = androidx.compose.foundation.shape.RoundedCornerShape(14.dp),
                            color = if (on) t.accentWash else t.surfaceRaised,
                            border = androidx.compose.foundation.BorderStroke(if (on) 2.dp else 1.dp, if (on) t.accent else t.border),
                            modifier = Modifier.weight(1f).heightIn(min = 76.dp).semantics { contentDescription = "${lb.first}: ${lb.second}" }) {
                            Column(Modifier.padding(12.dp)) {
                                Text(lb.first, style = MaterialTheme.typography.titleSmall, color = if (on) t.accent else t.fg)
                                Text(lb.second, style = MaterialTheme.typography.bodySmall, color = t.fgMuted, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            }
                        }
                    }
                }
            }
            Button(onClick = { create() }, enabled = topic.isNotBlank() && !busy, shape = androidx.compose.foundation.shape.RoundedCornerShape(14.dp),
                modifier = Modifier.fillMaxWidth().heightIn(min = 54.dp)) {
                if (busy) { CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp); Spacer(Modifier.width(10.dp)) }
                Text(if (busy) "Working…" else "Create my path", style = MaterialTheme.typography.titleSmall)
            }
            OutlinedButton(onClick = { syllabus.launch("*/*") }, enabled = !busy, shape = androidx.compose.foundation.shape.RoundedCornerShape(14.dp),
                modifier = Modifier.fillMaxWidth().heightIn(min = TouchTarget)) {
                Icon(T.FileUpload, null); Spacer(Modifier.width(8.dp)); Text("Or build it from a syllabus file")
            }
        }
    }
}

@Composable
fun TopicScreen(id: String, nav: Nav) {
    val data = rememberLoaded(id) { it.get("/api/learning/$id") }
    val actions = rememberActions()
    var menu by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf(false) }
    var revising by remember { mutableStateOf(false) }
    var ahead by remember { mutableStateOf<JsonObject?>(null) }
    val topic = data.value?.o("topic")

    fun openModule(m: JsonObject) = actions.run { api ->
        api.post("/api/learning/$id/module/${m.s("id")}/session").s("session_id").takeIf { it.isNotBlank() }?.let { nav.chat(it) }
    }
    fun openPath(prompt: String? = null) = actions.run { api ->
        api.post("/api/learning/$id/session").s("session_id").takeIf { it.isNotBlank() }?.let { nav.chat(it, prompt) }
    }

    Scaffold(containerColor = androidx.compose.ui.graphics.Color.Transparent, topBar = {
        AppTopBar(topic?.s("title") ?: "Topic", topic?.s("depth")?.replaceFirstChar { it.uppercase() }, onBack = { nav.back() }) {
            Box {
                IconButton(onClick = { menu = true }) { Icon(T.DotsVertical, "Topic options") }
                DropdownMenu(menu, { menu = false }) {
                    DropdownMenuItem(text = { Text("Revise the path") }, leadingIcon = { Icon(T.Route, null) }, onClick = { menu = false; revising = true })
                    DropdownMenuItem(text = { Text("Delete topic") }, leadingIcon = { Icon(T.Trash, null) }, onClick = { menu = false; deleting = true })
                }
            }
        }
    }) { pad ->
        Box(Modifier.padding(pad)) {
            Refreshable(data) {
                val d = data.value
                when {
                    data.loading && d == null -> LoadingState()
                    data.error != null && d == null -> ErrorState(data.error!!, { data.reload() })
                    topic == null || topic.isEmpty() -> EmptyState(T.School, "Topic not found", "It may have been deleted on another device.")
                    else -> {
                        val plan = topic.objs("plan")
                        val prog = topic.o("progress")
                        val done = prog.i("done"); val total = prog.i("total")
                        val currentId = prog.s("current_module").ifBlank { plan.firstOrNull { it.s("status") != "done" }?.s("id").orEmpty() }
                        val current = plan.firstOrNull { it.s("id") == currentId }
                        val insights = d!!.o("insights")
                        LazyColumn(contentPadding = PaddingValues(bottom = 48.dp)) {
                            item {
                                Surface(color = MaterialTheme.colorScheme.primaryContainer, shape = MaterialTheme.shapes.extraLarge,
                                    modifier = Modifier.fillMaxWidth().padding(16.dp)) {
                                    Column(Modifier.padding(20.dp)) {
                                        if (plan.isEmpty()) {
                                            Text("Let's build your path", style = MaterialTheme.typography.titleLarge)
                                            Text("Your teacher designs 5–9 focused modules for this topic at the depth you chose.", style = MaterialTheme.typography.bodyMedium)
                                            Spacer(Modifier.size(14.dp))
                                            Button(onClick = { openPath(BUILD_PROMPT) }, modifier = Modifier.heightIn(min = TouchTarget)) {
                                                Icon(T.Route, null); Spacer(Modifier.width(8.dp)); Text("Build my path")
                                            }
                                        } else {
                                            Text("$done of $total modules", style = MaterialTheme.typography.titleLarge)
                                            Spacer(Modifier.size(8.dp))
                                            LinearProgressIndicator(progress = { if (total > 0) done.toFloat() / total else 0f }, modifier = Modifier.fillMaxWidth())
                                            Spacer(Modifier.size(14.dp))
                                            if (current != null) Button(onClick = { openModule(current) }, modifier = Modifier.fillMaxWidth().heightIn(min = TouchTarget)) {
                                                Icon(T.PlayerPlay, null); Spacer(Modifier.width(8.dp))
                                                Text("Continue: ${current.s("title")}", maxLines = 1, overflow = TextOverflow.Ellipsis)
                                            }
                                            Spacer(Modifier.size(6.dp))
                                            FilledTonalButton(onClick = { openPath() }, modifier = Modifier.fillMaxWidth().heightIn(min = TouchTarget)) {
                                                Icon(T.Messages, null); Spacer(Modifier.width(8.dp)); Text("Talk about the path")
                                            }
                                        }
                                    }
                                }
                            }
                            if (plan.isNotEmpty()) {
                                item { SectionLabel("Modules") }
                                itemsIndexed(plan, key = { _, m -> m.s("id") }) { idx, m ->
                                    ModuleRow(idx, m, isCurrent = m.s("id") == currentId) {
                                        val order = plan.map { it.s("id") }
                                        if (m.s("status").ifBlank { "todo" } == "todo" && currentId.isNotBlank() && order.indexOf(m.s("id")) > order.indexOf(currentId)) ahead = m
                                        else openModule(m)
                                    }
                                }
                            }
                            if (insights.isNotEmpty()) item { InsightsCard(insights) }
                        }
                    }
                }
            }
        }
    }
    ahead?.let { m ->
        ConfirmDialog("Jump ahead?", "“${m.s("title")}” is ahead of where you are. Lessons build on each other, so it may feel steeper.", "Open anyway",
            onConfirm = { openModule(m) }, onDismiss = { ahead = null })
    }
    if (deleting) ConfirmDialog("Delete this topic?", "Its path, lessons and progress are removed.", "Delete", destructive = true,
        onConfirm = { actions.run("Topic deleted", after = { nav.back() }) { it.delete("/api/learning/$id") } }, onDismiss = { deleting = false })
    if (revising) TextInputDialog("Revise the path", "What should change?", multiline = true, confirm = "Revise",
        supporting = "e.g. \"Add a module on Rust lifetimes and drop the history one.\"",
        onConfirm = { openPath(revisePrompt(it)) }, onDismiss = { revising = false })
}

@Composable
private fun ModuleRow(idx: Int, m: JsonObject, isCurrent: Boolean, onOpen: () -> Unit) {
    val done = m.s("status") == "done"
    Row(
        Modifier.fillMaxWidth().heightIn(min = 64.dp).selectable(selected = isCurrent, role = Role.Button, onClick = onOpen)
            .padding(horizontal = 20.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(
            when { done -> T.CircleCheck; isCurrent -> T.PlayerPlay; else -> T.Circle },
            contentDescription = when { done -> "Done"; isCurrent -> "Current"; else -> "Not started" },
            tint = if (done || isCurrent) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outline,
        )
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Text("${idx + 1}. ${m.s("title")}", style = MaterialTheme.typography.bodyLarge)
            if (m.s("summary").isNotBlank()) Text(m.s("summary"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun InsightsCard(ins: JsonObject) {
    val quiz = ins.o("quiz")
    val understanding = ins.d("understanding")
    val strengths = ins.a("strengths").strings(); val gaps = ins.a("gaps").strings()
    if (understanding == null && quiz.i("total") == 0 && strengths.isEmpty() && gaps.isEmpty() && ins.s("analysis").isBlank()) return
    SectionLabel("How you're doing")
    Surface(color = MaterialTheme.colorScheme.surfaceContainerLow, shape = MaterialTheme.shapes.large, modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            understanding?.let { Text("Understanding: ${(if (it <= 1.0) it * 100 else it).toInt()}%", style = MaterialTheme.typography.titleMedium) }
            if (quiz.i("total") > 0) Text("Questions: ${quiz.i("correct")}/${quiz.i("total")} right", style = MaterialTheme.typography.bodyMedium)
            if (ins.s("analysis").isNotBlank()) Text(ins.s("analysis"), style = MaterialTheme.typography.bodyMedium)
            if (strengths.isNotEmpty()) Text("Strong: " + strengths.joinToString(", "), style = MaterialTheme.typography.bodyMedium)
            if (gaps.isNotEmpty()) Text("To revisit: " + gaps.joinToString(", "), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error)
        }
    }
}
