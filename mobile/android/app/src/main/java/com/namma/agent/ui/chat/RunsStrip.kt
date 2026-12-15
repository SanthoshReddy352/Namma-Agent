package com.namma.agent.ui.chat

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.animateContentSize
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.namma.agent.data.SubRun
import com.namma.agent.data.orderRuns
import com.namma.agent.ui.components.Markdown
import com.namma.agent.ui.components.T
import com.namma.agent.ui.components.TouchTarget
import com.namma.agent.ui.theme.NammaTheme

/**
 * Sub-agents working for this chat (RunsPanel.jsx on the desktop): a strip above
 * the composer that says how many are working, and opens to one card per run —
 * what it was asked, what it is doing right now, its trail of tool calls and
 * its result. Active runs can be cancelled (that cancels the whole subtree).
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun RunsStrip(runs: List<SubRun>, onCancel: (String) -> Unit) {
    val t = NammaTheme.tokens
    var open by rememberSaveable { mutableStateOf(false) }
    var openRun by rememberSaveable { mutableStateOf<String?>(null) }
    val active = runs.count { it.active }
    val label = buildString {
        append("Sub-agents")
        if (active > 0) append(" · $active working")
        val done = runs.size - active
        if (done > 0) append(" · $done done")
    }
    Surface(
        color = t.surfaceRaised.copy(alpha = 0.92f), border = BorderStroke(1.dp, t.border), shape = RoundedCornerShape(12.dp),
        modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp).animateContentSize(),
    ) {
        Column(Modifier.padding(horizontal = 14.dp)) {
            Row(
                Modifier.fillMaxWidth().heightIn(min = TouchTarget)
                    .clickable(onClickLabel = if (open) "Hide sub-agents" else "Show sub-agents") { open = !open }
                    .semantics { liveRegion = LiveRegionMode.Polite },
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (active > 0) CircularProgressIndicator(Modifier.size(15.dp), strokeWidth = 2.dp)
                else Icon(T.Sitemap, null, Modifier.size(16.dp), tint = t.accent)
                Spacer(Modifier.width(8.dp))
                Text(label, style = MaterialTheme.typography.labelLarge, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                Icon(if (open) T.ChevronDown else T.ChevronUp, null, tint = t.fgSubtle)
            }
            if (!open) {
                // Collapsed: one line per working run, so progress is visible without opening.
                runs.filter { it.active }.take(3).forEach { r ->
                    Text("${r.name}: ${r.currentTool.ifBlank { if (r.status == "queued") "queued" else "thinking" }.let(::prettyTool)}",
                        style = MaterialTheme.typography.bodySmall, color = t.fgMuted, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.padding(bottom = 6.dp))
                }
            }
            AnimatedVisibility(open) {
                Column(
                    // With the keyboard up the strip must leave room for the composer below it
                    // (phone check 2026-12-14: an open run squeezed the message box to a sliver).
                    Modifier.heightIn(max = if (com.namma.agent.ui.components.rememberImeOpen()) 140.dp else 380.dp).verticalScroll(rememberScrollState()).padding(bottom = 10.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    orderRuns(runs).forEach { r ->
                        RunCard(r, expanded = openRun == r.id, onToggle = { openRun = if (openRun == r.id) null else r.id }, onCancel = { onCancel(r.id) })
                    }
                }
            }
        }
    }
}

@Composable
internal fun RunCard(r: SubRun, expanded: Boolean, onToggle: () -> Unit, onCancel: () -> Unit,
                     onResume: (() -> Unit)? = null) {
    val t = NammaTheme.tokens
    val tone = statusColor(r.status)
    Surface(
        shape = RoundedCornerShape(10.dp), color = t.surface.copy(alpha = 0.9f), border = BorderStroke(1.dp, t.borderSoft),
        modifier = Modifier.fillMaxWidth().padding(start = (minOf(r.depth, 4) * 12).dp),
    ) {
        Column(Modifier.clickable(onClickLabel = if (expanded) "Hide details for ${r.name}" else "Show details for ${r.name}", onClick = onToggle).padding(10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(8.dp).clip(CircleShape).background(tone))
                Spacer(Modifier.width(8.dp))
                Column(Modifier.weight(1f)) {
                    Text(listOf(r.name, r.persona.ifBlank { null }, r.role.takeIf { it.isNotBlank() && it != r.name }).filterNotNull().joinToString(" · "),
                        style = MaterialTheme.typography.labelLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(statusLine(r), style = MaterialTheme.typography.labelSmall, color = t.fgSubtle, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                if (r.active) TextButton(onClick = onCancel) { Text("Stop", color = t.danger) }
                if (r.status == "partial" && onResume != null) TextButton(onClick = onResume) { Text("Resume") }
                Icon(if (expanded) T.ChevronUp else T.ChevronDown, null, tint = t.fgSubtle, modifier = Modifier.size(18.dp))
            }
            if (r.goal.isNotBlank()) Text(r.goal, style = MaterialTheme.typography.bodySmall, color = t.fgMuted,
                maxLines = if (expanded) 12 else 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 4.dp))
            AnimatedVisibility(expanded) {
                Column(Modifier.padding(top = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    if (r.trail.isNotEmpty()) {
                        Text("STEPS", style = MaterialTheme.typography.labelSmall, color = t.fgSubtle)
                        r.trail.forEach { st ->
                            Row {
                                Icon(when (st.status) { "running" -> T.Circle; "error" -> T.AlertTriangle; else -> T.CircleCheck },
                                    null, Modifier.size(14.dp).padding(top = 2.dp), tint = if (st.status == "error") t.danger else t.fgSubtle)
                                Spacer(Modifier.width(6.dp))
                                Column(Modifier.weight(1f)) {
                                    Text(prettyTool(st.tool), style = MaterialTheme.typography.labelMedium)
                                    if (st.args.isNotBlank()) Text(st.args, style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                                        color = t.fgSubtle, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                    if (st.result.isNotBlank()) Text(st.result, style = MaterialTheme.typography.bodySmall, color = t.fgMuted, maxLines = 3, overflow = TextOverflow.Ellipsis)
                                }
                            }
                        }
                    }
                    if (r.error.isNotBlank()) Text(r.error, style = MaterialTheme.typography.bodySmall, color = t.danger)
                    if (r.summary.isNotBlank()) {
                        Text("RESULT", style = MaterialTheme.typography.labelSmall, color = t.fgSubtle)
                        Markdown(r.summary)
                    }
                    com.namma.agent.data.runBudgetLine(r).takeIf { it.isNotBlank() }?.let {
                        Text(it, style = MaterialTheme.typography.labelSmall, color = t.fgSubtle)
                    }
                }
            }
        }
    }
}

private fun statusLine(r: SubRun): String = when (r.status) {
    "queued" -> "Queued"
    "running" -> if (r.currentTool.isNotBlank()) "Using ${prettyTool(r.currentTool)}…" else "Working… · ${r.steps} step${if (r.steps == 1) "" else "s"}"
    "completed" -> "Done · ${r.steps} step${if (r.steps == 1) "" else "s"}" + (r.seconds?.let { " · %.0fs".format(it) } ?: "") +
        (if (r.tokens > 0) " · ${com.namma.agent.data.fmtTok(r.tokens)} tokens" else "")
    "partial" -> when (r.exitReason) {
        "step_limit" -> "Stopped: out of rounds"
        "token_budget" -> "Stopped: out of tokens"
        else -> "Stopped early (partial result)"
    } + (if (r.rounds > 0 && r.stepLimit > 0) " · ${r.rounds} / ${r.stepLimit} rounds" else "")
    "failed" -> "Failed"
    "cancelled" -> "Cancelled"
    else -> r.status.replaceFirstChar { it.uppercase() }
}

@Composable
private fun statusColor(status: String): Color {
    val t = NammaTheme.tokens
    return when (status) {
        "running" -> t.accent
        "completed" -> t.success
        "partial" -> t.warning
        "failed" -> t.danger
        else -> t.fgSubtle
    }
}

private fun prettyTool(tool: String) = tool.replace('_', ' ').replaceFirstChar { it.uppercase() }
