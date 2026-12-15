package com.namma.agent.ui.components

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.spring
import androidx.compose.animation.expandHorizontally
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkHorizontally
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.sizeIn
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.TopAppBarScrollBehavior
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import kotlin.math.roundToInt
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.res.vectorResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.statusBarsPadding

/** "Online / healthy" — a fixed green that reads in light and dark themes. */
val OnlineGreen = Color(0xFF1E9E5A)

/** Minimum touch target everywhere (Material / WCAG: 48dp). */
val TouchTarget = 48.dp

// ── Floating capsule navigation ─────────────────────────────────────────────

data class NavItem(val route: String, val label: String, val icon: Int)

/**
 * The floating capsule bottom bar. Each item is a full 48dp+ tap target with a
 * TalkBack "Tab, selected" role; the active item expands to show its label.
 */
@Composable
fun CapsuleNavBar(items: List<NavItem>, selectedRoute: String, onSelect: (NavItem) -> Unit, modifier: Modifier = Modifier) {
    if (com.namma.agent.ui.theme.NammaTheme.tokens.ember) { EmberNavBar(items, selectedRoute, onSelect, modifier); return }
    val haptics = LocalHapticFeedback.current
    Surface(
        modifier = modifier
            .shadow(14.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.25f), spotColor = Color.Black.copy(alpha = 0.25f))
            .border(1.dp, com.namma.agent.ui.theme.NammaTheme.tokens.border, CircleShape),
        shape = CircleShape,
        color = com.namma.agent.ui.theme.NammaTheme.tokens.surfaceRaised.copy(alpha = 0.96f),
        tonalElevation = 0.dp,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 6.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(2.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            items.forEach { item ->
                val isSel = item.route == selectedRoute
                val bg by animateColorAsState(
                    if (isSel) MaterialTheme.colorScheme.primary else Color.Transparent,
                    spring(stiffness = Spring.StiffnessMediumLow), label = "capsuleBg",
                )
                val fg by animateColorAsState(
                    if (isSel) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurfaceVariant,
                    label = "capsuleFg",
                )
                Row(
                    modifier = Modifier
                        .sizeIn(minWidth = 52.dp, minHeight = 52.dp)
                        .clip(CircleShape)
                        .background(bg)
                        .semantics { selected = isSel }
                        .clickable(role = Role.Tab, onClickLabel = item.label) {
                            if (!isSel) haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                            onSelect(item)
                        }
                        .padding(horizontal = 14.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.Center,
                ) {
                    Icon(androidx.compose.ui.graphics.vector.ImageVector.vectorResource(item.icon), contentDescription = item.label, tint = fg, modifier = Modifier.size(22.dp))
                    AnimatedVisibility(
                        visible = isSel,
                        enter = expandHorizontally(spring(stiffness = Spring.StiffnessMediumLow)) + fadeIn(),
                        exit = shrinkHorizontally(spring(stiffness = Spring.StiffnessMediumLow)) + fadeOut(),
                    ) {
                        Text(
                            item.label, color = fg, style = MaterialTheme.typography.labelLarge, maxLines = 1,
                            modifier = Modifier.padding(start = 8.dp),
                        )
                    }
                }
            }
        }
    }
}

/**
 * Ember's capsule: icons only, and the selected pill slides between them on a
 * spring (it overshoots a hair, then settles), with a tick under your thumb.
 */
@Composable
private fun EmberNavBar(items: List<NavItem>, selectedRoute: String, onSelect: (NavItem) -> Unit, modifier: Modifier = Modifier) {
    val t = com.namma.agent.ui.theme.NammaTheme.tokens
    val tick = rememberTick()
    val itemW = if (items.size >= 5) 62.dp else if (items.size == 4) 74.dp else 92.dp
    val sel = items.indexOfFirst { it.route == selectedRoute }.coerceAtLeast(0)
    val x by androidx.compose.animation.core.animateDpAsState(itemW * sel, spring(dampingRatio = 0.72f, stiffness = 520f), label = "navPill")
    Box(
        modifier
            .shadow(if (t.dark) 18.dp else 12.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.3f), spotColor = Color.Black.copy(alpha = 0.3f))
            .clip(CircleShape).background(t.navBar)
            .border(1.dp, if (t.dark) Color.White.copy(alpha = 0.06f) else Color.Black.copy(alpha = 0.07f), CircleShape)
            .padding(5.dp),
    ) {
        Box(Modifier.offset(x = x).size(itemW, 50.dp).clip(CircleShape).background(t.navSelected)
            .then(if (t.dark) Modifier.border(1.dp, Color.White.copy(alpha = 0.07f), CircleShape) else Modifier))
        Row {
            items.forEachIndexed { i, item ->
                val isSel = i == sel
                val fg by animateColorAsState(if (isSel) t.navSelectedFg else t.fgMuted, label = "navFg")
                val source = remember { androidx.compose.foundation.interaction.MutableInteractionSource() }
                Box(
                    Modifier.size(itemW, 50.dp).pressScale(source, 0.88f).clip(CircleShape)
                        .semantics { selected = isSel }
                        .clickable(source, indication = null, role = Role.Tab, onClickLabel = item.label) {
                            if (!isSel) tick(false)
                            onSelect(item)
                        },
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(androidx.compose.ui.graphics.vector.ImageVector.vectorResource(item.icon), contentDescription = item.label, tint = fg, modifier = Modifier.size(23.dp))
                }
            }
        }
    }
}

