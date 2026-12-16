package com.namma.agent.ui.chat

import android.app.Activity
import android.content.Intent
import android.speech.RecognizerIntent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.wrapContentHeight
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.sp
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.focus.onFocusChanged
import com.namma.agent.ui.components.pressScale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel
import com.namma.agent.LocalApp
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.LinkState
import com.namma.agent.data.arr
import com.namma.agent.data.b
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.obj
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.data.strings
import com.namma.agent.ui.components.AnchoredMenu
import com.namma.agent.ui.components.ChatBackdrop
import com.namma.agent.ui.components.ConfirmDialog
import com.namma.agent.ui.components.Emblems
import com.namma.agent.ui.components.ErrorState
import com.namma.agent.ui.components.LocalFenceRenderers
import com.namma.agent.ui.components.Markdown
import com.namma.agent.ui.components.Medallion
import com.namma.agent.ui.components.PersonaCoin
import com.namma.agent.ui.components.QuestionCard
import com.namma.agent.ui.components.T
import com.namma.agent.ui.components.TextInputDialog
import com.namma.agent.ui.components.TouchTarget
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

/** The three conversation modes, presented as Roman roles (webui/src/roles.js). */
data class ModeSpec(val id: String, val label: String, val role: String, val description: String)

val MODES = listOf(
    ModeSpec("agent", "Agent", "Imperator", "Plans and acts with tools: files, web, shell. Asks before anything risky."),
    ModeSpec("chat", "Chat", "Scriba", "Talks it through. No tools, just conversation."),
    ModeSpec("setup", "Setup", "Architectus", "Connects models, MCP servers, email and messaging for you."),
)

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
fun ChatScreen(
    sessionId: String?, onBack: () -> Unit, onOpenSession: (String) -> Unit,
    initialPrompt: String? = null, initialMode: String? = null,
    /** Home mode (Ember shell): no own top bar; the shell's bar and capsule float over it. */
    embedded: Boolean = false, instance: String? = null,
    onSessionId: (String?) -> Unit = {},
    onSignal: (busy: Boolean, listening: Boolean, level: Float) -> Unit = { _, _, _ -> },
) {
    val app = LocalApp.current
    val vm: ChatViewModel = viewModel(key = "chat-${sessionId ?: "new"}-${app.link.value?.profile?.id}" + (instance?.let { "-$it" } ?: "")) {
        ChatViewModel(app, sessionId).also { v -> initialMode?.let { v.setMode(it) } }
    }
    val ctx = LocalContext.current
    val t = NammaTheme.tokens
    val title by vm.title.collectAsState()
    val subtitle by vm.subtitle.collectAsState()
    val role by vm.roomRole.collectAsState()
    val busy by vm.busy.collectAsState()
    val queued by vm.queued.collectAsState()
    val loading by vm.loading.collectAsState()
    val loadError by vm.loadError.collectAsState()
    val notice by vm.notice.collectAsState()
    val modelId by vm.modelId.collectAsState()
    val turnBudget by vm.turnBudget.collectAsState()
    val mode by vm.mode.collectAsState()
    val pw by vm.password.collectAsState()
    val moduleDone by vm.moduleDone.collectAsState()
    val uploading by vm.uploading.collectAsState()
    val isLearning by vm.isLearning.collectAsState()
    val models by app.models.collectAsState()
    val config by app.config.collectAsState()
    val linkState = vm.linkState?.collectAsState()?.value ?: LinkState.Offline
    val snack = remember { SnackbarHostState() }
    val autoPrompt = initialPrompt?.takeIf { it.startsWith("[build path]") }
    var input by rememberSaveable { mutableStateOf(if (autoPrompt != null) "" else initialPrompt ?: "") }
    var autoSent by rememberSaveable { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    var renaming by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf(false) }
    val list = rememberLazyListState()
    // The workspace sheet (the desktop's side pane): open on a tab, or null when closed.
    var workspace by rememberSaveable { mutableStateOf<String?>(null) }
    val todosFor by vm.todosFor.collectAsState()
    val name = app.assistantName
    val scope = rememberCoroutineScope()

    // Android's own speech engines: SpeechRecognizer (dictation) and TextToSpeech (read aloud).
    val stt = rememberSpeechInput()
    // One app-wide engine (kept warm, so an auto-read right after opening isn't lost);
    // leaving the chat stops reading.
    val tts = app.voice
    DisposableEffect(Unit) { onDispose { tts.stop() } }
    val autoSpeak by app.store.autoSpeak.collectAsState(initial = false)
    val voicePrefs by app.store.voicePrefs.collectAsState(initial = com.namma.agent.voice.VoicePrefs())
    // Auto-read follows the reply being written; tapping Stop ends it for that reply.
    var autoFor by remember { mutableStateOf<String?>(null) }
    var dictationBase by remember { mutableStateOf("") }
    fun dictate() {
        if (stt.listening) { stt.stop(); return }
        tts.stop()
        dictationBase = input.trim()
        stt.start { text, _ -> input = (dictationBase + " " + text).trim() }
    }
    val speech = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { res ->
        if (res.resultCode == Activity.RESULT_OK) {
            val said = res.data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)?.firstOrNull().orEmpty()
            if (said.isNotBlank()) input = (input.trim() + " " + said).trim()
        }
    }
    val micPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) dictate() else vm.notice.value = "Microphone access is needed to dictate."
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null) vm.attach(ctx, uri, input) { input = "" }
    }
    LaunchedEffect(stt.error) { stt.error?.let { snack.showSnackbar(it); stt.error = null } }
    val liveSessionId by vm.sessionId.collectAsState()
    LaunchedEffect(liveSessionId) { onSessionId(liveSessionId) }
    androidx.compose.runtime.SideEffect { onSignal(busy, stt.listening, stt.level) }
    val imeOpen = com.namma.agent.ui.components.rememberImeOpen()
    // Read replies aloud while they stream: the first sentence starts as soon as it's written.
    val live = vm.messages.lastOrNull()?.takeIf { it.role == "assistant" && it.id.startsWith("live-") }
    LaunchedEffect(live?.id, autoSpeak) { if (autoSpeak && live != null && live.streaming) autoFor = live.id }
    LaunchedEffect(live?.id, live?.text, live?.streaming, autoFor) {
        if (live != null && autoFor == live.id) tts.stream(live.id, live.text, done = !live.streaming)
    }
    LaunchedEffect(linkState, autoPrompt) {
        if (autoPrompt != null && !autoSent && linkState == LinkState.Online && vm.send(autoPrompt)) autoSent = true
    }
    LaunchedEffect(notice) { notice?.let { snack.showSnackbar(it); vm.notice.value = null } }
    val count = vm.messages.size
    val lastLen = vm.messages.lastOrNull()?.text?.length ?: 0
    // New messages are inserted at index 0 of the reversed list and the list keeps its anchor
    // on the item you were looking at, so "at the bottom" reads as index 2 after a send (seen live:
    // the reply arrived off-screen). A send always jumps to the newest; streaming follows when near it.
    LaunchedEffect(count) {
        if (vm.messages.lastOrNull()?.role == "user" || list.firstVisibleItemIndex <= 3) list.scrollToItem(0)
    }
    LaunchedEffect(lastLen) { if (list.firstVisibleItemIndex <= 1) list.scrollToItem(0) }

    // The agent's real default (its active model profile — /api/config "model_id"), never a
    // placeholder the server ships with; with nothing configured the chip says so.
    val defaultId = config?.s("model_id").orEmpty()
    val defaultModel = models.firstOrNull { it.s("id") == defaultId }?.let { it.s("label").ifBlank { it.s("model") } }
        ?: config?.s("model").orEmpty()
    val modelLabel = models.firstOrNull { it.s("id") == modelId }?.let { it.s("label").ifBlank { it.s("model") } }
        ?: defaultModel.ifBlank { if (models.isEmpty()) "No model set up" else "Default model" }
    val lastAssistantId = vm.messages.lastOrNull { it.role == "assistant" }?.id
    val fences: Map<String, @Composable (String) -> Unit> = mapOf(
        "question" to { src ->
            val qid = remember(src) { Regex("\"id\"\\s*:\\s*\"([^\"]+)\"").find(src)?.groupValues?.get(1).orEmpty() }
            QuestionCard(src, vm.questions[qid], enabled = !busy) { text -> vm.send(text) }
        },
        "secret" to { src -> SecretCard(src) { saved -> vm.send("[setup] saved $saved to the vault.") } },
        "signin" to { src -> com.namma.agent.ui.screens.ChatSigninCard(src) { report -> vm.send(report) } },
        // On the phone there's no Setup mode: keys go in Settings' secure fields instead.
        "setup-switch" to { src -> if (app.link.value?.isDevice != true) SetupSwitchCard(src) { text -> vm.setMode("setup"); vm.send(text) } },
        "replies" to { _ -> },
        // Embedded windows (2026-12-15): a route or a place on a map, a UPI payment.
        "route" to { src -> com.namma.agent.ui.components.RouteCard(src) },
        "place" to { src -> com.namma.agent.ui.components.PlaceCard(src) },
        "payment" to { src -> com.namma.agent.ui.components.PaymentCard(src) },
        "checkout" to { src -> com.namma.agent.ui.components.CheckoutCard(src) },
    )

    Box(Modifier.fillMaxSize()) {
        if (t.ember) Box(Modifier.fillMaxSize().background(t.bg))
        else ChatBackdrop(mode = if (role.isNotBlank()) "agent" else mode, busy = busy)
        Column(Modifier.fillMaxSize().statusBarsPadding().imePadding()) {
            if (!embedded) ChatTopBar(
                title = title.ifBlank { if (sessionId == null) "New chat" else "Chat" },
                subtitle = listOf(role, subtitle).filter { it.isNotBlank() }.joinToString(" · ").ifBlank { null },
                onBack = onBack,
                menu = {
                    Box {
                        Row {
                            val working = vm.runs.count { it.active }
                            IconButton(onClick = { workspace = if (vm.runs.isNotEmpty()) "runs" else if (vm.todos.isNotEmpty()) "plan" else "files" }) {
                                Box {
                                    Icon(T.LayoutGrid, contentDescription = if (working > 0) "Workspace, $working sub-agents working" else "Workspace: runs, plan, files")
                                    if (working > 0) Box(Modifier.align(Alignment.TopEnd).size(8.dp).clip(CircleShape).background(t.accent))
                                }
                            }
                            IconButton(onClick = { menu = true }) { Icon(T.DotsVertical, contentDescription = "More options") }
                        }
                        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                            DropdownMenuItem(text = { Text("Read replies aloud") }, leadingIcon = { Icon(T.Volume, null) },
                                trailingIcon = { Switch(checked = autoSpeak, onCheckedChange = null) },
                                onClick = { scope.launch { app.store.setAutoSpeak(!autoSpeak) } })
                            DropdownMenuItem(text = { Text("Rename") }, leadingIcon = { Icon(T.Pencil, null) },
                                onClick = { menu = false; renaming = true }, enabled = vm.sessionId.value != null)
                            DropdownMenuItem(text = { Text("Refresh") }, leadingIcon = { Icon(T.Refresh, null) },
                                onClick = { menu = false; vm.load() }, enabled = vm.sessionId.value != null)
                            DropdownMenuItem(text = { Text("Delete chat") }, leadingIcon = { Icon(T.Trash, null) },
                                onClick = { menu = false; deleting = true }, enabled = vm.sessionId.value != null)
                        }
                    }
                },
            )
            if (embedded) Spacer(Modifier.size(com.namma.agent.ui.components.ShellBarHeight))
            if (linkState != LinkState.Online) ConnectionStrip(linkState)
            Box(Modifier.weight(1f).fillMaxWidth()) {
                when {
                    loading && vm.messages.isEmpty() -> Box(Modifier.fillMaxSize(), Alignment.Center) { CircularProgressIndicator() }
                    loadError != null && vm.messages.isEmpty() -> ErrorState(loadError!!, { vm.load() })
                    vm.messages.isEmpty() -> Welcome(name, mode, isLearning, embedded) { input = it }
                    else -> CompositionLocalProvider(LocalFenceRenderers provides fences,
                        com.namma.agent.ui.components.LocalRenderErrors provides { k, err, snip -> vm.reportRenderError(k, err, snip) }) {
                        LazyColumn(
                            state = list, reverseLayout = true, modifier = Modifier.fillMaxSize(),
                            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp),
                            verticalArrangement = if (t.ember) Arrangement.spacedBy(16.dp, Alignment.Bottom) else Arrangement.spacedBy(16.dp),
                        ) {
                            moduleDone?.let { md -> item(key = "module-done") { ModuleDoneCard(md) { vm.continueToNext(onOpenSession) } } }
                            if (queued) item(key = "queued") {
                                Text("Queued — waiting for the previous reply…", style = MaterialTheme.typography.labelMedium, color = t.fgMuted)
                            }
                            items(vm.messages.asReversed(), key = { it.id }) { m ->
                                MessageRow(m, name, budget = turnBudget,
                                    speaking = tts.speakingId == m.id,
                                    quickReplies = if (m.id == lastAssistantId && !busy) quickReplies(m.text) else emptyList(),
                                    onReply = { vm.send(it) },
                                    onSpeak = { txt -> autoFor = null; if (tts.speakingId == m.id) tts.stop() else tts.speak(m.id, txt) },
                                    onRetry = { p -> vm.retry(p) })
                            }
                        }
                    }
                }
            }
            val reading = tts.speakingId?.takeIf { id -> vm.messages.any { it.id == id } }
            AnimatedVisibility(reading != null) {
                ReadAloudBar(
                    index = tts.index, total = tts.total, paused = tts.paused, rate = voicePrefs.rate,
                    onPause = { tts.pause() }, onResume = { tts.resume() }, onSkip = { tts.skip(it) },
                    onStop = { autoFor = null; tts.stop() },
                    onRate = { r -> scope.launch { app.store.setTtsRate(r) } },
                )
            }
            // Docked above the composer: only the CURRENT prompt's runs and plan (desktop parity);
            // every prompt's live in the workspace sheet.
            val dockRuns = com.namma.agent.data.currentPromptRuns(vm.runs, vm.messages)
            val lastPrompt = vm.messages.lastOrNull { it.role == "user" }
            val dockPlan = if (todosFor != null && lastPrompt != null && todosFor == (lastPrompt.dbId ?: lastPrompt.id)) vm.todos.toList() else emptyList()
            AnimatedVisibility(dockRuns.isNotEmpty()) { RunsStrip(dockRuns, onCancel = { vm.cancelRun(it) }) }
            AnimatedVisibility(dockPlan.isNotEmpty()) { TodoStrip(dockPlan) }
            vm.approvals.forEach { a -> ApprovalCard(a, onAnswer = { ok, session, sig, cvc -> vm.answerApproval(a, ok, session, sig, cvc) }) }
            val extras = if (!embedded) emptyList() else buildList {
                add(MenuAction("Workspace: runs, plan, files", T.LayoutGrid) { workspace = if (vm.runs.isNotEmpty()) "runs" else if (vm.todos.isNotEmpty()) "plan" else "files" })
                add(MenuAction(if (autoSpeak) "Stop reading replies aloud" else "Read replies aloud", T.Volume) { scope.launch { app.store.setAutoSpeak(!autoSpeak) } })
                if (vm.sessionId.value != null) {
                    add(MenuAction("Rename chat", T.Pencil) { renaming = true })
                    add(MenuAction("Refresh", T.Refresh) { vm.load() })
                    add(MenuAction("Delete chat", T.Trash) { deleting = true })
                }
            }
            Composer(
                extras = extras,
                value = input, onChange = { input = it }, busy = busy, uploading = uploading,
                listening = stt.listening, level = stt.level,
                placeholder = when {
                    isLearning -> "Answer or ask your teacher…"
                    mode == "setup" -> "What should we set up?"
                    mode == "chat" -> "Talk it through with $name…"
                    else -> "Ask $name to do something…"
                },
                mode = mode, lockedRole = role, onMode = { vm.setMode(it) },
                // On the phone there's no Setup mode (models are set up in Settings, Model).
                modes = if (app.link.value?.isDevice == true) MODES.filter { it.id != "setup" } else MODES,
                modelLabel = modelLabel, models = models, modelId = modelId, defaultLabel = defaultModel, onModel = { vm.setModel(it) },
                onSend = { if (vm.send(input)) input = "" },
                onStop = { vm.stop() },
                onMic = {
                    when {
                        stt.listening -> stt.stop()
                        stt.available && stt.hasPermission() -> dictate()
                        stt.available -> micPermission.launch(android.Manifest.permission.RECORD_AUDIO)
                        else -> {
                            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                                .putExtra(RecognizerIntent.EXTRA_PROMPT, "Speak to $name")
                            runCatching { speech.launch(intent) }.onFailure { vm.notice.value = "Voice input isn't available on this phone." }
                        }
                    }
                },
                onAttach = { picker.launch("*/*") },
            )
            // Room for the shell's capsule under the composer (it hides while typing).
            if (embedded && !imeOpen) Spacer(Modifier.size(74.dp))
        }
        SnackbarHost(snack, Modifier.align(Alignment.BottomCenter).padding(bottom = if (embedded) 190.dp else 120.dp))
    }

    workspace?.let { startTab ->
        val files = remember(vm.messages.size, vm.messages.lastOrNull()?.text?.length) { com.namma.agent.data.collectChatFiles(vm.messages) }
        val groups = com.namma.agent.data.promptGroups(vm.messages, vm.runs, vm.todos, todosFor, files)
        WorkspaceSheet(
            groups = groups, working = busy, onDevice = app.link.value?.isDevice == true, initialTab = startTab,
            onJump = { messageId ->
                workspace = null
                val idx = vm.messages.indexOfFirst { it.id == messageId }
                if (idx >= 0) {
                    // The list is reversed (newest at index 0) and may start with the module/queued rows.
                    val extras = (if (moduleDone != null) 1 else 0) + (if (queued) 1 else 0)
                    scope.launch { list.animateScrollToItem(extras + (vm.messages.size - 1 - idx)) }
                }
            },
            onCancelRun = { vm.cancelRun(it) },
            onResumeRun = { r -> workspace = null; vm.send(resumePrompt(r)) },
            onDismiss = { workspace = null },
        )
    }
    if (renaming) TextInputDialog("Rename chat", "Title", title, onConfirm = { vm.rename(it) }, onDismiss = { renaming = false })
    if (deleting) ConfirmDialog("Delete this chat?", "Its messages are removed from your agent. This can't be undone.", "Delete", destructive = true,
        onConfirm = { vm.delete(onBack) }, onDismiss = { deleting = false })
    pw?.let { (_, prompt) -> PasswordDialog(prompt, onSubmit = { vm.answerPassword(it) }) }
}

