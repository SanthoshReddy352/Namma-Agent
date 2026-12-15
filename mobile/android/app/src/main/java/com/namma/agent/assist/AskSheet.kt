package com.namma.agent.assist

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.namma.agent.ui.chat.SpeechInput
import com.namma.agent.ui.components.Markdown
import com.namma.agent.ui.components.Medallion
import com.namma.agent.ui.components.T
import com.namma.agent.ui.theme.NammaTheme

/** What the sheet needs from its host (the assistant session or QuickAskActivity). */
class AskSheetModel(
    val name: String,
    val state: AskState,
    val online: Boolean,
    val onDevice: Boolean,
    val screen: ScreenAccess,
    val screenApp: String?,
    val canOpenInApp: Boolean,
    val initialText: String = "",
    val attachment: String? = null,
    /** Start the mic as the sheet opens (Settings → Assistant); typing stops it. */
    val listenOnOpen: Boolean = false,
    /** Lift the sheet above the keyboard itself. False when the window is panned for it already (the assistant window). */
    val liftForKeyboard: Boolean = true,
)

/**
 * The half-sheet: a question box with the mic, "Use screen" when the assist gesture
 * brought the screen, a few suggestions, and the answer in place. "Open in app"
 * continues the chat in the full app. A tap on the dimmed area closes it.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun AskSheet(
    model: AskSheetModel,
    speech: SpeechInput?,
    onAsk: (question: String, useScreen: Boolean) -> Unit,
    onOpenInApp: (sessionId: String) -> Unit,
    onStop: () -> Unit,
    onNew: () -> Unit,
    onDismiss: () -> Unit,
) {
    val t = NammaTheme.tokens
    var text by remember { mutableStateOf(model.initialText) }
    var useScreen by remember { mutableStateOf(false) }
    val focus = remember { FocusRequester() }
    val st = model.state
    fun submit(q: String, screen: Boolean) {
        if ((q.isBlank() && model.attachment == null) || st.busy) return
        onAsk(q, screen)
        text = ""
        useScreen = false
    }

    // Opening by voice: listen straight away, keyboard down. Without the mic (no
    // permission, no recogniser) the text box takes focus as before.
    val recogniser = speech != null && speech.available
    val micAllowed = speech?.hasPermission() == true
    val micBlocked = model.listenOnOpen && recogniser && !micAllowed && model.attachment == null && model.initialText.isBlank()
    LaunchedEffect(Unit) {
        if (listensOnOpen(model.listenOnOpen, recogniser, micAllowed, model.initialText, model.attachment))
            speech!!.start { said, final -> text = said; if (final) submit(said, useScreen) }
        else runCatching { focus.requestFocus() }
    }

    Box(Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.32f))
        .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null, onClick = onDismiss)
        .semantics { contentDescription = "Close" }) {
        Surface(
            Modifier.align(Alignment.BottomCenter).fillMaxWidth().then(if (model.liftForKeyboard) Modifier.imePadding() else Modifier)
                .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) {},
            shape = RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp),
            color = t.surface, border = BorderStroke(1.dp, t.border), shadowElevation = 12.dp,
        ) {
            Column(Modifier.navigationBarsPadding().padding(horizontal = 18.dp, vertical = 14.dp)) {
                Box(Modifier.align(Alignment.CenterHorizontally).size(width = 36.dp, height = 4.dp)
                    .background(t.border, RoundedCornerShape(2.dp)))
                Spacer(Modifier.size(10.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Medallion(28.dp, glow = false)
                    Spacer(Modifier.width(10.dp))
                    Column(Modifier.weight(1f)) {
                        Text(model.name, style = MaterialTheme.typography.titleMedium)
                        Text(when {
                            !model.online -> "Reconnecting to your agent…"
                            model.onDevice -> "On this phone"
                            else -> "Your agent"
                        }, style = MaterialTheme.typography.labelSmall, color = t.fgSubtle)
                    }
                }
                if (st.status != AskState.Status.Idle) {
                    // weight(fill = false): the answer takes only the height left once the composer
                    // and buttons are measured. Without it, a long answer above the keyboard squeezed
                    // the text box to a sliver and a typed follow-up couldn't be seen (owner's Redmi).
                    Column(Modifier.weight(1f, fill = false).fillMaxWidth().heightIn(max = 340.dp).verticalScroll(rememberScrollState()).padding(top = 12.dp)
                        .semantics { liveRegion = LiveRegionMode.Polite }) {
                        if (st.busy && st.text.isEmpty()) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                                Spacer(Modifier.width(8.dp))
                                Text(st.tool?.let { "Using $it…" } ?: "Thinking…", color = t.fgMuted, style = MaterialTheme.typography.bodyMedium)
                            }
                        }
                        if (st.text.isNotEmpty()) Markdown(st.text)
                        if (st.approval) Text("This needs your approval. Open it in the app to answer.",
                            color = MaterialTheme.colorScheme.tertiary, style = MaterialTheme.typography.bodyMedium)
                        st.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium) }
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
                        if (st.busy) TextButton(onClick = onStop) { Text("Stop") }
                        else TextButton(onClick = { onNew() }) { Text("New question") }
                        if (model.canOpenInApp && st.sessionId != null) {
                            TextButton(onClick = { onOpenInApp(st.sessionId) }) { Text("Open in app") }
                        }
                    }
                }
                if (st.status == AskState.Status.Idle && text.isBlank()) {
                    FlowRow(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        suggestions(model.screen).forEach { (s, needsScreen) ->
                            Surface(onClick = { submit(s, needsScreen) }, shape = RoundedCornerShape(16.dp),
                                color = t.surface, border = BorderStroke(1.dp, t.border)) {
                                Text(s, style = MaterialTheme.typography.labelLarge, modifier = Modifier.padding(horizontal = 12.dp, vertical = 7.dp))
                            }
                        }
                    }
                }
                when (model.screen) {
                    ScreenAccess.Available -> FilterChip(selected = useScreen, onClick = { useScreen = !useScreen },
                        label = { Text(if (model.screenApp.isNullOrBlank()) "Use screen" else "Use screen · ${model.screenApp}",
                            maxLines = 1, overflow = TextOverflow.Ellipsis) },
                        leadingIcon = { Icon(T.Photo, null, Modifier.size(16.dp)) }, modifier = Modifier.padding(top = 8.dp))
                    ScreenAccess.Protected -> Text("This app protects its screen, so it can't be shared.",
                        style = MaterialTheme.typography.labelSmall, color = t.fgSubtle, modifier = Modifier.padding(top = 8.dp))
                    ScreenAccess.None -> Unit
                }
                model.attachment?.let {
                    Text("Shared: $it", style = MaterialTheme.typography.labelMedium, color = t.fgMuted,
                        maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 8.dp))
                }
                Row(Modifier.padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(text, { text = it }, Modifier.weight(1f).focusRequester(focus)
                            .onFocusChanged { if (it.isFocused && speech?.listening == true) speech.cancel() },
                        placeholder = { Text(if (speech?.listening == true) "Listening…" else "Ask ${model.name}…") },
                        maxLines = 4, shape = RoundedCornerShape(20.dp))
                    if (speech != null && speech.available) {
                        IconButton(onClick = {
                            if (speech.listening) speech.stop()
                            else speech.start { said, final -> text = said; if (final) submit(said, useScreen) }
                        }) { Icon(T.Microphone, if (speech.listening) "Stop listening" else "Speak",
                            tint = if (speech.listening) MaterialTheme.colorScheme.primary else t.fgMuted) }
                    }
                    IconButton(onClick = { submit(text, useScreen) }, enabled = (text.isNotBlank() || model.attachment != null) && !st.busy && model.online) {
                        Icon(T.Send, "Ask")
                    }
                }
                if (micBlocked) Text("To start by voice, allow the microphone in Settings → Assistant.",
                    style = MaterialTheme.typography.labelSmall, color = t.fgSubtle)
                speech?.error?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.error) }
            }
        }
    }
}
