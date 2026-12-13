package com.namma.agent.ui.chat

import android.annotation.SuppressLint
import android.graphics.BitmapFactory
import android.webkit.WebView
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import coil.compose.AsyncImage
import com.namma.agent.LocalApp
import com.namma.agent.data.ChatFile
import com.namma.agent.data.PromptGroup
import com.namma.agent.data.SubRun
import com.namma.agent.data.fileKind
import com.namma.agent.data.objs
import com.namma.agent.data.promptLabel
import com.namma.agent.data.s
import com.namma.agent.ui.components.LocalMdEnv
import com.namma.agent.ui.components.T
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Request
import java.io.File

/**
 * The desktop's side pane, for a phone: a sheet that slides up from the chat with the
 * same tabs and data — Runs (sub-agents), Plan, Files, Preview — each grouped under the
 * prompt that produced it, newest first. A group's header jumps back to that prompt.
 * On the phone's own agent the Files tab lists its private workspace.
 */
@Composable
fun WorkspaceSheet(
    groups: List<PromptGroup>, working: Boolean, onDevice: Boolean, initialTab: String,
    onJump: (messageId: String) -> Unit, onCancelRun: (String) -> Unit,
    onResumeRun: ((SubRun) -> Unit)? = null, onDismiss: () -> Unit,
) {
    val t = NammaTheme.tokens
    val state = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    var tab by rememberSaveable { mutableStateOf(initialTab) }
    var selected by remember { mutableStateOf<ChatFile?>(null) }
    var openRun by rememberSaveable { mutableStateOf<String?>(null) }
    val runGroups = groups.filter { it.runs.isNotEmpty() }
    val planGroups = groups.filter { it.plan.isNotEmpty() }
    val fileGroups = groups.filter { it.files.isNotEmpty() }
    val workspaceFiles = rememberWorkspaceFiles(onDevice, tab)
    val fileCount = if (onDevice) workspaceFiles.size else fileGroups.sumOf { it.files.size }
    val newestKey = groups.firstOrNull()?.key

    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = state, containerColor = t.bg) {
        Column(Modifier.fillMaxWidth().heightIn(min = 420.dp)) {
            Text("Workspace", style = MaterialTheme.typography.titleLarge, modifier = Modifier.padding(horizontal = 20.dp).semantics { heading() })
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                listOf(
                    "runs" to "Runs" + count(runGroups.sumOf { it.runs.size }),
                    "plan" to "Plan" + count(planGroups.size),
                    "files" to "Files" + count(fileCount),
                    "preview" to "Preview",
                ).forEach { (id, label) ->
                    FilterChip(selected = tab == id, onClick = { tab = id }, label = { Text(label) })
                }
            }
            Box(Modifier.fillMaxWidth().heightIn(min = 300.dp, max = 640.dp)) {
                when (tab) {
                    "runs" -> if (runGroups.isEmpty()) Empty("No sub-agents in this chat yet. When the agent delegates work, each one shows up here under the prompt that started it.")
                    else LazyColumn(contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        runGroups.forEach { g ->
                            item(key = "rh-${g.key}") { GroupHeader(g, onJump) }
                            items(g.runs, key = { "r-${it.id}" }) { r ->
                                RunCard(r, expanded = openRun == r.id, onToggle = { openRun = if (openRun == r.id) null else r.id }, onCancel = { onCancelRun(r.id) },
                                    onResume = onResumeRun?.let { f -> { f(r) } })
                            }
                        }
                    }
                    "plan" -> if (planGroups.isEmpty()) Empty("No plan yet. Multi-step tasks show their checklist here, under the prompt they belong to.")
                    else LazyColumn(contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        planGroups.forEach { g ->
                            item(key = "ph-${g.key}") { GroupHeader(g, onJump) }
                            items(g.plan.withIndex().toList(), key = { "p-${g.key}-${it.index}" }) { (i, td) ->
                                val done = td.status == "completed" || td.status == "done"
                                val now = td.status == "in_progress" && working && g.key == newestKey
                                Row(Modifier.padding(vertical = 3.dp), verticalAlignment = Alignment.CenterVertically) {
                                    if (now) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                                    else Icon(if (done) T.CircleCheck else T.Circle, null, Modifier.size(18.dp), tint = if (done) t.accent else t.fgSubtle)
                                    Spacer(Modifier.width(10.dp))
                                    Text("${i + 1}. ${td.text}", style = MaterialTheme.typography.bodyMedium, color = if (done) t.fgMuted else t.fg)
                                }
                            }
                        }
                    }
                    "files" -> if (onDevice) {
                        if (workspaceFiles.isEmpty()) Empty("No files yet. What you attach and what the agent writes land in its private workspace on this phone.")
                        else LazyColumn(contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp)) {
                            items(workspaceFiles, key = { it.key }) { f -> FileRow(f, selected?.key == f.key) { selected = f; tab = "preview" } }
                        }
                    } else if (fileGroups.isEmpty()) Empty("No files yet. What you attach and what the agent makes (diagrams, images, pages, documents) gather here, under their prompt.")
                    else LazyColumn(contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp)) {
                        fileGroups.forEach { g ->
                            item(key = "fh-${g.key}") { GroupHeader(g, onJump) }
                            items(g.files, key = { "f-${it.key}" }) { f -> FileRow(f, selected?.key == f.key) { selected = f; tab = "preview" } }
                        }
                    }
                    else -> FilePreview(selected, onDevice)
                }
            }
            Spacer(Modifier.height(16.dp))
        }
    }
}