private fun quickReplies(text: String): List<String> {
    val m = Regex("```replies\\s*\\n([\\s\\S]*?)```").find(text) ?: return emptyList()
    return runCatching { JsonCodec.parseToJsonElement(m.groupValues[1]).arr().strings() }.getOrDefault(emptyList()).take(6)
}

// ── chrome ────────────────────────────────────────────────────────────────────

@Composable
private fun ChatTopBar(title: String, subtitle: String?, onBack: () -> Unit, menu: @Composable () -> Unit) {
    val t = NammaTheme.tokens
    if (t.ember) {
        Box(Modifier.fillMaxWidth().height(68.dp).padding(horizontal = 14.dp)) {
            com.namma.agent.ui.components.ChromeCircle(T.ArrowLeft, "Back", Modifier.align(Alignment.CenterStart), onClick = onBack)
            Column(Modifier.align(Alignment.Center).padding(horizontal = 104.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                Text(title, style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold), maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (!subtitle.isNullOrBlank()) Text(subtitle, style = MaterialTheme.typography.labelMedium, color = t.fgMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            Box(Modifier.align(Alignment.CenterEnd)) { menu() }
        }
        return
    }
    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onBack) { Icon(T.ArrowLeft, contentDescription = "Back") }
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (!subtitle.isNullOrBlank()) Text(subtitle, style = MaterialTheme.typography.labelMedium, color = t.fgMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        menu()
    }
}

@Composable
private fun ConnectionStrip(state: LinkState) {
    val t = NammaTheme.tokens
    val text = when (state) {
        LinkState.Connecting -> "Connecting to your agent…"
        LinkState.Unauthorized -> "This phone was unlinked. Pair it again in Settings → Servers."
        else -> "Offline — reconnecting automatically"
    }
    Row(
        Modifier.fillMaxWidth().background(t.accentWash.copy(alpha = 0.9f)).padding(horizontal = 16.dp, vertical = 8.dp)
            .semantics { liveRegion = LiveRegionMode.Polite },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (state == LinkState.Connecting) CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp)
        else Icon(T.WifiOff, null, Modifier.size(16.dp), tint = t.fgMuted)
        Spacer(Modifier.width(10.dp))
        Text(text, style = MaterialTheme.typography.labelLarge, color = t.fg)
    }
}

/** The desktop's empty-chat hero: the solid coin, "Hey, I'm …", persona coins, ideas. */
@Composable
private fun Welcome(name: String, mode: String, learning: Boolean, embedded: Boolean = false, onPick: (String) -> Unit) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val ideas = when {
        learning -> listOf("Start the lesson", "Explain it with a diagram", "Quiz me")
        mode == "setup" -> listOf("Connect a model", "Set up Telegram", "Add an MCP server", "Connect my email")
        mode == "chat" -> listOf("Help me think through a decision", "Explain something simply", "Brainstorm ideas")
        else -> listOf("Plan my day", "Summarise today's news", "Explain a concept with a diagram", "What can you do?")
    }
    var personas by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var active by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) {
        runCatching { app.link.value?.api?.get("/api/personas") }.getOrNull()?.let { r ->
            personas = r.objs("personas"); active = r.s("active")
        }
    }
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 24.dp, vertical = 24.dp),
        verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        if (!t.ember) { Medallion(84.dp, solid = true, contentDescription = name); Spacer(Modifier.size(20.dp)) }
        else if (!embedded) { com.namma.agent.ui.components.NammaOrb(96.dp, contentDescription = name); Spacer(Modifier.size(22.dp)) }
        Text("Hey, I'm $name.", style = if (t.ember) MaterialTheme.typography.headlineMedium else MaterialTheme.typography.headlineSmall, textAlign = TextAlign.Center)
        Spacer(Modifier.size(4.dp))
        Text(
            when (mode) {
                "setup" -> "Tell me what to connect — I'll walk you through it."
                "chat" -> "Let's talk it through."
                else -> "Ask me to do something — I'll show my work."
            },
            style = MaterialTheme.typography.bodyMedium, color = t.fgMuted, textAlign = TextAlign.Center,
        )
        if (personas.size > 1) {
            Spacer(Modifier.size(18.dp))
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                personas.forEach { p ->
                    Box(Modifier.clip(CircleShape).clickable(onClickLabel = "Use ${p.s("name")}") {
                        scope.launch {
                            runCatching { app.link.value?.api?.post("/api/persona", jsonOf("id" to p.s("id"))) }
                            active = p.s("id")
                        }
                    }) { PersonaCoin(p.s("id"), p.s("name"), 40.dp, portrait = p.s("portrait"), active = p.s("id") == active) }
                }
            }
            personas.firstOrNull { it.s("id") == active }?.let {
                Text(listOf(it.s("name"), it.s("title")).filter { s -> s.isNotBlank() }.joinToString(" · "),
                    style = MaterialTheme.typography.labelMedium, color = t.fgSubtle, modifier = Modifier.padding(top = 6.dp))
            }
        }
        Spacer(Modifier.size(22.dp))
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            ideas.forEach { idea ->
                Surface(
                    onClick = { onPick(idea) }, shape = if (t.ember) CircleShape else RoundedCornerShape(10.dp),
                    color = if (t.ember) t.surface else t.surfaceRaised.copy(alpha = 0.85f), border = if (t.ember && t.dark) null else BorderStroke(1.dp, t.border),
                    modifier = Modifier.heightIn(min = TouchTarget),
                ) {
                    Box(Modifier.padding(horizontal = 14.dp, vertical = 10.dp), contentAlignment = Alignment.Center) {
                        Text(idea, style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }
        }
    }
}

