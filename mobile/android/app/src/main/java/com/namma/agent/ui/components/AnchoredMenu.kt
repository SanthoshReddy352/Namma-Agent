package com.namma.agent.ui.components

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntRect
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Popup
import androidx.compose.ui.window.PopupPositionProvider
import androidx.compose.ui.window.PopupProperties
import com.namma.agent.ui.theme.NammaTheme

/**
 * A menu that opens directly above its anchor — the desktop composer's pickers.
 *
 * Material's DropdownMenu keeps a 48dp margin from the window edge, so near the
 * bottom of the screen it floats above the whole composer instead of sitting on
 * the chip that opened it. Put this inside the same Box as the chip.
 */
@Composable
fun AnchoredMenu(expanded: Boolean, onDismiss: () -> Unit, focusable: Boolean = true, content: @Composable ColumnScope.() -> Unit) {
    if (!expanded) return
    val t = NammaTheme.tokens
    val gap = with(LocalDensity.current) { 6.dp.roundToPx() }
    val edge = with(LocalDensity.current) { 8.dp.roundToPx() }
    val position = remember(gap, edge) { AboveAnchor(gap, edge) }
    // focusable = false: the menu leaves focus (and the keyboard) where it was —
    // a composer's message field stays focused, so nothing collapses or jumps.
    if (!focusable) androidx.activity.compose.BackHandler { onDismiss() }
    Popup(popupPositionProvider = position, onDismissRequest = onDismiss, properties = PopupProperties(focusable = focusable)) {
        Surface(
            shape = RoundedCornerShape(12.dp), color = t.surfaceRaised, contentColor = t.fg,
            border = BorderStroke(1.dp, t.border), shadowElevation = 10.dp,
            modifier = Modifier.width(IntrinsicSize.Max).widthIn(min = 180.dp, max = 320.dp),
        ) {
            Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState()).padding(vertical = 6.dp), content = content)
        }
    }
}

/** Bottom edge on the anchor's top edge, left edges aligned, kept inside the window. */
private class AboveAnchor(private val gap: Int, private val edge: Int) : PopupPositionProvider {
    override fun calculatePosition(anchorBounds: IntRect, windowSize: IntSize, layoutDirection: LayoutDirection, popupContentSize: IntSize): IntOffset {
        val maxX = (windowSize.width - popupContentSize.width - edge).coerceAtLeast(edge)
        val x = (if (layoutDirection == LayoutDirection.Ltr) anchorBounds.left else anchorBounds.right - popupContentSize.width).coerceIn(edge, maxX)
        val above = anchorBounds.top - popupContentSize.height - gap
        val y = if (above >= edge) above else (anchorBounds.bottom + gap).coerceAtMost((windowSize.height - popupContentSize.height - edge).coerceAtLeast(0))
        return IntOffset(x, y)
    }
}
