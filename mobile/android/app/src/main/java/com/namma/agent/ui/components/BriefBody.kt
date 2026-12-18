package com.namma.agent.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.namma.agent.data.BriefFormat

/**
 * The brief laid out in sections (Tasks and Notifications): a heading with its
 * icon and count, events with a time column, tasks with their number, and the
 * "· overdue / · due today / · ₹1,299" details as small chips. Notes (weather,
 * the commute line) sit on their own line. [expanded] false shows about six
 * rows from the top (`BriefFormat.collapse`, which also says how many it leaves out).
 */
@Composable
fun BriefBody(body: String, expanded: Boolean = true, modifier: Modifier = Modifier) {
    val all = BriefFormat.parse(body)
    val shown = if (expanded) all else BriefFormat.collapse(all).first
    Column(modifier.testTag("brief-body"), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        shown.forEach { BriefSection(it) }
    }
}

/** "Morning brief — Thu 17 Dec" as the title with the date beside it, smaller. */
@Composable
fun BriefTitle(title: String, modifier: Modifier = Modifier) {
    val parts = title.split(Regex("\\s+—\\s+"), limit = 2)
    Row(modifier, verticalAlignment = Alignment.Bottom) {
        Text(parts[0], style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        if (parts.size > 1) Text("  ${parts[1]}", style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(bottom = 2.dp))
    }
}

@Composable
private fun BriefSection(s: BriefFormat.Section) {
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    if (s.isNote) {
        Row(verticalAlignment = Alignment.Top) {
            Text(s.icon.ifEmpty { "•" }, Modifier.width(26.dp), style = MaterialTheme.typography.bodyMedium)
            Text(s.heading, style = MaterialTheme.typography.bodyMedium, color = muted)
        }
        return
    }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        if (s.heading.isNotEmpty()) Row(verticalAlignment = Alignment.CenterVertically) {
            Text(s.icon, Modifier.width(26.dp), style = MaterialTheme.typography.bodyMedium)
            Text(s.heading, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
            // "Held for you (3)" and "Mail — 4 unread" carry their own count.
            if (s.heading.none { it.isDigit() }) Text("  ${s.items.size}", style = MaterialTheme.typography.labelSmall, color = muted)
        }
        val timed = BriefFormat.isTimed(s)
        s.items.forEach { BriefItem(BriefFormat.item(it), timed) }
    }
}

@Composable
private fun BriefItem(it: BriefFormat.Item, timed: Boolean) {
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    Row(Modifier.padding(start = 26.dp), verticalAlignment = Alignment.Top) {
        // Tabular figures, one line: "10:00–10:30" never wraps inside its column.
        if (timed) Text(it.time, Modifier.width(92.dp).padding(top = 2.dp, end = 8.dp), maxLines = 1, softWrap = false,
            style = MaterialTheme.typography.labelMedium.copy(fontFeatureSettings = "tnum", letterSpacing = 0.sp), color = muted)
        else Box(Modifier.padding(top = 8.dp, end = 10.dp).size(4.dp).background(muted, CircleShape))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            // The task number runs in the same line of text, so it shares the baseline and wraps with it.
            Text(buildAnnotatedString {
                if (it.id.isNotEmpty()) withStyle(SpanStyle(color = muted, fontSize = MaterialTheme.typography.labelMedium.fontSize)) { append("#${it.id}  ") }
                append(it.main)
            }, style = MaterialTheme.typography.bodyMedium)
            if (it.meta.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                it.meta.forEach { m -> MetaChip(m) }
            }
        }
    }
}

@Composable
private fun MetaChip(text: String) {
    val cs = MaterialTheme.colorScheme
    val (bg, fg) = when {
        text.startsWith("overdue", ignoreCase = true) -> cs.errorContainer to cs.onErrorContainer
        text.startsWith("due today", ignoreCase = true) -> cs.tertiaryContainer to cs.onTertiaryContainer
        else -> cs.surfaceContainerHighest to cs.onSurfaceVariant
    }
    Text(text, Modifier.background(bg, RoundedCornerShape(4.dp)).padding(horizontal = 6.dp, vertical = 1.dp),
        style = MaterialTheme.typography.labelSmall, color = fg)
}