// ── messages ────────────────────────────────────────────────────────────────

@Composable
private fun MessageRow(
    m: Msg, name: String, speaking: Boolean, quickReplies: List<String>, onReply: (String) -> Unit,
    onSpeak: (String) -> Unit, onRetry: (String) -> Unit, budget: Long = 0,
) {
    val t = NammaTheme.tokens
    when (m.role) {
        "user" -> UserBubble(m.text)
        "error" -> Surface(color = t.danger.copy(alpha = 0.08f), shape = RoundedCornerShape(14.dp),
            border = BorderStroke(1.dp, t.danger.copy(alpha = 0.3f)), modifier = Modifier.fillMaxWidth()) {
            Row(Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(T.AlertTriangle, null, tint = t.danger)
                Spacer(Modifier.width(10.dp))
                Text(m.text, color = t.fg, modifier = Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                m.failedPrompt?.takeIf { it.isNotBlank() }?.let { p -> TextButton(onClick = { onRetry(p) }) { Text("Retry") } }
            }
        }
        else -> AssistantMessage(m, name, speaking, quickReplies, onReply, onSpeak, budget)
    }
}

@Composable
private fun UserBubble(text: String) {
    val t = NammaTheme.tokens
    val answer = Regex("""^\[answer q=[^\]]+]\s*(\{.*\})\s*$""", RegexOption.DOT_MATCHES_ALL).find(text)
    val system = text.startsWith("[build path]") || text.startsWith("[setup]") || text.startsWith("[start lesson]")
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
        when {
            system -> SmallChip(when {
                text.startsWith("[setup]") -> text.removePrefix("[setup]").trim().replaceFirstChar { it.uppercase() }
                text.startsWith("[start lesson]") -> "Starting the lesson…"
                else -> "Building the learning path…"
            })
            answer != null -> {
                // Message.jsx AnswerBubble: the card shows the question; this shows the whole answer.
                val (shown, confidence) = remember(text) { parseAnswer(answer.groupValues[1]) }
                Surface(
                    color = t.accentWash.copy(alpha = 0.88f), shape = RoundedCornerShape(18.dp, 18.dp, 6.dp, 18.dp),
                    border = BorderStroke(1.dp, t.border.copy(alpha = 0.8f)), modifier = Modifier.widthIn(max = 320.dp),
                ) {
                    Text(
                        buildAnnotatedString {
                            withStyle(SpanStyle(color = t.fgSubtle, fontSize = 11.sp, letterSpacing = 1.sp)) { append("ANSWER  ") }
                            append(shown.ifBlank { "(sent)" })
                            if (confidence.isNotBlank()) withStyle(SpanStyle(color = t.fgSubtle, fontSize = 12.sp)) { append("  · $confidence") }
                        },
                        style = MaterialTheme.typography.bodyMedium, color = t.fg,
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 10.dp),
                    )
                }
            }
            t.ember -> Surface(color = t.userBubble, shape = RoundedCornerShape(22.dp), modifier = Modifier.widthIn(max = 310.dp)) {
                SelectionContainer { Text(text, style = MaterialTheme.typography.bodyLarge, color = t.userBubbleFg, modifier = Modifier.padding(horizontal = 18.dp, vertical = 11.dp)) }
            }
            else -> Surface(
                color = t.accentWash.copy(alpha = 0.88f), shape = RoundedCornerShape(18.dp, 18.dp, 6.dp, 18.dp),
                border = BorderStroke(1.dp, t.border.copy(alpha = 0.8f)), modifier = Modifier.widthIn(max = 320.dp),
            ) {
                SelectionContainer { Text(text, style = MaterialTheme.typography.bodyLarge, color = t.fg, modifier = Modifier.padding(horizontal = 16.dp, vertical = 10.dp)) }
            }
        }
    }
}

