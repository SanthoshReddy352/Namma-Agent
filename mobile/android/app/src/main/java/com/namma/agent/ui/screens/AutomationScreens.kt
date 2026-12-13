package com.namma.agent.ui.screens

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.namma.agent.data.AutomationRuns
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.ui.Nav
import com.namma.agent.ui.Refreshable
import com.namma.agent.ui.components.Chip
import com.namma.agent.ui.components.EmptyState
import com.namma.agent.ui.components.ListRow
import com.namma.agent.ui.components.OnlineGreen
import com.namma.agent.ui.components.T
import com.namma.agent.ui.rememberActions
import com.namma.agent.ui.rememberLoaded
import kotlinx.serialization.json.JsonObject

/** Phase 16.8: run history on the phone — status pills, History, run detail. */

private const val PAGE = 25
private val WarnAmber = Color(0xFFB7791F)

@Composable
internal fun RunStatusChip(status: String, paused: Boolean = false) {
    val label = AutomationRuns.statusLabel(status, paused)
    val color = when (AutomationRuns.statusTone(status, paused)) {
        "bad" -> MaterialTheme.colorScheme.error
        "good" -> OnlineGreen
        "warn" -> WarnAmber
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    Chip(label, color, modifier = Modifier.semantics { contentDescription = "Status: $label" })
}

/** One automation's runs (kind + id), or every run when kind is "all" (the Activity list). */
@Composable
fun AutomationHistoryScreen(kind: String, id: String, nav: Nav) {
    val all = kind == "all" || kind.isBlank()
    var pages by rememberSaveable(kind, id) { mutableIntStateOf(1) }
    var filter by rememberSaveable(kind, id) { mutableStateOf(if (all) "" else kind) }
    val data = rememberLoaded(kind, id, pages, filter) { api ->
        val runs = api.get(AutomationRuns.listPath(filter, if (all) "" else id, limit = PAGE * pages)).objs("runs")
        val item = if (all) null else api.get("/api/${kind}s").objs("${kind}s").firstOrNull { it.s("id") == id }
        runs to item
    }
    val auto = data.value?.second
    val title = when {
        all -> "Activity"
        auto != null -> auto.s("name").ifBlank { "History" }
        else -> data.value?.first?.firstOrNull()?.s("name")?.ifBlank { null } ?: "History"
    }
    SubScreen(title, nav, subtitle = if (all) "Every automation run" else "History") {
        Body(data) { (runs, found) ->
            Refreshable(data) {
                LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                    if (all) item {
                        Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
                            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            listOf("" to "All", "routine" to "Routines", "watcher" to "Watchers",
                                "reminder" to "Reminders", "background" to "Background").forEach { (k, label) ->
                                FilterChip(selected = filter == k, onClick = { filter = k; pages = 1 }, label = { Text(label) })
                            }
                        }
                    }
                    val paused = found?.s("paused_reason").orEmpty()
                    if (paused.isNotBlank()) item {
                        Text("$paused. Turn it back on with its switch when the problem is fixed.",
                            color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium,
                            modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
                    }
                    if (runs.isEmpty()) item {
                        EmptyState(T.History, "No runs yet", when {
                            all -> "Routines, watcher alerts, reminders and background tasks show up here once they run."
                            kind == "watcher" -> "No alerts yet. Checks where nothing changed aren't listed."
                            else -> "This routine hasn't run yet."
                        })
                    }
                    items(runs, key = { r -> r.s("id") }) { r -> RunRow(r, showName = all) { nav.go("automation-run/" + r.s("id")) } }
                    if (runs.size >= PAGE * pages) item {
                        TextButton(onClick = { pages++ }, modifier = Modifier.padding(horizontal = 12.dp)) { Text("Show older runs") }
                    }
                }
            }
        }
    }
}

