package com.namma.agent.ui.components

import android.app.Activity
import android.content.ClipboardManager
import android.content.Context
import android.content.ContextWrapper
import android.os.Build
import android.view.WindowManager
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.password
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import com.namma.agent.ui.theme.NammaTheme

private fun Context.activity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.activity()
    else -> null
}

/** How many secure fields are on screen; the window stays FLAG_SECURE while any is. */
private var secureHolders = 0

/**
 * Keeps screenshots, screen recording and the Recents thumbnail away from the screen
 * while a secret is being typed (FLAG_SECURE), and lets go when the field leaves.
 */
@Composable
fun SecureWindow() {
    val activity = LocalContext.current.activity() ?: return
    DisposableEffect(activity) {
        if (secureHolders++ == 0) activity.window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        onDispose { if (--secureHolders <= 0) { secureHolders = 0; activity.window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE) } }
    }
}

/**
 * The app's secure field (2026-12-15), built for a phone screen:
 * - a tall, thumb-sized field with a lock, the label above and help below;
 * - a password keyboard (no suggestions, no learning, no autocorrect) with Done;
 * - press and HOLD the eye to peek — it hides again the moment you let go;
 * - Paste reads the clipboard once and then clears it, so the key doesn't linger there;
 * - only the length is ever shown, never the value; no screenshots while it's open.
 */
@Composable
fun SecureField(
    value: String,
    onValueChange: (String) -> Unit,
    label: String,
    modifier: Modifier = Modifier,
    placeholder: String = "Paste or type it here",
    supporting: String? = null,
    error: String? = null,
    saved: Boolean = false,
    enabled: Boolean = true,
    allowPeek: Boolean = true,
    numeric: Boolean = false,
    onDone: (() -> Unit)? = null,
) {
    val t = NammaTheme.tokens
    val ctx = LocalContext.current
    var peek by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf("") }
    val source = remember { MutableInteractionSource() }
    val focused by source.collectIsFocusedAsState()
    SecureWindow()

    Column(modifier, verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(label, style = MaterialTheme.typography.labelLarge, color = t.fg)
            Spacer(Modifier.weight(1f))
            if (saved) Text("✓ Saved", style = MaterialTheme.typography.labelMedium, color = t.success)
        }
        val borderColor = when {
            error != null -> t.danger
            focused -> t.accent
            else -> t.border
        }
        Row(
            Modifier.fillMaxWidth().heightIn(min = 56.dp).clip(RoundedCornerShape(14.dp)).background(t.surfaceSunken)
                .border(BorderStroke(if (focused) 2.dp else 1.dp, borderColor), RoundedCornerShape(14.dp))
                .padding(start = 14.dp, end = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(T.Lock, null, Modifier.size(18.dp), tint = if (focused) t.accent else t.fgSubtle)
            Spacer(Modifier.width(10.dp))
            Box(Modifier.weight(1f).padding(vertical = 14.dp)) {
                if (value.isEmpty()) Text(if (saved) "Saved — type to replace" else placeholder, style = MaterialTheme.typography.bodyLarge, color = t.fgSubtle)
                BasicTextField(
                    value = value, onValueChange = { onValueChange(it.replace("\n", "")); note = "" }, enabled = enabled, singleLine = true,
                    interactionSource = source,
                    textStyle = MaterialTheme.typography.bodyLarge.copy(color = t.fg, fontFamily = FontFamily.Monospace),
                    cursorBrush = SolidColor(t.accent),
                    visualTransformation = if (peek) VisualTransformation.None else PasswordVisualTransformation('•'),
                    keyboardOptions = KeyboardOptions(
                        keyboardType = if (numeric) KeyboardType.NumberPassword else KeyboardType.Password,
                        autoCorrectEnabled = false, imeAction = ImeAction.Done,
                    ),
                    keyboardActions = KeyboardActions(onDone = { onDone?.invoke() }),
                    modifier = Modifier.fillMaxWidth().semantics { password(); contentDescription = label },
                )
            }
            if (value.isEmpty() && enabled) Surface(onClick = {
                val cm = ctx.getSystemService(ClipboardManager::class.java)
                val text = cm?.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(ctx)?.toString()?.trim().orEmpty()
                if (text.isBlank()) note = "The clipboard is empty."
                else {
                    onValueChange(text.replace("\n", ""))
                    // The key shouldn't sit in the clipboard for the next app to read.
                    runCatching { if (Build.VERSION.SDK_INT >= 28) cm?.clearPrimaryClip() }
                    note = "Pasted, and the clipboard was cleared."
                }
            }, shape = CircleShape, color = t.accentWash, contentColor = t.accent, modifier = Modifier.padding(end = 6.dp)) {
                Row(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(T.Clipboard, null, Modifier.size(16.dp)); Spacer(Modifier.width(6.dp))
                    Text("Paste", style = MaterialTheme.typography.labelLarge)
                }
            }
            if (value.isNotEmpty() && allowPeek) Box(
                Modifier.size(48.dp).pointerInput(Unit) {
                    detectTapGestures(onPress = { peek = true; tryAwaitRelease(); peek = false })
                }.semantics { contentDescription = "Hold to show" },
                contentAlignment = Alignment.Center,
            ) { Icon(if (peek) T.EyeOff else T.Eye, null, tint = t.fgMuted) }
        }
        val help = error ?: note.ifBlank { null } ?: when {
            value.isNotEmpty() -> "${value.length} characters" + if (allowPeek) " · hold the eye to check it" else ""
            else -> supporting
        }
        if (help != null) Text(help, style = MaterialTheme.typography.bodySmall, color = if (error != null) t.danger else t.fgMuted)
    }
}