@Composable
private fun SmallChip(text: String) {
    val t = NammaTheme.tokens
    Text(text, style = MaterialTheme.typography.labelMedium, color = t.fgMuted, maxLines = 2,
        modifier = Modifier.clip(RoundedCornerShape(8.dp)).background(t.surfaceRaised.copy(alpha = 0.8f))
            .border(1.dp, t.border, RoundedCornerShape(8.dp)).padding(horizontal = 10.dp, vertical = 6.dp))
}

@Composable
private fun AssistantMessage(m: Msg, name: String, speaking: Boolean, quickReplies: List<String>, onReply: (String) -> Unit, onSpeak: (String) -> Unit, budget: Long = 0) {
    val clipboard = LocalClipboardManager.current
    val ctx = LocalContext.current
    val t = NammaTheme.tokens
    Column(Modifier.fillMaxWidth().animateContentSize(androidx.compose.animation.core.spring(dampingRatio = 1f, stiffness = 380f))) {
        if (!t.ember) Row(verticalAlignment = Alignment.CenterVertically) {
            Medallion(26.dp, glow = false)
            Spacer(Modifier.width(8.dp))
            Text(name, style = MaterialTheme.typography.labelLarge, color = t.fg)
            if (m.streaming) { Spacer(Modifier.width(8.dp)); TypingDots() }
        }
        if (m.steps.isNotEmpty()) { if (!t.ember) Spacer(Modifier.size(8.dp)); StepsBlock(m.steps, m.streaming); if (t.ember) Spacer(Modifier.size(6.dp)) }
        if (t.ember && m.streaming && m.text.isBlank() && m.steps.isEmpty()) {
            com.namma.agent.ui.components.ShimmerText("Thinking…", Modifier.padding(horizontal = 6.dp, vertical = 8.dp))
        }
        if (m.text.isNotBlank()) {
            if (t.ember) Surface(color = t.bubble, shape = RoundedCornerShape(22.dp), modifier = Modifier.fillMaxWidth()) {
                Box(Modifier.padding(horizontal = 18.dp, vertical = 13.dp)) { SelectionContainer { Markdown(m.text) } }
            } else {
                Spacer(Modifier.size(8.dp))
                SelectionContainer { Markdown(m.text + if (m.streaming) " ▍" else "") }
            }
        }
        if (quickReplies.isNotEmpty()) {
            Spacer(Modifier.size(10.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                quickReplies.forEach { r ->
                    Surface(onClick = { onReply(r) }, shape = RoundedCornerShape(10.dp), color = t.accentWash,
                        border = BorderStroke(1.dp, t.accent.copy(alpha = 0.35f)), modifier = Modifier.heightIn(min = TouchTarget)) {
                        Box(Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) { Text(r, color = t.accentDeep, style = MaterialTheme.typography.labelLarge) }
                    }
                }
            }
        }
        if (!m.streaming && m.text.isNotBlank()) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = { clipboard.setText(AnnotatedString(m.text)) }) { Icon(T.Copy, "Copy reply", Modifier.size(18.dp), tint = t.fgSubtle) }
                IconButton(onClick = { onSpeak(m.text) }) {
                    Icon(if (speaking) T.PlayerStop else T.Volume, if (speaking) "Stop reading" else "Read aloud", Modifier.size(18.dp), tint = t.fgSubtle)
                }
                IconButton(onClick = {
                    ctx.startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, m.text), "Share reply"))
                }) { Icon(T.Share, "Share reply", Modifier.size(18.dp), tint = t.fgSubtle) }
                turnStats(m, budget)?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = t.fgSubtle,
                    modifier = Modifier.semantics { contentDescription = "Reply stats: $it" }) }
            }
        }
    }
}

@Composable
private fun TypingDots() {
    val tr = rememberInfiniteTransition(label = "dots")
    val a by tr.animateFloat(0.3f, 1f, infiniteRepeatable(tween(600), RepeatMode.Reverse), label = "a")
    Row(Modifier.semantics { contentDescription = "Working" }) {
        repeat(3) { i -> Box(Modifier.padding(horizontal = 2.dp).size(6.dp).alpha(if (i == 1) 1.3f - a else a).clip(CircleShape).background(NammaTheme.tokens.accent)) }
    }
}