/**
 * Ember's tab bar, driven by the tab pager: the pill sits wherever the pages
 * are (so it glides with them), stretching a little mid-way like a drop of
 * ink. Tap a tab to glide there, or hold the bar and slide: the pages follow
 * your finger and settle on the nearest tab (or the next one, if you flick).
 */
@Composable
fun PagerNavBar(
    items: List<NavItem>,
    position: () -> Float,
    onSelect: (NavItem) -> Unit,
    onScrubStart: () -> Unit,
    onScrub: (deltaItems: Float) -> Unit,
    onScrubEnd: (velocityItems: Float) -> Unit,
    modifier: Modifier = Modifier,
) {
    val t = com.namma.agent.ui.theme.NammaTheme.tokens
    val tick = rememberTick()
    val itemW = if (items.size >= 5) 62.dp else if (items.size == 4) 74.dp else 92.dp
    val sel by androidx.compose.runtime.remember(items.size) {
        androidx.compose.runtime.derivedStateOf { kotlin.math.round(position()).toInt().coerceIn(0, items.lastIndex) }
    }
    Box(
        modifier
            .shadow(if (t.dark) 18.dp else 12.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.3f), spotColor = Color.Black.copy(alpha = 0.3f))
            .clip(CircleShape).background(t.navBar)
            .border(1.dp, if (t.dark) Color.White.copy(alpha = 0.06f) else Color.Black.copy(alpha = 0.07f), CircleShape)
            .padding(5.dp)
            .pointerInput(items.size) {
                val w = itemW.toPx()
                val vt = androidx.compose.ui.input.pointer.util.VelocityTracker()
                var last = -1
                detectHorizontalDragGestures(
                    onDragStart = { vt.resetTracking(); last = sel; onScrubStart() },
                    onDragEnd = { onScrubEnd(vt.calculateVelocity().x / w) },
                    onDragCancel = { onScrubEnd(0f) },
                ) { change, dx ->
                    vt.addPosition(change.uptimeMillis, change.position)
                    change.consume()
                    onScrub(dx / w)
                    // A light tick as the pill crosses into each tab.
                    val now = kotlin.math.round(position()).toInt()
                    if (now != last) { last = now; tick(false) }
                }
            },
    ) {
        Box(Modifier
            .offset { androidx.compose.ui.unit.IntOffset((itemW.toPx() * position().coerceIn(0f, items.lastIndex.toFloat())).roundToInt(), 0) }
            .graphicsLayer {
                val f = position() - kotlin.math.floor(position())
                scaleX = 1f + 0.16f * kotlin.math.sin(Math.PI.toFloat() * f)
                scaleY = 1f - 0.05f * kotlin.math.sin(Math.PI.toFloat() * f)
            }
            .size(itemW, 50.dp).clip(CircleShape).background(t.navSelected)
            .then(if (t.dark) Modifier.border(1.dp, Color.White.copy(alpha = 0.07f), CircleShape) else Modifier))
        Row {
            items.forEachIndexed { i, item ->
                val isSel = i == sel
                val fg by animateColorAsState(if (isSel) t.navSelectedFg else t.fgMuted, label = "navFg")
                val source = remember { androidx.compose.foundation.interaction.MutableInteractionSource() }
                Box(
                    Modifier.size(itemW, 50.dp).pressScale(source, 0.88f).clip(CircleShape)
                        .semantics { selected = isSel }
                        .clickable(source, indication = null, role = Role.Tab, onClickLabel = item.label) {
                            if (!isSel) tick(false)
                            onSelect(item)
                        },
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(androidx.compose.ui.graphics.vector.ImageVector.vectorResource(item.icon), contentDescription = item.label, tint = fg, modifier = Modifier.size(23.dp))
                }
            }
        }
    }
}

