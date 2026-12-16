package com.namma.agent.ui.components

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.password
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.namma.agent.ui.theme.NammaTheme

/**
 * A short numeric code typed into boxes (a card's security code, a bank's one-time
 * code): one big box per digit, the number pad opens by itself, and a secret code
 * shows dots. Screenshots are blocked while it's on screen when [secret] is set.
 */
@Composable
fun CodeBoxes(
    value: String,
    onValueChange: (String) -> Unit,
    length: Int,
    label: String,
    modifier: Modifier = Modifier,
    secret: Boolean = false,
    autoFocus: Boolean = true,
    onDone: (() -> Unit)? = null,
) {
    val t = NammaTheme.tokens
    val focus = remember { FocusRequester() }
    val source = remember { MutableInteractionSource() }
    val focused by source.collectIsFocusedAsState()
    if (secret) SecureWindow()
    LaunchedEffect(Unit) { if (autoFocus) runCatching { focus.requestFocus() } }
    BasicTextField(
        value = value,
        onValueChange = { v -> onValueChange(v.filter { it.isDigit() }.take(length)) },
        singleLine = true,
        interactionSource = source,
        keyboardOptions = KeyboardOptions(keyboardType = if (secret) KeyboardType.NumberPassword else KeyboardType.Number,
            autoCorrectEnabled = false, imeAction = ImeAction.Done),
        keyboardActions = KeyboardActions(onDone = { onDone?.invoke() }),
        modifier = modifier.fillMaxWidth().focusRequester(focus).semantics { contentDescription = label; if (secret) password() },
        decorationBox = { _ ->
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp, Alignment.CenterHorizontally)) {
                for (i in 0 until length) {
                    val ch = value.getOrNull(i)
                    val current = focused && (i == value.length || (i == length - 1 && value.length == length))
                    Box(
                        Modifier.width(if (length <= 4) 58.dp else 46.dp).height(60.dp).clip(RoundedCornerShape(14.dp))
                            .background(t.surfaceSunken)
                            .border(BorderStroke(if (current) 2.dp else 1.dp, if (current) t.accent else t.border), RoundedCornerShape(14.dp)),
                        contentAlignment = Alignment.Center,
                    ) {
                        when {
                            ch == null -> Unit
                            secret -> Box(Modifier.size(12.dp).clip(CircleShape).background(t.fg))
                            else -> Text(ch.toString(), fontSize = 26.sp, fontWeight = FontWeight.SemiBold, color = t.fg)
                        }
                    }
                }
            }
        },
    )
}