@Composable
private fun StepsBlock(steps: List<Step>, live: Boolean) {
    val t = NammaTheme.tokens
    var open by rememberSaveable { mutableStateOf(false) }
    val tools = steps.count { it.kind == "tool" }
    val running = steps.lastOrNull { it.running }
    val label = when {
        running != null -> "Using ${pretty(running.title)}…"
        tools > 0 -> "Used $tools tool${if (tools == 1) "" else "s"}"
        else -> "Thought it through"
    }
    Surface(shape = RoundedCornerShape(if (t.ember) 20.dp else 12.dp), color = if (t.ember) t.bubble else t.surfaceRaised.copy(alpha = 0.85f),
        border = if (t.ember) null else BorderStroke(1.dp, t.border), modifier = Modifier.fillMaxWidth()) {
        Column {
            Row(
                Modifier.fillMaxWidth().heightIn(min = TouchTarget).clickable(onClickLabel = if (open) "Hide steps" else "Show steps") { open = !open }.padding(horizontal = if (t.ember) 16.dp else 12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (running != null || live) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                else Icon(T.Tool, null, Modifier.size(16.dp), tint = if (t.ember) t.fgMuted else t.accent)
                Spacer(Modifier.width(10.dp))
                Text(label, style = MaterialTheme.typography.labelLarge, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                Icon(if (open) T.ChevronUp else T.ChevronDown, null, tint = t.fgSubtle)
            }
            AnimatedVisibility(open) {
                Column(Modifier.padding(start = 12.dp, end = 12.dp, bottom = 10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    steps.forEach { s ->
                        Row {
                            Icon(
                                when { s.kind == "thinking" -> T.Brain; s.running -> T.Circle; s.ok == false -> T.AlertTriangle; else -> T.CircleCheck },
                                null, Modifier.size(16.dp).padding(top = 2.dp), tint = if (s.ok == false) t.danger else t.fgSubtle,
                            )
                            Spacer(Modifier.width(8.dp))
                            Column(Modifier.weight(1f)) {
                                Text(pretty(s.title), style = MaterialTheme.typography.labelLarge)
                                if (s.detail.isNotBlank()) Text(s.detail, style = MaterialTheme.typography.bodySmall, color = t.fgMuted, maxLines = 6, overflow = TextOverflow.Ellipsis)
                                s.why?.takeIf { it.notable }?.let { WhyLine(it) }
                            }
                        }
                    }
                }
            }
        }
    }
}

/** Phase 17.7: "Why?" under a tool step — the gate's headline, opening to its reasons. */
@Composable
internal fun WhyLine(why: com.namma.agent.data.Why) {
    val t = NammaTheme.tokens
    var open by rememberSaveable { mutableStateOf(false) }
    val tone = when (why.outcome) { "block" -> t.danger; "ask" -> t.warning; else -> t.success }
    Column(Modifier.padding(top = 2.dp)) {
        Text(
            if (open) "Hide why" else if (why.outcome == "allow") "Why was this allowed?" else "Why? · ${why.headline}",
            style = MaterialTheme.typography.bodySmall, color = tone,
            modifier = Modifier.heightIn(min = TouchTarget).clickable(onClickLabel = if (open) "Hide why" else "Show why") { open = !open }
                .wrapContentHeight(Alignment.CenterVertically),
        )
        AnimatedVisibility(open) {
            Column {
                Text(why.headline, style = MaterialTheme.typography.labelMedium, color = tone)
                if (why.body.isNotBlank()) Text(why.body, style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
            }
        }
    }
}

/**
 * "1.2s to first token · 1,318 of 20,000 tokens" — Message.jsx TurnStats, plus the turn
 * budget from Settings → Behavior when one is set (and the cache reads, when any).
 */
internal fun turnStats(m: Msg, budget: Long): String? {
    val ttft = m.clientSeconds ?: m.seconds          // the phone's own measure first (Phase 15.5)
    if (m.tokens <= 0 && ttft == null) return null
    val bits = mutableListOf<String>()
    ttft?.let { bits += "%.1fs to first token".format(it) }
    val approx = if (m.estimated) "~" else ""
    if (m.tokens > 0) bits += approx + (if (budget > 0) "%,d of %,d tokens".format(m.tokens, budget) else "%,d tokens".format(m.tokens)) +
        if (m.cached > 0) " (+%,d cached)".format(m.cached) else ""
    m.cost?.let { usd ->
        val inr = m.costInr?.let { " (₹%.${if (it < 1) 2 else 1}f)".format(it) } ?: ""
        bits += (if (m.costPartial) "≥" else "") + fmtUsd(usd) + inr
    }
    if (m.subTokens > 0) bits += "incl. sub-agents %,d".format(m.subTokens)
    return bits.joinToString(" · ")
}

/** "$0.0005", "$0.046", "$2.50" — Message.jsx fmtCost. */
internal fun fmtUsd(usd: Double): String = when {
    usd == 0.0 -> "$0"
    usd < 0.01 -> "$%.4f".format(usd)
    usd < 1 -> "$%.3f".format(usd)
    else -> "$%.2f".format(usd)
}

private fun pretty(tool: String) = tool.replace('_', ' ').replaceFirstChar { it.uppercase() }

@Composable
private fun TodoStrip(todos: List<Todo>) {
    val t = NammaTheme.tokens
    var open by rememberSaveable { mutableStateOf(false) }
    val done = todos.count { it.status == "completed" || it.status == "done" }
    Surface(color = t.surfaceRaised.copy(alpha = 0.92f), border = BorderStroke(1.dp, t.border), shape = RoundedCornerShape(12.dp),
        modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp)) {
        Column(Modifier.padding(horizontal = 14.dp)) {
            Row(Modifier.fillMaxWidth().heightIn(min = TouchTarget).clickable(onClickLabel = "Toggle plan") { open = !open }, verticalAlignment = Alignment.CenterVertically) {
                Icon(T.ListCheck, null, Modifier.size(16.dp), tint = t.accent)
                Spacer(Modifier.width(8.dp))
                Text("Plan · $done/${todos.size} done", style = MaterialTheme.typography.labelLarge, modifier = Modifier.weight(1f))
                Icon(if (open) T.ChevronDown else T.ChevronUp, null, tint = t.fgSubtle)
            }
            AnimatedVisibility(open) {
                Column(Modifier.padding(bottom = 8.dp)) {
                    todos.forEach { td ->
                        val complete = td.status == "completed" || td.status == "done"
                        Row(Modifier.padding(vertical = 3.dp)) {
                            Icon(if (complete) T.CircleCheck else T.Circle, null, Modifier.size(18.dp), tint = if (complete) t.accent else t.fgSubtle)
                            Spacer(Modifier.width(8.dp))
                            Text(td.text, style = MaterialTheme.typography.bodyMedium)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ApprovalCard(a: Approval, onAnswer: (approved: Boolean, forSession: Boolean, signature: String?, cvc: String?) -> Unit) {
    val t = NammaTheme.tokens
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var signing by remember(a.id) { mutableStateOf(false) }
    var err by remember(a.id) { mutableStateOf("") }
    var cvc by remember(a.id) { mutableStateOf("") }
    var cvcLen by remember(a.id) { mutableStateOf(3) }
    val cvcReady = !a.needsCvc || cvc.length == cvcLen
    Surface(
        color = t.surfaceRaised, shape = RoundedCornerShape(16.dp), border = BorderStroke(1.dp, t.warning.copy(alpha = 0.5f)),
        modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp).semantics { liveRegion = LiveRegionMode.Assertive },
    ) {
        Column(Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(if (a.challenge != null) T.Fingerprint else T.ShieldCheck, null, tint = t.warning)
                Spacer(Modifier.width(8.dp))
                Text("Allow ${pretty(a.tool)}?", style = MaterialTheme.typography.titleSmall)
            }
            if (a.remote) Text("Asked from your computer", style = MaterialTheme.typography.labelSmall, color = t.fgSubtle, modifier = Modifier.padding(top = 4.dp))
            if (a.preview.isNotBlank()) Text(a.preview, style = MaterialTheme.typography.bodyMedium, color = t.fg, modifier = Modifier.padding(top = 6.dp))
            if (a.args.isNotBlank()) Text(a.args, style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace), color = t.fgMuted,
                maxLines = 4, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 6.dp))
            if (a.reason.isNotBlank()) Text((if (a.warning) "⚠ " else "") + a.reason, style = MaterialTheme.typography.bodySmall,
                color = if (a.warning) t.danger else t.fgMuted, modifier = Modifier.padding(top = 6.dp))
            if (a.challenge != null) Text("This one sends or pays in your name, so it needs your fingerprint (or screen lock).",
                style = MaterialTheme.typography.labelSmall, color = t.fgSubtle, modifier = Modifier.padding(top = 6.dp))
            if (a.mismatch) Text("This approval doesn't match the action it would run, so it can't be signed. Deny it.",
                style = MaterialTheme.typography.bodySmall, color = t.danger, modifier = Modifier.padding(top = 6.dp))
            if (a.needsCvc && !a.mismatch) {
                // Nod-style: the security code goes in the same card as the amount, then the fingerprint.
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 10.dp)) {
                    Text("Security code of the card", style = MaterialTheme.typography.titleSmall, color = t.fg, modifier = Modifier.weight(1f))
                    androidx.compose.material3.TextButton(onClick = { cvcLen = if (cvcLen == 3) 4 else 3; cvc = "" }) { Text(if (cvcLen == 3) "4 digits?" else "3 digits?") }
                }
                com.namma.agent.ui.components.CodeBoxes(cvc, { cvc = it }, cvcLen, "Card security code", secret = true, autoFocus = false)
                Text("Used once for this payment, never saved.", style = MaterialTheme.typography.labelSmall, color = t.fgSubtle, modifier = Modifier.padding(top = 6.dp))
            }
            if (err.isNotBlank()) Text(err, style = MaterialTheme.typography.bodySmall, color = t.danger, modifier = Modifier.padding(top = 6.dp))
            Spacer(Modifier.size(12.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                DeskButton("Deny", ghost = true, enabled = !signing) { onAnswer(false, false, null, null) }
                // A target that came from outside content is asked about every time, and so is a signed step.
                if (!a.warning && a.challenge == null) DeskButton("Always here", ghost = true) { onAnswer(true, true, null, null) }
                val ch = a.challenge
                if (a.mismatch) Unit
                else if (ch == null) DeskButton("Allow") { onAnswer(true, false, null, null) }
                else DeskButton(if (signing) "Confirming…" else if (a.needsCvc) "Pay with fingerprint" else "Allow with fingerprint", icon = T.Fingerprint, enabled = !signing && cvcReady) {
                    signing = true; err = ""
                    scope.launch {
                        when (val r = com.namma.agent.ui.components.signWithBiometric(ctx, "Allow ${pretty(a.tool)}?", a.args.take(80), ch.second)) {
                            is com.namma.agent.ui.components.Signed.Ok -> onAnswer(true, false, r.signature, cvc.takeIf { a.needsCvc })
                            com.namma.agent.ui.components.Signed.Cancelled -> Unit
                            is com.namma.agent.ui.components.Signed.Unavailable -> err = r.reason
                        }
                        signing = false
                    }
                }
            }
        }
    }
}

/** The desktop's two button styles: accent fill (`_btn`) and hairline ghost (`_btnGhost`). */
@Composable
fun DeskButton(text: String, ghost: Boolean = false, enabled: Boolean = true, icon: ImageVector? = null, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val t = NammaTheme.tokens
    Surface(
        onClick = onClick, enabled = enabled, shape = if (t.ember) CircleShape else RoundedCornerShape(10.dp),
        color = if (ghost) Color.Transparent else if (t.ember) t.fg else t.accent,
        contentColor = if (ghost) t.fg else if (t.ember) t.bg else t.accentFg,
        border = if (ghost) BorderStroke(1.dp, if (t.ember) t.fg.copy(alpha = 0.2f) else t.border) else null,
        modifier = modifier.heightIn(min = TouchTarget).alpha(if (enabled) 1f else 0.5f),
    ) {
        Row(Modifier.padding(horizontal = 14.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.Center) {
            if (icon != null) { Icon(icon, null, Modifier.size(17.dp)); Spacer(Modifier.width(8.dp)) }
            Text(text, style = MaterialTheme.typography.labelLarge)
        }
    }
}

@Composable
private fun ModuleDoneCard(md: ModuleDone, onNext: () -> Unit) {
    val t = NammaTheme.tokens
    Surface(color = t.accentWash, shape = RoundedCornerShape(16.dp), border = BorderStroke(1.dp, t.accent.copy(alpha = 0.3f)), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp)) {
            Text("Module complete", style = MaterialTheme.typography.titleLarge)
            Text("${md.moduleTitle} · ${md.done}/${md.total} modules done", style = MaterialTheme.typography.bodyMedium, color = t.fgMuted)
            if (md.nextId != null) { Spacer(Modifier.size(10.dp)); DeskButton("Continue: ${md.nextTitle ?: "next module"}", onClick = onNext) }
        }
    }
}

// ── composer (Composer.jsx) ─────────────────────────────────────────────────

@Composable
private fun Composer(
    value: String, onChange: (String) -> Unit, busy: Boolean, uploading: Boolean, placeholder: String,
    mode: String, lockedRole: String, onMode: (String) -> Unit, modes: List<ModeSpec> = MODES,
    modelLabel: String, models: List<JsonObject>, modelId: String, defaultLabel: String = "", onModel: (String) -> Unit,
    onSend: () -> Unit, onStop: () -> Unit, onMic: () -> Unit, onAttach: () -> Unit,
    listening: Boolean = false, level: Float = 0f, extras: List<MenuAction> = emptyList(),
) {
    val t = NammaTheme.tokens
    if (t.ember) {
        EmberComposer(value, onChange, busy, uploading, placeholder, mode, lockedRole, onMode, modes, modelLabel, models, modelId, defaultLabel,
            onModel, onSend, onStop, onMic, onAttach, listening, level, extras)
        return
    }
    Surface(
        shape = RoundedCornerShape(18.dp), color = t.surfaceRaised.copy(alpha = 0.92f), border = BorderStroke(1.dp, t.border.copy(alpha = 0.8f)),
        modifier = Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 12.dp, vertical = 8.dp)
            .shadow(6.dp, RoundedCornerShape(18.dp), ambientColor = Color.Black.copy(alpha = 0.08f), spotColor = Color.Black.copy(alpha = 0.08f)),
    ) {
        Column(Modifier.padding(horizontal = 8.dp, vertical = 6.dp)) {
            TextField(
                value = value, onValueChange = onChange, placeholder = { Text(placeholder, color = t.fgSubtle, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                maxLines = 6,
                colors = TextFieldDefaults.colors(
                    focusedIndicatorColor = Color.Transparent, unfocusedIndicatorColor = Color.Transparent, disabledIndicatorColor = Color.Transparent,
                    focusedContainerColor = Color.Transparent, unfocusedContainerColor = Color.Transparent,
                ),
                modifier = Modifier.fillMaxWidth().semantics { contentDescription = "Message" },
            )
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = onAttach, enabled = !uploading) {
                    if (uploading) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                    else Icon(T.Paperclip, contentDescription = "Attach a file or photo", tint = t.fgMuted, modifier = Modifier.size(20.dp))
                }
                ModeChip(mode, lockedRole, onMode, modes)
                ModelChip(modelLabel, models, modelId, defaultLabel, onModel, Modifier.weight(1f))
                val pulse by animateFloatAsState(if (listening) 1f + level * 0.25f else 1f, label = "micPulse")
                IconButton(onClick = onMic, modifier = Modifier.scale(pulse)) {
                    Icon(if (listening) T.PlayerStop else T.Microphone, contentDescription = if (listening) "Stop dictation" else "Speak a message",
                        tint = if (listening) t.danger else t.fgMuted, modifier = Modifier.size(20.dp))
                }
                when {
                    busy && value.isBlank() -> SquareButton(T.PlayerStop, "Stop the reply", t.fg, t.bg, onStop)
                    else -> SquareButton(T.Send, "Send", t.accent, t.accentFg, onSend, enabled = value.isNotBlank())
                }
            }
        }
    }
}

@Composable
private fun ModeChip(mode: String, lockedRole: String, onMode: (String) -> Unit, modes: List<ModeSpec>) {
    val t = NammaTheme.tokens
    var modeMenu by remember { mutableStateOf(false) }
    if (lockedRole.isNotBlank()) {
        Row(Modifier.heightIn(min = 36.dp).padding(horizontal = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            EmblemTile(lockedRole)
            Spacer(Modifier.width(6.dp))
            Text(lockedRole, style = MaterialTheme.typography.bodyMedium)
            Spacer(Modifier.width(4.dp))
            Icon(T.Lock, "locked", Modifier.size(12.dp), tint = t.fgSubtle)
        }
    } else Box {
        val cur = modes.firstOrNull { it.id == mode } ?: modes[0]
        Row(
            Modifier.clip(RoundedCornerShape(8.dp)).clickable(onClickLabel = "Change mode") { modeMenu = true }
                .heightIn(min = 40.dp).padding(horizontal = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            EmblemTile(cur.role)
            Spacer(Modifier.width(6.dp))
            Text(cur.label, style = MaterialTheme.typography.bodyMedium)
            Icon(T.ChevronDown, null, Modifier.size(14.dp), tint = t.fgSubtle)
        }
        AnchoredMenu(expanded = modeMenu, onDismiss = { modeMenu = false }, focusable = false) {
            modes.forEach { m ->
                DropdownMenuItem(
                    leadingIcon = { EmblemTile(m.role) },
                    text = {
                        Column(Modifier.widthIn(max = 260.dp)) {
                            Text("${m.label} · ${m.role}", style = MaterialTheme.typography.labelLarge)
                            Text(m.description, style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                        }
                    },
                    trailingIcon = { if (m.id == mode) Icon(T.Check, null, tint = t.accent) },
                    onClick = { onMode(m.id); modeMenu = false },
                )
            }
        }
    }
}

@Composable
private fun ModelChip(modelLabel: String, models: List<JsonObject>, modelId: String, defaultLabel: String, onModel: (String) -> Unit, modifier: Modifier = Modifier) {
    val t = NammaTheme.tokens
    var modelMenu by remember { mutableStateOf(false) }
    Box(modifier) {
                        Row(
                            Modifier.clip(RoundedCornerShape(8.dp)).clickable(onClickLabel = "Choose a model") { modelMenu = true }
                                .heightIn(min = 40.dp).padding(horizontal = 6.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(modelLabel, style = MaterialTheme.typography.bodyMedium, color = t.fgMuted, maxLines = 1, overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.widthIn(max = 150.dp))
                            Icon(T.ChevronDown, null, Modifier.size(14.dp), tint = t.fgSubtle)
                        }
                        AnchoredMenu(expanded = modelMenu, onDismiss = { modelMenu = false }, focusable = false) {
                            DropdownMenuItem(text = { Text(if (defaultLabel.isNotBlank()) "Default · $defaultLabel" else "Default model") }, trailingIcon = { if (modelId.isBlank()) Icon(T.Check, null, tint = t.accent) },
                                onClick = { onModel(""); modelMenu = false })
                            models.forEach { m ->
                                DropdownMenuItem(
                                    text = { Column { Text(m.s("label").ifBlank { m.s("model") }); Text(listOf(m.s("provider"), m.s("model")).filter { it.isNotBlank() }.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = t.fgMuted) } },
                                    trailingIcon = { if (m.s("id") == modelId) Icon(T.Check, null, tint = t.accent) },
                                    onClick = { onModel(m.s("id")); modelMenu = false },
                                )
                            }
                        }
                    }
}

/** One entry of the composer's "+" menu. */
data class MenuAction(val label: String, val icon: ImageVector, val run: () -> Unit)

/**
 * Ember's composer: one calm pill (+ · message · voice) that opens into two
 * rows the moment you start — the message on top, then mode, model, mic and
 * a round send button. The field never moves, so focus and the keyboard stay put.
 */
@OptIn(androidx.compose.animation.ExperimentalAnimationApi::class)
@Composable
private fun EmberComposer(
    value: String, onChange: (String) -> Unit, busy: Boolean, uploading: Boolean, placeholder: String,
    mode: String, lockedRole: String, onMode: (String) -> Unit, modes: List<ModeSpec>,
    modelLabel: String, models: List<JsonObject>, modelId: String, defaultLabel: String, onModel: (String) -> Unit,
    onSend: () -> Unit, onStop: () -> Unit, onMic: () -> Unit, onAttach: () -> Unit,
    listening: Boolean, level: Float, extras: List<MenuAction>,
) {
    val t = NammaTheme.tokens
    var focused by remember { mutableStateOf(false) }
    // Collapse only once focus has really gone (not for a blip while a menu
    // or the mode/model change redraws), so the rows never flicker shut and back.
    var settledFocus by remember { mutableStateOf(false) }
    LaunchedEffect(focused) { if (focused) settledFocus = true else { kotlinx.coroutines.delay(220); settledFocus = false } }
    val open = focused || settledFocus || value.isNotEmpty()
    val tick = com.namma.agent.ui.components.rememberTick()
    val spec = androidx.compose.animation.core.spring<androidx.compose.ui.unit.IntSize>(dampingRatio = 0.86f, stiffness = 520f)
    Surface(
        shape = RoundedCornerShape(28.dp), color = t.surface,
        border = if (t.dark) null else BorderStroke(1.dp, t.border),
        modifier = Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 14.dp, vertical = 8.dp)
            .shadow(if (t.dark) 0.dp else 10.dp, RoundedCornerShape(28.dp), ambientColor = Color.Black.copy(alpha = 0.10f), spotColor = Color.Black.copy(alpha = 0.10f))
            .animateContentSize(spec),
    ) {
        Column(Modifier.padding(horizontal = 6.dp, vertical = 4.dp)) {
            Row(Modifier.fillMaxWidth().heightIn(min = 52.dp), verticalAlignment = Alignment.CenterVertically) {
                AnimatedVisibility(!open, enter = androidx.compose.animation.fadeIn() + androidx.compose.animation.expandHorizontally(),
                    exit = androidx.compose.animation.fadeOut() + androidx.compose.animation.shrinkHorizontally()) {
                    PlusMenu(uploading, onAttach, extras)
                }
                TextField(
                    value = value, onValueChange = onChange, maxLines = 6,
                    placeholder = { Text(placeholder, color = t.fgSubtle, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyLarge.copy(fontSize = 17.sp)) },
                    textStyle = MaterialTheme.typography.bodyLarge.copy(fontSize = 17.sp),
                    colors = TextFieldDefaults.colors(
                        focusedIndicatorColor = Color.Transparent, unfocusedIndicatorColor = Color.Transparent, disabledIndicatorColor = Color.Transparent,
                        focusedContainerColor = Color.Transparent, unfocusedContainerColor = Color.Transparent, cursorColor = t.fg,
                    ),
                    modifier = Modifier.weight(1f).onFocusChanged { focused = it.isFocused }.semantics { contentDescription = "Message" },
                )
                AnimatedVisibility(!open, enter = androidx.compose.animation.fadeIn() + androidx.compose.animation.expandHorizontally(),
                    exit = androidx.compose.animation.fadeOut() + androidx.compose.animation.shrinkHorizontally()) {
                    // Closed: one round button — stop a reply, or talk.
                    if (busy) RoundAction(T.PlayerStop, "Stop the reply") { tick(true); onStop() }
                    else RoundAction(if (listening) T.PlayerStop else com.namma.agent.ui.components.EmberIcons.Wave,
                        if (listening) "Stop dictation" else "Speak a message", pulse = if (listening) level else 0f) { tick(false); onMic() }
                }
            }
            AnimatedVisibility(open, enter = androidx.compose.animation.fadeIn(androidx.compose.animation.core.tween(180, delayMillis = 60)) + androidx.compose.animation.expandVertically(),
                exit = androidx.compose.animation.fadeOut(androidx.compose.animation.core.tween(120)) + androidx.compose.animation.shrinkVertically()) {
                Row(Modifier.fillMaxWidth().heightIn(min = 52.dp).padding(bottom = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                    PlusMenu(uploading, onAttach, extras)
                    ModeChip(mode, lockedRole, onMode, modes)
                    ModelChip(modelLabel, models, modelId, defaultLabel, onModel, Modifier.weight(1f))
                    val pulse by animateFloatAsState(if (listening) 1f + level * 0.25f else 1f, label = "micPulse")
                    IconButton(onClick = { tick(false); onMic() }, modifier = Modifier.scale(pulse)) {
                        Icon(if (listening) T.PlayerStop else T.Microphone, contentDescription = if (listening) "Stop dictation" else "Speak a message",
                            tint = if (listening) t.danger else t.fg, modifier = Modifier.size(22.dp))
                    }
                    if (busy && value.isBlank()) RoundAction(T.PlayerStop, "Stop the reply") { tick(true); onStop() }
                    else RoundAction(com.namma.agent.ui.components.EmberIcons.ArrowUp, "Send", enabled = value.isNotBlank()) { tick(true); onSend() }
                }
            }
        }
    }
}

/** The ink-on-paper round button (send / talk / stop). */
@Composable
private fun RoundAction(icon: ImageVector, label: String, enabled: Boolean = true, pulse: Float = 0f, onClick: () -> Unit) {
    val t = NammaTheme.tokens
    val source = remember { androidx.compose.foundation.interaction.MutableInteractionSource() }
    val bg by androidx.compose.animation.animateColorAsState(if (enabled) t.fg else t.fg.copy(alpha = 0.22f), label = "sendBg")
    Box(
        Modifier.padding(start = 2.dp, end = 4.dp).size(42.dp).scale(1f + pulse * 0.2f)
            .pressScale(source, 0.88f)
            .clip(CircleShape).background(bg)
            .clickable(source, indication = androidx.compose.material3.ripple(color = t.bg), enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, Modifier.size(20.dp), tint = t.bg) }
}

/** "+" : attach, and (at home) the chat's own actions. */
@Composable
private fun PlusMenu(uploading: Boolean, onAttach: () -> Unit, extras: List<MenuAction>) {
    val t = NammaTheme.tokens
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton(onClick = { if (extras.isEmpty()) onAttach() else open = true }, enabled = !uploading) {
            if (uploading) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
            else Icon(T.Plus, contentDescription = if (extras.isEmpty()) "Attach a file or photo" else "Attach, workspace and chat options", tint = t.fg, modifier = Modifier.size(24.dp))
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }, shape = RoundedCornerShape(20.dp), containerColor = t.surfaceRaised,
            properties = androidx.compose.ui.window.PopupProperties(focusable = false)) {
            DropdownMenuItem(text = { Text("Attach a file or photo") }, leadingIcon = { Icon(T.Paperclip, null) }, onClick = { open = false; onAttach() })
            extras.forEach { a -> DropdownMenuItem(text = { Text(a.label) }, leadingIcon = { Icon(a.icon, null) }, onClick = { open = false; a.run() }) }
        }
    }
}

@Composable
private fun SquareButton(icon: ImageVector, label: String, bg: Color, fg: Color, onClick: () -> Unit, enabled: Boolean = true) {
    Surface(onClick = onClick, enabled = enabled, shape = RoundedCornerShape(10.dp), color = bg, contentColor = fg,
        modifier = Modifier.size(44.dp).alpha(if (enabled) 1f else 0.35f)) {
        Box(contentAlignment = Alignment.Center) { Icon(icon, contentDescription = label, modifier = Modifier.size(19.dp)) }
    }
}

/** The role's emblem on a small accent-wash tile (RoleTile in Composer.jsx). */
@Composable
fun EmblemTile(role: String, size: androidx.compose.ui.unit.Dp = 24.dp) {
    val t = NammaTheme.tokens
    Box(Modifier.size(size).clip(RoundedCornerShape(6.dp)).background(t.accentWash), contentAlignment = Alignment.Center) {
        Icon(Emblems.of(role), null, Modifier.size(size * 0.72f), tint = t.accent)
    }
}

// ── setup mode's secure key field (SetupUI.jsx SecretCard) ──────────────────

/** What tapping Resume on a stopped sub-agent sends (RunsPanel.jsx resumeRun). */
internal fun resumePrompt(r: com.namma.agent.data.SubRun): String =
    "Resume the sub-agent “${r.name.ifBlank { r.goal }}” where it stopped (delegate_task with resume=\"${r.id}\")."

/** The `setup-switch` card's fields, or null when the card is broken. */
internal fun setupSwitchSpec(source: String): Pair<String, String>? = runCatching {
    val o = JsonCodec.parseToJsonElement(source).obj()
    val text = o.s("text")
    if (text.isBlank()) null else o.s("service").ifBlank { "this" } to text
}.getOrNull()

/** Phase 15.1: "set up X" asked in Agent mode → one tap switches to Setup mode and resends it. */
@Composable
private fun SetupSwitchCard(source: String, onSwitch: (String) -> Unit) {
    val t = NammaTheme.tokens
    val spec = remember(source) { setupSwitchSpec(source) } ?: return
    var done by rememberSaveable(source) { mutableStateOf(false) }
    Surface(shape = RoundedCornerShape(16.dp), color = t.surfaceRaised, border = BorderStroke(1.dp, t.border), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("SETUP MODE", style = MaterialTheme.typography.labelSmall, color = t.accent, fontWeight = FontWeight.SemiBold)
            Text(spec.first, style = MaterialTheme.typography.titleSmall)
            Text("Setup mode shows what's connected, has the setup tools and secure key fields, so a key never goes through the chat.",
                style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
            Button(onClick = { done = true; onSwitch(spec.second) }, enabled = !done) {
                Text(if (done) "Switched to Setup mode" else "Switch to Setup mode")
            }
        }
    }
}

@Composable
private fun SecretCard(source: String, onSaved: (String) -> Unit) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val spec = remember(source) { runCatching { JsonCodec.parseToJsonElement(source).obj() }.getOrNull() }
    val keyName = spec?.s("name").orEmpty()
    var value by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var saved by remember { mutableStateOf(spec?.b("set") == true) }
    var err by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val ctx = LocalContext.current
    LaunchedEffect(keyName) {
        if (keyName.isNotBlank()) runCatching { app.link.value?.api?.get("/api/env_status?keys=$keyName") }.getOrNull()
            ?.let { saved = it.o("env_set").b(keyName) }
    }
    if (spec == null || keyName.isBlank()) { Text("(a secure field couldn't be shown)", color = t.fgSubtle); return }
    fun save() {
        if (busy || value.isBlank()) return
        busy = true; err = ""
        scope.launch {
            try {
                val r = app.link.value?.api?.post("/api/setup/secret", jsonOf("name" to keyName, "value" to value.trim()))
                if (r?.b("ok") == true) { value = ""; saved = true; onSaved(keyName) } else err = r?.s("error")?.ifBlank { null } ?: "Couldn't save — try again."
            } catch (e: Exception) { err = e.message ?: "Couldn't save." } finally { busy = false }
        }
    }
    Surface(shape = RoundedCornerShape(20.dp), color = t.surfaceRaised, border = BorderStroke(1.dp, if (saved) t.success.copy(alpha = 0.45f) else t.border),
        modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(32.dp).clip(CircleShape).background(t.accentWash), contentAlignment = Alignment.Center) {
                    Icon(T.ShieldCheck, null, Modifier.size(18.dp), tint = t.accent)
                }
                Spacer(Modifier.width(10.dp))
                Column(Modifier.weight(1f)) {
                    Text(spec.s("label").ifBlank { keyName }, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(keyName, style = MaterialTheme.typography.labelSmall.copy(fontFamily = FontFamily.Monospace), color = t.fgSubtle)
                }
            }
            if (spec.s("why").isNotBlank()) Text(spec.s("why"), style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
            com.namma.agent.ui.components.SecureField(value, { value = it; err = "" }, label = "Secret value", saved = saved,
                error = err.ifBlank { null }, enabled = !busy, onDone = { save() },
                supporting = "Goes straight to the encrypted vault — never into the chat, the model or a log.")
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                DeskButton(if (busy) "Saving…" else if (saved) "Replace" else "Save securely", icon = T.Lock, enabled = !busy && value.isNotBlank(),
                    modifier = Modifier.weight(1f)) { save() }
                if (spec.s("url").isNotBlank()) DeskButton("Get one", ghost = true, icon = T.ExternalLink) {
                    runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, android.net.Uri.parse(spec.s("url")))) }
                }
            }
        }
    }
}