@Composable
private fun RunRow(r: JsonObject, showName: Boolean, onClick: () -> Unit) {
    val meta = AutomationRuns.runMeta(r)
    val title = if (showName) r.s("name").ifBlank { AutomationRuns.KIND_LABEL[r.s("kind")] ?: "Run" } + " · " + meta else meta
    ListRow(title, AutomationRuns.runSummary(r).take(160), leading = { RunStatusChip(r.s("status")) },
        onClick = onClick, onClickLabel = "Open run details")
}

/** One run: what happened, why, where the result went, with Open transcript and Retry. */
@Composable
fun AutomationRunScreen(runId: String, nav: Nav) {
    val actions = rememberActions()
    val data = rememberLoaded(runId) { api -> api.get("/api/automations/runs/$runId") }
    SubScreen(data.value?.s("name")?.ifBlank { null } ?: "Run", nav,
        subtitle = AutomationRuns.KIND_LABEL[data.value?.s("kind").orEmpty()]) {
        Body(data) { r ->
            Column(Modifier.verticalScroll(rememberScrollState()).padding(20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    RunStatusChip(r.s("status"))
                    Spacer(Modifier.size(10.dp))
                    Text(AutomationRuns.runMeta(r), style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (r.s("error").isNotBlank()) Surface(color = MaterialTheme.colorScheme.errorContainer, shape = MaterialTheme.shapes.medium) {
                    Text(r.s("error"), color = MaterialTheme.colorScheme.onErrorContainer, modifier = Modifier.padding(12.dp).fillMaxWidth())
                }
                if (r.s("gate_decision").isNotBlank()) {
                    Text("Gate: " + r.s("gate_decision") + (if (r.s("gate_reason").isNotBlank()) " — " + r.s("gate_reason") else ""),
                        style = MaterialTheme.typography.bodyMedium)
                }
                val reply = r.s("reply").ifBlank { r.s("summary") }
                if (reply.isNotBlank()) Surface(color = MaterialTheme.colorScheme.surfaceContainerLow, shape = MaterialTheme.shapes.medium) {
                    Column(Modifier.padding(12.dp).fillMaxWidth()) { com.namma.agent.ui.components.Markdown(reply) }
                }
                val gated = r.objs("gated")
                val tools = r.objs("steps").map { it.s("name").ifBlank { it.s("tool") } }.filter { it.isNotBlank() }
                if (gated.isNotEmpty()) {
                    // Phase 17.7: each tool call of the run, with the gate's "why".
                    Text("Tool calls", style = MaterialTheme.typography.titleSmall)
                    gated.forEach { c ->
                        Column {
                            Text(c.s("tool"), style = MaterialTheme.typography.bodyMedium.copy(fontFamily = androidx.compose.ui.text.font.FontFamily.Monospace))
                            com.namma.agent.data.decisionWhy(c["decision"] as? kotlinx.serialization.json.JsonObject)?.let {
                                com.namma.agent.ui.chat.WhyLine(it)
                            }
                        }
                    }
                } else if (tools.isNotEmpty()) Text("Tools: " + tools.joinToString(", "), style = MaterialTheme.typography.bodyMedium)
                val delivery = AutomationRuns.deliveries(r)
                if (delivery.isNotEmpty()) {
                    Text("Delivery", style = MaterialTheme.typography.titleSmall)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        delivery.forEach { d ->
                            Chip(AutomationRuns.deliveryText(d), if (d.second) OnlineGreen else MaterialTheme.colorScheme.error)
                        }
                    }
                }
                val usage = AutomationRuns.usageLine(r)
                if (usage.isNotBlank()) Text(usage, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    val sid = r.s("session_id")
                    if (sid.isNotBlank()) OutlinedButton(onClick = { nav.chat(sid) }, modifier = Modifier.heightIn(min = 48.dp)) { Text("Open transcript") }
                    if (AutomationRuns.canRetry(r)) FilledTonalButton(
                        onClick = { actions.run("Running again — the newest run shows in History", after = { data.reload() }) { it.post("/api/automations/runs/$runId/retry") } },
                        modifier = Modifier.heightIn(min = 48.dp)) { Text("Retry") }
                }
            }
        }
    }
}