private fun count(n: Int) = if (n > 0) " $n" else ""

@Composable
private fun Empty(text: String) {
    Text(text, style = MaterialTheme.typography.bodyMedium, color = NammaTheme.tokens.fgMuted, modifier = Modifier.padding(20.dp))
}

@Composable
private fun GroupHeader(g: PromptGroup, onJump: (String) -> Unit) {
    val t = NammaTheme.tokens
    Row(
        Modifier.fillMaxWidth().padding(top = 6.dp)
            .let { m -> if (g.messageId != null) m.clickable(role = Role.Button, onClickLabel = "Jump to this prompt in the chat") { onJump(g.messageId) } else m }
            .padding(vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(T.Message, null, Modifier.size(14.dp), tint = t.fgSubtle)
        Spacer(Modifier.width(6.dp))
        Text(promptLabel(g.text).ifBlank { "Prompt" }, style = MaterialTheme.typography.labelLarge, color = t.fgMuted,
            maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        if (g.messageId != null) Icon(T.ArrowRight, null, Modifier.size(14.dp), tint = t.fgSubtle)
    }
}

@Composable
private fun FileRow(f: ChatFile, current: Boolean, onOpen: () -> Unit) {
    val t = NammaTheme.tokens
    Surface(onClick = onOpen, shape = RoundedCornerShape(10.dp), color = if (current) t.accentWash else androidx.compose.ui.graphics.Color.Transparent,
        modifier = Modifier.fillMaxWidth()) {
        Row(Modifier.heightIn(min = 48.dp).padding(horizontal = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(when { f.source == "attachment" -> T.Paperclip; f.kind == "image" -> T.Photo; f.kind == "html" -> T.World; else -> T.FileText },
                null, Modifier.size(18.dp), tint = t.fgMuted)
            Spacer(Modifier.width(10.dp))
            Text(f.name, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            Text(if (f.source == "attachment") "attached" else f.kind, style = MaterialTheme.typography.labelSmall, color = t.fgSubtle)
        }
    }
}

/** The phone agent's workspace (newest first), loaded when the Files or Preview tab is open. */
@Composable
private fun rememberWorkspaceFiles(onDevice: Boolean, tab: String): List<ChatFile> {
    val app = LocalApp.current
    var files by remember { mutableStateOf<List<ChatFile>>(emptyList()) }
    LaunchedEffect(onDevice, tab) {
        if (!onDevice) return@LaunchedEffect
        files = runCatching { app.link.value?.api?.get("/api/device/files") }.getOrNull()?.objs("files").orEmpty().map { o ->
            val path = o.s("path")
            ChatFile("ws:$path", path, null, path, fileKind(path), if (path.startsWith("uploads/")) "attachment" else "workspace", "")
        }
    }
    return files
}

@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun FilePreview(f: ChatFile?, onDevice: Boolean) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val resolve = LocalMdEnv.current.resolve
    if (f == null) { Empty("Pick a file in the Files tab to preview it here."); return }
    Column(Modifier.fillMaxWidth().padding(16.dp)) {
        Text(f.name, style = MaterialTheme.typography.titleSmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
        Spacer(Modifier.height(10.dp))
        when {
            onDevice && f.kind == "image" -> {
                val bmp = remember(f.key) { runCatching { BitmapFactory.decodeFile(app.device.tools.resolve(f.path.orEmpty()).path)?.asImageBitmap() }.getOrNull() }
                if (bmp != null) Image(bmp, f.name, Modifier.fillMaxWidth(), contentScale = ContentScale.FillWidth) else Empty("This image couldn't be opened.")
            }
            f.kind == "image" && f.url != null -> AsyncImage(model = resolve(f.url), contentDescription = f.name, modifier = Modifier.fillMaxWidth(), contentScale = ContentScale.FillWidth)
            f.kind == "html" && f.url != null -> {
                val api = app.link.value?.api
                AndroidView(factory = { ctx ->
                    WebView(ctx).apply {
                        settings.javaScriptEnabled = true
                        val headers = api?.token?.takeIf { it.isNotEmpty() }?.let { mapOf("Authorization" to "Bearer $it") }.orEmpty()
                        loadUrl(resolve(f.url), headers)
                    }
                }, onRelease = { it.destroy() }, modifier = Modifier.fillMaxWidth().height(480.dp))
            }
            f.kind == "text" || (onDevice && f.kind == "other") -> {
                var text by remember(f.key) { mutableStateOf<String?>(null) }
                LaunchedEffect(f.key) { text = loadText(app, f, onDevice, resolve) }
                Surface(shape = RoundedCornerShape(10.dp), color = t.surfaceSunken, border = BorderStroke(1.dp, t.borderSoft)) {
                    SelectionContainer {
                        Text(text ?: "Loading…", style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                            modifier = Modifier.fillMaxWidth().heightIn(max = 480.dp).verticalScroll(rememberScrollState()).padding(12.dp))
                    }
                }
            }
            f.source == "attachment" && !onDevice -> Empty("Attached from this phone — it's saved on your agent at ${f.path}.")
            else -> Empty("This kind of file can't be previewed on the phone yet.")
        }
    }
}

private suspend fun loadText(app: com.namma.agent.data.AppState, f: ChatFile, onDevice: Boolean, resolve: (String) -> String): String = withContext(Dispatchers.IO) {
    runCatching {
        if (onDevice) {
            val file: File = app.device.tools.resolve(f.path.orEmpty())
            val bytes = file.readBytes()
            if (bytes.take(4000).any { it == 0.toByte() }) "(a binary file, ${bytes.size} bytes)" else String(bytes, Charsets.UTF_8).take(200_000)
        } else {
            val api = app.link.value?.api ?: return@runCatching "Not connected."
            api.http.newCall(Request.Builder().url(resolve(f.url ?: return@runCatching "No address.")).get().build()).execute().use { r ->
                if (!r.isSuccessful) "Couldn't load it (HTTP ${r.code})." else (r.body?.string().orEmpty()).take(200_000)
            }
        }
    }.getOrElse { "Couldn't load it: ${it.message}" }
}