@Composable
private fun PasswordDialog(prompt: String, onSubmit: (String?) -> Unit) {
    var value by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = { onSubmit(null) },
        icon = { Icon(T.Lock, null) },
        title = { Text("Password needed") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(prompt.ifBlank { "A command needs your sudo password." }, style = MaterialTheme.typography.bodyMedium)
                com.namma.agent.ui.components.SecureField(value, { value = it }, label = "Password", allowPeek = true,
                    supporting = "Sent once to your agent, never stored.", onDone = { if (value.isNotEmpty()) onSubmit(value) })
            }
        },
        confirmButton = { TextButton(onClick = { onSubmit(value) }, enabled = value.isNotEmpty()) { Text("Send") } },
        dismissButton = { TextButton(onClick = { onSubmit(null) }) { Text("Cancel") } },
    )
}

@Suppress("unused")
private val keepRole = Role.Button

private val CONFIDENCE = mapOf("low" to "guessing", "medium" to "fairly sure", "high" to "certain")

/** "[answer q=ID] {json}" → (answer text, confidence label), like Message.jsx parseAnswer. */
internal fun parseAnswer(body: String): Pair<String, String> {
    val o = runCatching { kotlinx.serialization.json.Json.parseToJsonElement(body) as? kotlinx.serialization.json.JsonObject }.getOrNull()
        ?: return body.trim() to ""
    fun letter(e: kotlinx.serialization.json.JsonElement): String {
        val p = e as? kotlinx.serialization.json.JsonPrimitive ?: return e.toString()
        val n = if (p.isString) null else p.content.toIntOrNull()
        return if (n != null && n in 0..25) ('A' + n).toString() else p.content
    }
    val r = o["response"]
    val text = when (r) {
        null -> ""
        is kotlinx.serialization.json.JsonArray -> r.joinToString(", ") { letter(it) }
        else -> letter(r)
    }
    val conf = (o["confidence"] as? kotlinx.serialization.json.JsonPrimitive)?.content.orEmpty()
    return text to (CONFIDENCE[conf] ?: conf)
}
