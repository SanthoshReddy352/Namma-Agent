package com.namma.agent.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.namma.agent.data.b
import com.namma.agent.data.groupTasks
import com.namma.agent.data.jsonOf
import com.namma.agent.data.l
import com.namma.agent.data.o
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.ui.Nav
import com.namma.agent.ui.components.EmptyState
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.components.T
import com.namma.agent.ui.rememberActions
import com.namma.agent.ui.rememberLoaded
import kotlinx.serialization.json.JsonObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** A brief younger than this shows at the top of Tasks. */
private const val BRIEF_FRESH_S = 14 * 3600

/** "due Tue 15 Dec" / "overdue · Tue 15 Dec" for a due time in seconds, or "". */
fun dueLabel(dueAt: Long, nowS: Long = System.currentTimeMillis() / 1000): String {
    if (dueAt <= 0) return ""
    val day = SimpleDateFormat("EEE d MMM", Locale.getDefault()).format(Date(dueAt * 1000))
    return if (dueAt < nowS) "overdue · $day" else "due $day"
}

fun briefIsFresh(brief: JsonObject?, nowS: Long = System.currentTimeMillis() / 1000): Boolean =
    brief != null && brief.l("created_at") > 0 && nowS - brief.l("created_at") < BRIEF_FRESH_S

private data class TaskData(val tasks: List<JsonObject>, val brief: JsonObject?)

/**
 * Phase 20: your tasks, follow-ups and commitments, like the desktop's Tasks
 * page, with today's brief on top. Only you mark a task done; "Approve" runs a
 * drafted action through the server's approval rules.
 */
@Composable
fun TasksScreen(nav: Nav) {
    val actions = rememberActions()
    val data = rememberLoaded { api ->
        val tasks = api.get("/api/tasks").objs("tasks")
        val brief = runCatching { api.get("/api/proactivity/brief/latest")["brief"] as? JsonObject }.getOrNull()
        TaskData(tasks, brief)
    }
    var briefOpen by remember { mutableStateOf(false) }
    SubScreen("Tasks", nav, subtitle = "What needs you, what you promised") {
        Body(data) { d ->
            val g = groupTasks(d.tasks)
            val brief = d.brief?.takeIf { briefIsFresh(it) }
            if (brief == null && d.tasks.isEmpty()) {
                EmptyState(T.ListCheck, "Nothing waiting",
                    "Follow-ups, commitments and drafts your agent suggests land here. Only you mark them done.")
                return@Body
            }
            val set = { t: JsonObject, status: String ->
                actions.run(after = { data.reload() }) { it.patch("/api/tasks/${t.l("id")}", jsonOf("status" to status)) }
            }
            LazyColumn(contentPadding = PaddingValues(16.dp, 8.dp, 16.dp, 150.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                if (brief != null) item {
                    Surface(color = MaterialTheme.colorScheme.secondaryContainer, shape = MaterialTheme.shapes.large, modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(16.dp)) {
                            Text(brief.s("title"), style = MaterialTheme.typography.titleSmall)
                            Spacer(Modifier.size(6.dp))
                            val lines = brief.s("body").lines().filter { it.isNotBlank() }
                            (if (briefOpen) lines else lines.take(5)).forEach { line ->
                                Text(line, style = MaterialTheme.typography.bodyMedium,
                                    modifier = Modifier.padding(start = if (line.startsWith("- ")) 8.dp else 0.dp))
                            }
                            if (lines.size > 5) TextButton(onClick = {
                                if (!briefOpen && brief.s("feedback").isBlank()) actions.run { it.post("/api/proactivity/nudges/${brief.s("id")}/feedback", jsonOf("outcome" to "opened")) }
                                briefOpen = !briefOpen
                            }) { Text(if (briefOpen) "Show less" else "Show all ${lines.size} lines") }
                        }
                    }
                }
                section("Needs you", g.waiting) { t ->
                    TaskCard(t) {
                        FilledTonalButton(onClick = {
                            actions.run(after = { data.reload() }) { api ->
                                val r = api.post("/api/tasks/${t.l("id")}/approve")
                                if (!r.b("ok", true)) throw IllegalStateException(r.s("error").ifBlank { "Not approved" })
                            }
                        }) { Text("Approve") }
                        OutlinedButton(onClick = { set(t, "dismissed") }) { Text("Dismiss") }
                    }
                }
                section("Suggested", g.proposed) { t ->
                    TaskCard(t) {
                        FilledTonalButton(onClick = { set(t, "in_progress") }) { Text("Accept") }
                        OutlinedButton(onClick = { set(t, "dismissed") }) { Text("Dismiss") }
                    }
                }
                section("Commitments", g.commitments) { t ->
                    TaskCard(t) {
                        if (t.s("status") == "proposed") FilledTonalButton(onClick = { set(t, "in_progress") }) { Text("Confirm") }
                        else FilledTonalButton(onClick = { set(t, "done") }) { Text("Done") }
                        OutlinedButton(onClick = { set(t, "dismissed") }) { Text("Dismiss") }
                    }
                }
                section("In progress", g.inProgress) { t ->
                    TaskCard(t) {
                        FilledTonalButton(onClick = { set(t, "done") }) { Text("Done") }
                        OutlinedButton(onClick = { set(t, "dismissed") }) { Text("Dismiss") }
                    }
                }
            }
        }
    }
}

private fun LazyListScope.section(title: String, tasks: List<JsonObject>, row: @Composable (JsonObject) -> Unit) {
    if (tasks.isEmpty()) return
    item { SectionLabel(title) }
    items(tasks, key = { it.l("id") }) { row(it) }
}

private val KIND_LABEL = mapOf("follow_up" to "Follow-up", "commitment" to "Commitment", "draft" to "Draft", "task" to "Task")

@Composable
private fun TaskCard(t: JsonObject, buttons: @Composable () -> Unit) {
    Surface(color = MaterialTheme.colorScheme.surfaceContainerLow, shape = MaterialTheme.shapes.large, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp)) {
            Text(t.s("title"), style = MaterialTheme.typography.titleSmall)
            val who = t.s("who").takeIf { it.isNotBlank() }?.let { if (t.s("direction") == "theirs") "from $it" else "for $it" }
            val meta = listOfNotNull(KIND_LABEL[t.s("kind")], who, dueLabel(t.l("due_at")).ifBlank { null }).joinToString(" · ")
            if (meta.isNotBlank()) Text(meta, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            val draft = t.s("draft")
            if (draft.isNotBlank()) {
                Spacer(Modifier.size(6.dp))
                Text(draft.take(600), style = MaterialTheme.typography.bodySmall)
            }
            val tool = t.o("action").s("tool")
            if (tool.isNotBlank()) Text("Approving runs: $tool", style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp))
            Spacer(Modifier.size(8.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) { buttons() }
        }
    }
}