/**
 * Whether the keyboard is up, judged by its real height. (Compose's
 * `isImeVisible` reads true until the window's first insets arrive, which hid
 * the tab bar for the first frames after launch and then slid it in.) Changes
 * only when the answer flips, not every frame of the keyboard's slide.
 */
@Composable
fun rememberImeOpen(): Boolean {
    val ime = androidx.compose.foundation.layout.WindowInsets.ime
    val density = androidx.compose.ui.platform.LocalDensity.current
    val open = remember(ime, density) { androidx.compose.runtime.derivedStateOf { ime.getBottom(density) > 0 } }
    return open.value
}

/** Inside the home shell, tab pages leave the top bar to the shell. */
val LocalShellTab = androidx.compose.runtime.staticCompositionLocalOf { false }

/** The height the shell's floating top bar takes below the status bar. */
val ShellBarHeight = 76.dp

// ── Scaffolding pieces ──────────────────────────────────────────────────────

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AppTopBar(
    title: String,
    subtitle: String? = null,
    onBack: (() -> Unit)? = null,
    scroll: TopAppBarScrollBehavior? = null,
    actions: @Composable () -> Unit = {},
) {
    val t = com.namma.agent.ui.theme.NammaTheme.tokens
    if (LocalShellTab.current) {
        // The shell draws the title in its bar; keep the room and the subtitle.
        Column(Modifier.fillMaxWidth().statusBarsPadding()) {
            Spacer(Modifier.height(ShellBarHeight))
            Row(Modifier.fillMaxWidth().padding(start = 22.dp, end = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(subtitle ?: "", style = MaterialTheme.typography.bodyMedium, color = t.fgMuted, modifier = Modifier.weight(1f))
                actions()
            }
        }
        return
    }
    if (t.ember) {
        Box(Modifier.fillMaxWidth().statusBarsPadding().height(68.dp).padding(horizontal = 14.dp)) {
            if (onBack != null) ChromeCircle(T.ArrowLeft, "Back", Modifier.align(Alignment.CenterStart), onClick = onBack)
            Column(Modifier.align(Alignment.Center).padding(horizontal = 64.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                Text(title, style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold, fontSize = 18.sp),
                    maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.semantics { heading() })
                if (!subtitle.isNullOrBlank()) Text(subtitle, style = MaterialTheme.typography.labelMedium, color = t.fgMuted,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            Row(Modifier.align(Alignment.CenterEnd), verticalAlignment = Alignment.CenterVertically) { actions() }
        }
        return
    }
    TopAppBar(
        title = {
            Column {
                Text(title, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.semantics { heading() })
                if (!subtitle.isNullOrBlank()) {
                    Text(subtitle, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        },
        navigationIcon = {
            if (onBack != null) {
                IconButton(onClick = onBack) { Icon(T.ArrowLeft, contentDescription = "Back") }
            }
        },
        actions = { actions() },
        scrollBehavior = scroll,
        colors = TopAppBarDefaults.topAppBarColors(
            containerColor = Color.Transparent,
            scrolledContainerColor = com.namma.agent.ui.theme.NammaTheme.tokens.bg.copy(alpha = 0.92f),
        ),
    )
}

@Composable
fun ScreenTitle(title: String, subtitle: String? = null, modifier: Modifier = Modifier, trailing: @Composable () -> Unit = {}) {
    if (LocalShellTab.current) {
        Column(modifier.fillMaxWidth()) {
            Spacer(Modifier.height(ShellBarHeight))
            Row(Modifier.fillMaxWidth().padding(start = 22.dp, end = 12.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(subtitle ?: "", style = MaterialTheme.typography.bodyMedium, color = com.namma.agent.ui.theme.NammaTheme.tokens.fgMuted, modifier = Modifier.weight(1f))
                trailing()
            }
        }
        return
    }
    Row(modifier.fillMaxWidth().padding(start = 20.dp, end = 12.dp, top = 12.dp, bottom = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.headlineMedium, modifier = Modifier.semantics { heading() })
            if (!subtitle.isNullOrBlank()) {
                Text(subtitle, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        trailing()
    }
}

@Composable
fun SectionLabel(text: String, modifier: Modifier = Modifier) {
    val tk = com.namma.agent.ui.theme.NammaTheme.tokens
    if (tk.ember) {
        Text(text.lowercase().replaceFirstChar { it.uppercase() }, style = MaterialTheme.typography.bodyLarge.copy(fontSize = 15.sp),
            color = tk.fgMuted, modifier = modifier.padding(start = 22.dp, end = 22.dp, top = 24.dp, bottom = 10.dp).semantics { heading() })
        return
    }
    Text(
        text.uppercase(), style = MaterialTheme.typography.labelSmall.copy(letterSpacing = androidx.compose.ui.unit.TextUnit(1.2f, androidx.compose.ui.unit.TextUnitType.Sp)),
        color = com.namma.agent.ui.theme.NammaTheme.tokens.fgSubtle, fontWeight = FontWeight.SemiBold,
        modifier = modifier.padding(start = 20.dp, end = 20.dp, top = 20.dp, bottom = 6.dp).semantics { heading() },
    )
}

/** A rounded group of rows, like Android Settings. */
@Composable
fun RowGroup(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    val t = com.namma.agent.ui.theme.NammaTheme.tokens
    if (t.ember) {
        Surface(
            modifier = modifier.fillMaxWidth().padding(horizontal = 14.dp),
            shape = RoundedCornerShape(22.dp), color = t.surface,
            border = if (t.dark) null else androidx.compose.foundation.BorderStroke(1.dp, t.borderSoft),
        ) { Column { content() } }
        return
    }
    Surface(
        modifier = modifier.fillMaxWidth().padding(horizontal = 16.dp),
        shape = MaterialTheme.shapes.large,
        color = t.surface.copy(alpha = 0.92f),
        border = androidx.compose.foundation.BorderStroke(1.dp, t.border),
    ) { Column { content() } }
}

@Composable
fun ListRow(
    title: String,
    subtitle: String? = null,
    icon: ImageVector? = null,
    iconTint: Color = MaterialTheme.colorScheme.primary,
    leading: (@Composable () -> Unit)? = null,
    trailing: (@Composable () -> Unit)? = null,
    onClick: (() -> Unit)? = null,
    onClickLabel: String? = null,
    role: Role = Role.Button,
    maxSubtitleLines: Int = 2,
) {
    val m = Modifier
        .fillMaxWidth()
        .heightIn(min = if (com.namma.agent.ui.theme.NammaTheme.tokens.ember) 64.dp else 60.dp)
        .let { if (onClick != null) it.clickable(role = role, onClickLabel = onClickLabel, onClick = onClick) else it }
        .padding(horizontal = if (com.namma.agent.ui.theme.NammaTheme.tokens.ember) 20.dp else 16.dp, vertical = 10.dp)
    Row(m, verticalAlignment = Alignment.CenterVertically) {
        when {
            leading != null -> { leading(); Spacer(Modifier.width(14.dp)) }
            icon != null && com.namma.agent.ui.theme.NammaTheme.tokens.ember -> {
                Icon(icon, contentDescription = null, tint = com.namma.agent.ui.theme.NammaTheme.tokens.fg, modifier = Modifier.size(23.dp))
                Spacer(Modifier.width(16.dp))
            }
            icon != null -> {
                Box(
                    Modifier.size(36.dp).clip(RoundedCornerShape(10.dp)).background(iconTint.copy(alpha = 0.10f)),
                    contentAlignment = Alignment.Center,
                ) { Icon(icon, contentDescription = null, tint = iconTint, modifier = Modifier.size(19.dp)) }
                Spacer(Modifier.width(14.dp))
            }
        }
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (!subtitle.isNullOrBlank()) {
                Text(subtitle, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = maxSubtitleLines, overflow = TextOverflow.Ellipsis)
            }
        }
        if (trailing != null) { Spacer(Modifier.width(8.dp)); trailing() }
    }
}

@Composable
fun Avatar(text: String, size: Dp = 44.dp, color: Color = MaterialTheme.colorScheme.primary) {
    val initials = text.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }.take(2)
        .joinToString("") { it.first().uppercase() }.ifEmpty { "•" }
    Box(Modifier.size(size).clip(CircleShape).background(color.copy(alpha = 0.16f)), contentAlignment = Alignment.Center) {
        Text(initials, color = color, style = if (size > 50.dp) MaterialTheme.typography.titleLarge else MaterialTheme.typography.titleSmall)
    }
}

@Composable
fun Chip(text: String, color: Color = MaterialTheme.colorScheme.primary, modifier: Modifier = Modifier) {
    Text(
        text, style = MaterialTheme.typography.labelMedium, color = color, maxLines = 1,
        modifier = modifier.clip(CircleShape).background(color.copy(alpha = 0.12f)).padding(horizontal = 10.dp, vertical = 4.dp),
    )
}

@Composable
fun StatusDot(color: Color, modifier: Modifier = Modifier) {
    Box(modifier.size(10.dp).clip(CircleShape).background(color))
}

// ── States ──────────────────────────────────────────────────────────────────

@Composable
fun LoadingState(modifier: Modifier = Modifier, label: String = "Loading") {
    // Most loads finish in a blink: show nothing for the first moment, then
    // fade the spinner in — never a spinner that flashes for a frame or two.
    var show by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(false) }
    androidx.compose.runtime.LaunchedEffect(Unit) { kotlinx.coroutines.delay(280); show = true }
    Box(modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        androidx.compose.animation.AnimatedVisibility(show, enter = androidx.compose.animation.fadeIn(androidx.compose.animation.core.tween(200))) {
            CircularProgressIndicator(Modifier.semantics { contentDescription = label })
        }
    }
}

@Composable
fun EmptyState(icon: ImageVector, title: String, body: String, modifier: Modifier = Modifier, action: (@Composable () -> Unit)? = null) {
    Column(
        modifier.fillMaxWidth().padding(horizontal = 32.dp, vertical = 48.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Box(Modifier.size(72.dp).clip(CircleShape).background(MaterialTheme.colorScheme.primaryContainer), contentAlignment = Alignment.Center) {
            Icon(icon, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(34.dp))
        }
        Spacer(Modifier.padding(8.dp))
        Text(title, style = MaterialTheme.typography.titleLarge, textAlign = TextAlign.Center)
        Spacer(Modifier.padding(3.dp))
        Text(body, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center)
        if (action != null) { Spacer(Modifier.padding(10.dp)); action() }
    }
}

@Composable
fun ErrorState(message: String, onRetry: () -> Unit, modifier: Modifier = Modifier) {
    EmptyState(T.WifiOff, "Couldn't load this", message, modifier) {
        FilledTonalButton(onClick = onRetry, modifier = Modifier.heightIn(min = TouchTarget)) {
            Icon(T.Refresh, contentDescription = null); Spacer(Modifier.width(8.dp)); Text("Try again")
        }
    }
}

// ── Dialogs ─────────────────────────────────────────────────────────────────

@Composable
fun ConfirmDialog(
    title: String, body: String, confirm: String, destructive: Boolean = false,
    onConfirm: () -> Unit, onDismiss: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = { Text(body) },
        confirmButton = {
            TextButton(onClick = { onConfirm(); onDismiss() }, modifier = Modifier.heightIn(min = TouchTarget)) {
                Text(confirm, color = if (destructive) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary)
            }
        },
        // Cancel is the safe default and sits first in reading order.
        dismissButton = { TextButton(onClick = onDismiss, modifier = Modifier.heightIn(min = TouchTarget)) { Text("Cancel") } },
    )
}

@Composable
fun TextInputDialog(
    title: String, label: String, initial: String = "", confirm: String = "Save", multiline: Boolean = false,
    supporting: String? = null, onConfirm: (String) -> Unit, onDismiss: () -> Unit,
) {
    var text by remember { mutableStateOf(initial) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = {
            Column {
                if (supporting != null) {
                    Text(supporting, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Spacer(Modifier.padding(6.dp))
                }
                OutlinedTextField(
                    value = text, onValueChange = { text = it }, label = { Text(label) },
                    singleLine = !multiline, minLines = if (multiline) 3 else 1, modifier = Modifier.fillMaxWidth(),
                )
            }
        },
        confirmButton = {
            TextButton(onClick = { onConfirm(text.trim()); onDismiss() }, enabled = text.isNotBlank(),
                modifier = Modifier.heightIn(min = TouchTarget)) { Text(confirm) }
        },
        dismissButton = { TextButton(onClick = onDismiss, modifier = Modifier.heightIn(min = TouchTarget)) { Text("Cancel") } },
    )
}

/** Space under scrolling content so the floating capsule never covers the last row. */
val CapsuleClearance = PaddingValues(bottom = 112.dp)
