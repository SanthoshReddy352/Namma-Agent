package com.namma.agent.ui.components

import android.provider.Settings
import android.view.HapticFeedbackConstants
import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.systemGestureExclusion
import androidx.compose.ui.composed
import androidx.compose.ui.semantics.heading
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.GenericShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.layout
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathFillType
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.layout.onPlaced
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.AnimationVector1D
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.launch
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.roundToInt
import kotlin.math.sin

// ═════════════════════════════════════════════════════════════════════════════
// Ember (Phase 26): the phone's floating chrome. A living orb at the top centre,
// round glass buttons either side, an icon-only capsule at the bottom, a drawer
// that pushes the page aside, and pages that grow out of the orb.
// ═════════════════════════════════════════════════════════════════════════════

/** True when the person turned animations off (Developer options / Accessibility). */
@Composable
fun rememberReducedMotion(): Boolean {
    val ctx = LocalContext.current
    return remember {
        runCatching { Settings.Global.getFloat(ctx.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f }.getOrDefault(false)
    }
}

/** A light, crisp tick: the tactile "click" for taps on chrome. */
@Composable
fun rememberTick(): (strong: Boolean) -> Unit {
    val view = LocalView.current
    return remember(view) {
        { strong -> view.performHapticFeedback(if (strong) HapticFeedbackConstants.CONTEXT_CLICK else HapticFeedbackConstants.CLOCK_TICK) }
    }
}

/** Squash on press, spring back on release: every tappable bit of chrome feels physical. */
fun Modifier.pressScale(source: MutableInteractionSource, pressed: Float = 0.92f): Modifier = this.composed {
    val isPressed by source.collectIsPressedAsState()
    val s = animateFloatAsState(if (isPressed) pressed else 1f,
        spring(dampingRatio = if (isPressed) 0.9f else 0.42f, stiffness = if (isPressed) 1400f else 520f), label = "press")
    Modifier.graphicsLayer { scaleX = s.value; scaleY = s.value }
}

// ── Icons the Tabler set doesn't carry ──────────────────────────────────────

object EmberIcons {
    private fun icon(name: String, block: androidx.compose.ui.graphics.vector.PathBuilder.() -> Unit) =
        ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f).path(
            stroke = SolidColor(Color.Black), strokeLineWidth = 1.9f, strokeLineCap = StrokeCap.Round,
            strokeLineJoin = StrokeJoin.Round, fill = null, pathBuilder = block,
        ).build()

    /** Three lines, the last one shorter: the drawer. */
    val Menu: ImageVector by lazy { icon("menu") { moveTo(4f, 6.5f); lineTo(20f, 6.5f); moveTo(4f, 12f); lineTo(20f, 12f); moveTo(4f, 17.5f); lineTo(13f, 17.5f) } }
    val ArrowUp: ImageVector by lazy { icon("up") { moveTo(12f, 19f); lineTo(12f, 5f); moveTo(6f, 11f); lineTo(12f, 5f); lineTo(18f, 11f) } }
    /** A short voice wave: "talk to me". */
    val Wave: ImageVector by lazy {
        icon("wave") { moveTo(4f, 11f); lineTo(4f, 13f); moveTo(8f, 8f); lineTo(8f, 16f); moveTo(12f, 5f); lineTo(12f, 19f); moveTo(16f, 8f); lineTo(16f, 16f); moveTo(20f, 11f); lineTo(20f, 13f) }
    }
    /** Three tiles and one lifted away: connectors. */
    val Blocks: ImageVector by lazy {
        icon("blocks") {
            moveTo(4f, 11f); lineTo(10f, 11f); lineTo(10f, 20f); lineTo(4f, 20f); close()
            moveTo(10f, 14f); lineTo(16f, 14f); lineTo(16f, 20f); lineTo(10f, 20f)
            moveTo(4f, 11f); lineTo(4f, 7f); lineTo(10f, 7f); lineTo(10f, 11f)
            moveTo(14.5f, 4f); lineTo(20f, 4f); lineTo(20f, 9.5f); lineTo(14.5f, 9.5f); close()
        }
    }
    val Close: ImageVector by lazy { icon("close") { moveTo(6f, 6f); lineTo(18f, 18f); moveTo(18f, 6f); lineTo(6f, 18f) } }
}

// ── The orb ─────────────────────────────────────────────────────────────────

enum class OrbMood { Idle, Thinking, Listening }

/**
 * Namma's living mark: a glass disc holding a soft terracotta body that never
 * quite keeps its shape, circled by a tilted orbit with a small moon that
 * passes behind the body and in front of it. Idle it drifts; thinking it
 * quickens and breathes; listening it swells with your voice.
 */
@Composable
fun NammaOrb(
    size: Dp,
    modifier: Modifier = Modifier,
    mood: OrbMood = OrbMood.Idle,
    level: Float = 0f,
    disc: Boolean = true,
    contentDescription: String? = null,
    onClick: (() -> Unit)? = null,
) {
    val t = NammaTheme.tokens
    val reduce = rememberReducedMotion()
    val speed = animateFloatAsState(when (mood) { OrbMood.Idle -> 1f; OrbMood.Thinking -> 2.8f; OrbMood.Listening -> 1.7f }, tween(1100), label = "orbSpeed")
    val energy = animateFloatAsState(when (mood) { OrbMood.Idle -> 0f; OrbMood.Thinking -> 1f; OrbMood.Listening -> 0.5f }, tween(900), label = "orbEnergy")
    val voice = animateFloatAsState(if (mood == OrbMood.Listening) level.coerceIn(0f, 1f) else 0f, spring(dampingRatio = 0.55f, stiffness = 300f), label = "orbVoice")
    val clock = remember { mutableFloatStateOf(1.7f) }
    val awake = LocalOrbsAwake.current
    LaunchedEffect(reduce, awake) {
        if (reduce || !awake) return@LaunchedEffect
        suspend fun run() {
            var last = 0L
            while (true) {
                withFrameNanos { n ->
                    if (last != 0L) clock.floatValue += ((n - last) / 1_000_000_000f).coerceAtMost(0.1f) * speed.value
                    last = n
                }
                // Idle, the drift is slow: ~30 fps looks the same and leaves the
                // UI thread (and the 120 Hz screen) free for touch. Working or
                // listening, it runs every frame.
                if (speed.value < 1.05f && voice.value < 0.01f) kotlinx.coroutines.delay(28)
            }
        }
        // An endless clock: run under the infinite-animation policy when there is
        // one, so UI tests (which pause endless animations) don't wait on it forever.
        val policy = coroutineContext[androidx.compose.ui.platform.InfiniteAnimationPolicy]
        if (policy != null) policy.onInfiniteOperation { run() } else run()
    }
    val source = remember { MutableInteractionSource() }
    val tick = rememberTick()
    val dark = t.dark
    val body = t.accentBright.takeIf { dark } ?: t.accent
    val bodyLight = lerpColor(body, Color.White, if (dark) 0.28f else 0.32f)
    val bodyDeep = lerpColor(body, Color.Black, 0.18f)
    val ink = if (dark) Color(0xFFF7F5F0) else Color(0xFF2A2926)
    val discTop = if (dark) Color(0xFF3A3A39) else Color(0xFFFFFFFF)
    val discBottom = if (dark) Color(0xFF242424) else Color(0xFFF1F0EC)
    val rim = if (dark) Color.White.copy(alpha = 0.07f) else Color.Black.copy(alpha = 0.07f)

    val base = modifier.size(size)
        .then(if (disc) Modifier.shadow(if (dark) 10.dp else 8.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.35f), spotColor = Color.Black.copy(alpha = 0.35f)) else Modifier)
        .then(if (onClick != null) Modifier.pressScale(source, 0.9f).clip(CircleShape)
            .clickable(source, indication = null, role = Role.Button) { tick(true); onClick() } else Modifier)
        .semantics {
            if (contentDescription != null) this.contentDescription = contentDescription
            stateDescription = when (mood) { OrbMood.Thinking -> "Working"; OrbMood.Listening -> "Listening"; else -> "Ready" }
        }
    // Its own layer: each tick re-records only the orb, never the bar around it.
    Box(base.graphicsLayer().drawBehind {
        val time = clock.floatValue
        val e = energy.value
        val v = voice.value
        val w = this.size.width
        val c = Offset(w / 2f, this.size.height / 2f)
        if (disc) {
            drawCircle(Brush.verticalGradient(listOf(discTop, discBottom)), radius = w / 2f)
            drawCircle(rim, radius = w / 2f - 0.5f, style = Stroke(1f))
        }
        val breathe = 1f + e * 0.045f * sin(time * 2.1f) + v * 0.22f
        val r = w * (if (disc) 0.235f else 0.33f) * breathe
        val center = c + Offset(r * 0.05f * sin(time * 0.55f), r * 0.04f * cos(time * 0.43f))
        // Orbit geometry (tilted ellipse) — drawn in two halves for depth.
        val rx = w * (if (disc) 0.36f else 0.47f)
        val ry = rx * (0.30f + 0.05f * sin(time * 0.37f))
        val tilt = -16f + 7f * sin(time * 0.29f)
        val sw = max(1.2f, w * 0.032f)
        val moonA = time * 1.15f
        val moonFront = sin(moonA) > 0f
        // Thinking glow.
        if (e > 0.01f) drawCircle(body.copy(alpha = 0.22f * e * (0.6f + 0.4f * sin(time * 2.1f))), radius = r * 1.55f, center = center)
        // Back half of the orbit, then the moon when it's behind.
        rotate(tilt, c) {
            drawArc(ink.copy(alpha = 0.32f), 180f, 180f, false, Offset(c.x - rx, c.y - ry), Size(rx * 2, ry * 2), style = Stroke(sw * 0.85f, cap = StrokeCap.Round))
            if (!moonFront) drawMoon(c, rx, ry, moonA, sw, ink, behind = true)
        }
        // The body.
        val path = blobPath(center, r, time, 0.055f + e * 0.035f + v * 0.05f)
        drawPath(path, Brush.radialGradient(listOf(bodyLight, body, bodyDeep), center = center + Offset(-r * 0.35f, -r * 0.45f), radius = r * 1.9f))
        // A soft highlight, like light on clay.
        drawCircle(Color.White.copy(alpha = if (dark) 0.16f else 0.22f), radius = r * 0.32f, center = center + Offset(-r * 0.34f, -r * 0.38f))
        // Front half of the orbit and the moon when it's in front.
        rotate(tilt, c) {
            drawArc(ink.copy(alpha = 0.95f), 0f, 180f, false, Offset(c.x - rx, c.y - ry), Size(rx * 2, ry * 2), style = Stroke(sw, cap = StrokeCap.Round))
            if (moonFront) drawMoon(c, rx, ry, moonA, sw, ink, behind = false)
        }
    })
}

private fun DrawScope.drawMoon(c: Offset, rx: Float, ry: Float, a: Float, sw: Float, ink: Color, behind: Boolean) {
    val p = Offset(c.x + rx * cos(a), c.y + ry * sin(a))
    val depth = (sin(a) + 1f) / 2f          // 0 = far, 1 = near
    drawCircle(ink.copy(alpha = if (behind) 0.4f else 1f), radius = sw * (1.05f + 0.75f * depth), center = p)
}

/** A closed, smooth, slowly-changing blob (sum of a few phase-drifting harmonics). */
private fun blobPath(c: Offset, r: Float, time: Float, wobble: Float): Path {
    val n = 48
    val pts = Array(n) { i ->
        val th = (i.toFloat() / n) * 2f * PI.toFloat()
        val k = 1f + wobble * (0.55f * sin(2 * th + time * 0.9f) + 0.38f * sin(3 * th - time * 1.25f + 1.1f) + 0.22f * sin(5 * th + time * 0.7f + 2.3f))
        Offset(c.x + r * k * cos(th), c.y + r * k * sin(th))
    }
    return Path().apply {
        fillType = PathFillType.NonZero
        val m0 = (pts[n - 1] + pts[0]) / 2f
        moveTo(m0.x, m0.y)
        for (i in 0 until n) {
            val p = pts[i]
            val m = (p + pts[(i + 1) % n]) / 2f
            quadraticTo(p.x, p.y, m.x, m.y)
        }
        close()
    }
}

fun lerpColor(a: Color, b: Color, t: Float) = Color(
    a.red + (b.red - a.red) * t, a.green + (b.green - a.green) * t, a.blue + (b.blue - a.blue) * t, a.alpha + (b.alpha - a.alpha) * t)

// ── Round chrome ────────────────────────────────────────────────────────────

/** A 48dp glass circle (menu, back, close). */
@Composable
fun ChromeCircle(icon: ImageVector, contentDescription: String, modifier: Modifier = Modifier, size: Dp = 48.dp, onClick: () -> Unit) {
    val t = NammaTheme.tokens
    val source = remember { MutableInteractionSource() }
    val tick = rememberTick()
    Box(
        modifier.size(size).pressScale(source)
            .shadow(if (t.dark) 6.dp else 4.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.25f), spotColor = Color.Black.copy(alpha = 0.25f))
            .clip(CircleShape).background(t.chrome.copy(alpha = 0.94f))
            .border(1.dp, if (t.dark) Color.White.copy(alpha = 0.05f) else Color.Black.copy(alpha = 0.06f), CircleShape)
            .clickable(source, indication = androidx.compose.material3.ripple(), role = Role.Button) { tick(false); onClick() }
            .semantics { this.contentDescription = contentDescription },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, Modifier.size(22.dp), tint = t.fg) }
}

/** The account pill: connectors, then your initials (Settings). */
@Composable
fun AccountPill(initials: String, onConnectors: () -> Unit, onAccount: () -> Unit, modifier: Modifier = Modifier, alert: Boolean = false,
                onNotifications: (() -> Unit)? = null) {
    val t = NammaTheme.tokens
    val tick = rememberTick()
    Row(
        modifier.height(48.dp)
            .shadow(if (t.dark) 6.dp else 4.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.25f), spotColor = Color.Black.copy(alpha = 0.25f))
            .clip(CircleShape).background(t.chrome.copy(alpha = 0.94f))
            .border(1.dp, if (t.dark) Color.White.copy(alpha = 0.05f) else Color.Black.copy(alpha = 0.06f), CircleShape)
            .padding(4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (onNotifications != null) {
            val s0 = remember { MutableInteractionSource() }
            Box(
                Modifier.size(40.dp).pressScale(s0).clip(CircleShape)
                    .clickable(s0, indication = androidx.compose.material3.ripple(), role = Role.Button) { tick(false); onNotifications() }
                    .semantics { contentDescription = "Notifications" },
                contentAlignment = Alignment.Center,
            ) { Icon(T.Bell, null, Modifier.size(21.dp), tint = t.fg) }
            Spacer(Modifier.width(2.dp))
        }
        val s1 = remember { MutableInteractionSource() }
        Box(
            Modifier.size(40.dp).pressScale(s1).clip(CircleShape)
                .clickable(s1, indication = androidx.compose.material3.ripple(), role = Role.Button, onClickLabel = "Connectors") { tick(false); onConnectors() }
                .semantics { contentDescription = "Connectors" + if (alert) ", something needs you" else "" },
            contentAlignment = Alignment.Center,
        ) {
            Icon(EmberIcons.Blocks, null, Modifier.size(22.dp), tint = t.fg)
            if (alert) Box(Modifier.align(Alignment.TopEnd).offset((-6).dp, 6.dp).size(9.dp).clip(CircleShape).background(t.accentBright.takeIf { t.dark } ?: t.accent)
                .border(1.5.dp, t.chrome, CircleShape))
        }
        Spacer(Modifier.width(2.dp))
        val s2 = remember { MutableInteractionSource() }
        Box(
            Modifier.size(40.dp).pressScale(s2).clip(CircleShape)
                .background(if (t.dark) Color(0xFF1C1C1C) else Color(0xFFF0F0ED))
                .clickable(s2, indication = androidx.compose.material3.ripple(), role = Role.Button, onClickLabel = "Settings") { tick(false); onAccount() }
                .semantics { contentDescription = "Your account and settings" },
            contentAlignment = Alignment.Center,
        ) {
            if (initials.isNotBlank()) Text(initials, color = t.fg, fontWeight = FontWeight.SemiBold, fontSize = 15.sp, letterSpacing = 0.3.sp)
            else Icon(T.UserCircle, null, Modifier.size(22.dp), tint = t.fg)
        }
    }
}

/** "Santhosh Reddy" → "SR". */
fun initialsOf(name: String): String = name.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }.take(2)
    .joinToString("") { it.first().uppercase() }

/**
 * The floating top bar: menu on the left, the orb (or a page title) in the
 * middle, the account pill on the right, over a fade so content scrolls
 * softly under it.
 */
@Composable
fun ShellTopBar(
    onMenu: () -> Unit,
    center: @Composable () -> Unit,
    right: @Composable () -> Unit,
    modifier: Modifier = Modifier,
    onNew: (() -> Unit)? = null,
) {
    val t = NammaTheme.tokens
    Box(modifier.fillMaxWidth()) {
        Box(Modifier.matchParentSize().background(Brush.verticalGradient(
            0f to t.bg, 0.55f to t.bg.copy(alpha = 0.82f), 1f to t.bg.copy(alpha = 0f))))
        Box(Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 14.dp).padding(top = 6.dp, bottom = 18.dp).height(64.dp)) {
            MenuPill(onMenu, onNew, Modifier.align(Alignment.CenterStart))
            Box(Modifier.align(Alignment.Center)) { center() }
            Box(Modifier.align(Alignment.CenterEnd)) { right() }
        }
    }
}

/**
 * The left pill, mirroring the account pill: the menu, and — on the
 * conversation — a new-chat pencil that slides out beside it.
 */
@Composable
private fun MenuPill(onMenu: () -> Unit, onNew: (() -> Unit)?, modifier: Modifier = Modifier) {
    val t = NammaTheme.tokens
    val tick = rememberTick()
    var lastNew by remember { mutableStateOf(onNew) }
    if (onNew != null) lastNew = onNew
    Row(
        modifier.height(48.dp)
            .shadow(if (t.dark) 6.dp else 4.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.25f), spotColor = Color.Black.copy(alpha = 0.25f))
            .clip(CircleShape).background(t.chrome.copy(alpha = 0.94f))
            .border(1.dp, if (t.dark) Color.White.copy(alpha = 0.05f) else Color.Black.copy(alpha = 0.06f), CircleShape)
            .padding(4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        val s1 = remember { MutableInteractionSource() }
        Box(
            Modifier.size(40.dp).pressScale(s1).clip(CircleShape)
                .clickable(s1, indication = androidx.compose.material3.ripple(), role = Role.Button) { tick(false); onMenu() }
                .semantics { contentDescription = "Chats and places" },
            contentAlignment = Alignment.Center,
        ) { Icon(EmberIcons.Menu, null, Modifier.size(22.dp), tint = t.fg) }
        androidx.compose.animation.AnimatedVisibility(
            visible = onNew != null,
            enter = androidx.compose.animation.expandHorizontally(spring(dampingRatio = 0.85f, stiffness = 500f)) + androidx.compose.animation.fadeIn(tween(160)),
            exit = androidx.compose.animation.shrinkHorizontally(tween(180)) + androidx.compose.animation.fadeOut(tween(120)),
        ) {
            Row {
                Spacer(Modifier.width(2.dp))
                val s2 = remember { MutableInteractionSource() }
                Box(
                    Modifier.size(40.dp).pressScale(s2).clip(CircleShape)
                        .clickable(s2, indication = androidx.compose.material3.ripple(), role = Role.Button) { tick(true); lastNew?.invoke() }
                        .semantics { contentDescription = "New chat" },
                    contentAlignment = Alignment.Center,
                ) { Icon(T.Pencil, null, Modifier.size(21.dp), tint = t.fg) }
            }
        }
    }
}

/** The centre title on pages that aren't the conversation (Tasks, Projects…). */
@Composable
fun ShellTitle(text: String) {
    Text(text, style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold, fontSize = 18.sp),
        maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.semantics { heading() })
}

// ── The push drawer ─────────────────────────────────────────────────────────

@Stable
class DrawerController internal constructor(internal val progress: Animatable<Float, AnimationVector1D>, private val scope: kotlinx.coroutines.CoroutineScope) {
    val isOpen: Boolean get() = progress.targetValue > 0.5f
    val fraction: Float get() = progress.value
    fun open() { scope.launch { progress.animateTo(1f, spring(dampingRatio = 0.86f, stiffness = 420f)) } }
    fun close() { scope.launch { progress.animateTo(0f, spring(dampingRatio = 0.9f, stiffness = 480f)) } }
    internal fun settle(velocity: Float, widthPx: Float) {
        val target = when {
            velocity > 900f -> 1f
            velocity < -900f -> 0f
            else -> if (progress.value > 0.5f) 1f else 0f
        }
        scope.launch { progress.animateTo(target, spring(dampingRatio = 0.86f, stiffness = 420f), initialVelocity = velocity / widthPx) }
    }
    internal fun snapBy(deltaPx: Float, widthPx: Float) { scope.launch { progress.snapTo((progress.value + deltaPx / widthPx).coerceIn(0f, 1f)) } }
}

@Composable
fun rememberDrawerController(): DrawerController {
    val scope = rememberCoroutineScope()
    return remember { DrawerController(Animatable(0f), scope) }
}

/**
 * The page slides right and settles into a rounded card while the drawer
 * rises from behind it. Drag from the left edge to pull it open; drag the
 * page back (or tap it) to close.
 */
@Composable
fun PushDrawer(controller: DrawerController, drawer: @Composable () -> Unit, modifier: Modifier = Modifier, edgeEnabled: Boolean = true, content: @Composable () -> Unit) {
    val t = NammaTheme.tokens
    val density = LocalDensity.current
    val tick = rememberTick()
    BackHandler(enabled = controller.isOpen) { controller.close() }
    BoxWithConstraints(modifier.fillMaxSize().background(if (t.dark) Color(0xFF050505) else Color(0xFFEDEDEA))) {
        val widthPx = with(density) { (maxWidth * 0.80f).toPx() }
        // Read the live fraction only inside layer/draw lambdas, so a drag or a
        // spring moves layers without recomposing the page every frame.
        val moving by remember { derivedStateOf { controller.fraction > 0.001f } }
        val settledOpen by remember { derivedStateOf { controller.fraction > 0.999f && !controller.progress.isRunning } }
        val drag = rememberDraggableState { d -> controller.snapBy(d, widthPx) }
        // The drawer, behind: a little parallax and a fade (kept composed, so opening never waits on it; alpha 0 skips its drawing while closed).
        Box(Modifier.fillMaxHeight().width(maxWidth * 0.80f)
            .graphicsLayer { val p = controller.fraction; translationX = -(1f - p) * widthPx * 0.22f; alpha = (p * 1.4f).coerceAtMost(1f) }) {
                CompositionLocalProvider(LocalOrbsAwake provides moving) { drawer() }
            }
        // The page, in front.
        Box(
            Modifier.fillMaxSize()
                .graphicsLayer {
                    val p = controller.fraction
                    translationX = p * widthPx
                    val s = 1f - 0.07f * p
                    scaleX = s; scaleY = s
                    shape = RoundedCornerShape((30.dp.toPx() * p).coerceAtLeast(0f))
                    clip = p > 0.001f
                    shadowElevation = if (p > 0.001f) 24.dp.toPx() * p else 0f
                }
                // Stays attached for the whole gesture (removing it mid-drag would cancel the swipe);
                // once open, the overlay below takes the drags first.
                .then(if (edgeEnabled) Modifier.draggable(drag, Orientation.Horizontal,
                    onDragStarted = { tick(false) },
                    onDragStopped = { v -> controller.settle(v, widthPx) }) else Modifier),
        ) {
            content()
            if (moving) Box(Modifier.fillMaxSize()
                .drawBehind { drawRect(Color.Black.copy(alpha = if (t.dark) 0.25f * controller.fraction else 0.06f * controller.fraction)) }
                .draggable(drag, Orientation.Horizontal, onDragStopped = { v -> controller.settle(v, widthPx) })
                .clickable(remember { MutableInteractionSource() }, indication = null, onClickLabel = "Close the menu") { controller.close() })
        }
        // Swipe right anywhere on the page to pull the drawer out (content that
        // scrolls sideways keeps its own swipe), plus an edge zone held back from
        // the system Back gesture (Android honours up to 200dp of it per edge).
        if (edgeEnabled && !settledOpen) Box(
            Modifier.align(Alignment.CenterStart).width(24.dp).height(200.dp).systemGestureExclusion()
                .draggable(drag, Orientation.Horizontal,
                    onDragStarted = { tick(false) },
                    onDragStopped = { v -> controller.settle(v, widthPx) }),
        )
    }
}

// ── Pages that grow out of the orb ──────────────────────────────────────────

/** Where the orb sits on screen, so its page can pour out of it. */
fun Modifier.trackBounds(onBounds: (Rect) -> Unit): Modifier =
    this.onGloballyPositioned { onBounds(it.boundsInRoot()) }

/** Orbs that are built but out of sight (a hidden sheet, the closed drawer) stop their clock. */
val LocalOrbsAwake = androidx.compose.runtime.compositionLocalOf { true }

/** How far the orb's page is open (0..1, eased), for parts of it that move on their own. */
val LocalPourProgress = androidx.compose.runtime.staticCompositionLocalOf<() -> Float> { { 1f } }

/** The pour's timeline: one curve, played forwards to open and backwards to close. */
private val PourEasing = androidx.compose.animation.core.CubicBezierEasing(0.32f, 0f, 0.18f, 1f)
private const val PourMillis = 620

/**
 * The orb's page wells out of the orb like a liquid: the orb stays exactly
 * where it is, and from its round edge a soft, slightly rippling disc spreads
 * evenly in every direction until it covers the screen. Closing plays the very
 * same motion backwards: the page draws in from every side, evenly, back into
 * the orb's edge. The orb (a copy, [orb], drawn at the same spot) stays on top,
 * so the page always visibly comes from it and returns to it.
 *
 * [pos] is the timeline's position (0 = in the orb, 1 = open), moved linearly
 * and eased in the drawing, so reverse is exactly reverse. The page is built
 * once, shortly after launch, and kept (out of sight) so opening never waits
 * on building it; the back swipe draws it in as you drag. [backEnabled] lets a
 * page pushed over it (or a sheet) take Back first.
 */
@Composable
fun OrbPour(
    visible: Boolean,
    pos: Animatable<Float, androidx.compose.animation.core.AnimationVector1D>,
    orbBounds: () -> Rect,
    onDismiss: () -> Unit,
    backEnabled: Boolean = true,
    orb: @Composable () -> Unit,
    content: @Composable () -> Unit,
) {
    val t = NammaTheme.tokens
    val reduce = rememberReducedMotion()
    val scope = rememberCoroutineScope()
    var built by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { kotlinx.coroutines.delay(900); built = true }
    if (visible) built = true
    fun dur(from: Float, to: Float) = tween<Float>((PourMillis * kotlin.math.abs(to - from)).roundToInt().coerceAtLeast(1), easing = androidx.compose.animation.core.LinearEasing)
    LaunchedEffect(visible) {
        if (visible) {
            // Let the first frame (the page laid out) pass before the clock starts.
            androidx.compose.runtime.withFrameNanos { }
            if (reduce) pos.snapTo(1f) else pos.animateTo(1f, dur(pos.value, 1f))
        } else if (pos.value > 0f) {
            if (reduce) pos.snapTo(0f) else pos.animateTo(0f, dur(pos.value, 0f))
        }
    }
    if (!built) return
    androidx.activity.compose.PredictiveBackHandler(enabled = visible && backEnabled) { events ->
        try {
            events.collect { e -> pos.snapTo(1f - 0.8f * e.progress) }
            onDismiss()
        } catch (c: kotlin.coroutines.cancellation.CancellationException) {
            scope.launch { pos.animateTo(1f, dur(pos.value, 1f)) }
            throw c
        }
    }
    val density = LocalDensity.current
    fun phase(v: Float, from: Float, len: Float) = ((v - from) / len).coerceIn(0f, 1f).let { it * it * (3f - 2f * it) }
    fun orbAt(w: Float): Rect = orbBounds().takeIf { it.width > 0f }
        ?: Rect(Offset(w / 2f, with(density) { 64.dp.toPx() }), with(density) { 30.dp.toPx() })
    // The liquid's edge at eased progress v: a circle around the orb's centre that
    // starts on the orb's rim and grows past the farthest corner, its edge rippling
    // gently (most mid-way, none at either end) so it reads as a fluid, not a wipe.
    fun ripple(v: Float, w: Float, h: Float, path: androidx.compose.ui.graphics.Path) {
        val o = orbAt(w)
        val c = o.center
        val r0 = o.width * 0.47f
        val far = maxOf(
            kotlin.math.hypot(c.x, c.y), kotlin.math.hypot(w - c.x, c.y),
            kotlin.math.hypot(c.x, h - c.y), kotlin.math.hypot(w - c.x, h - c.y),
        ) * 1.06f
        val r = r0 + (far - r0) * v
        val wave = kotlin.math.sin(kotlin.math.PI.toFloat() * v)
        val amp = minOf(r * 0.045f, with(density) { 26.dp.toPx() }) * wave
        val ph = v * 5.2f
        val n = 120
        path.reset()
        for (i in 0..n) {
            val a = (i.toFloat() / n) * 2f * kotlin.math.PI.toFloat()
            val d = r + amp * (0.55f * kotlin.math.sin(3f * a + ph) + 0.3f * kotlin.math.sin(5f * a - ph * 1.3f) + 0.15f * kotlin.math.sin(8f * a + ph * 2.1f))
            val x = c.x + d * kotlin.math.cos(a)
            val y = c.y + d * kotlin.math.sin(a)
            if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
        }
        path.close()
    }
    val eased = { PourEasing.transform(pos.value.coerceIn(0f, 1f)) }
    val rim = t.accent
    val edge = remember { androidx.compose.ui.graphics.Path() }
    CompositionLocalProvider(LocalOrbsAwake provides (visible && LocalOrbsAwake.current)) {
        Box(Modifier.fillMaxSize().layout { m, c ->
            val p = m.measure(c)
            // Out of sight (closed): kept built but not placed or drawn.
            layout(p.width, p.height) { if (pos.value > 0.0005f) p.place(0, 0) }
        }) {
            Box(
                Modifier.fillMaxSize()
                    .graphicsLayer {
                        val v = eased()
                        clip = v < 0.999f
                        shape = if (v < 0.999f) GenericShape { s, _ -> ripple(v, s.width, s.height, this) }
                            else androidx.compose.ui.graphics.RectangleShape
                    }
                    .background(t.bg),
            ) {
                // The page's content rises into place as the liquid spreads (nothing grows).
                Box(Modifier.fillMaxSize().graphicsLayer {
                    val v = eased()
                    translationY = (1f - v) * 56.dp.toPx()
                    compositingStrategy = androidx.compose.ui.graphics.CompositingStrategy.ModulateAlpha
                    alpha = phase(v, 0.3f, 0.5f)
                }) { CompositionLocalProvider(LocalPourProgress provides eased) { content() } }
            }
            // A faint tinted rim on the moving edge, so the spread is visible over a same-colour page.
            Box(Modifier.fillMaxSize().drawBehind {
                val v = eased()
                if (v > 0.001f && v < 0.999f) {
                    ripple(v, size.width, size.height, edge)
                    val a = kotlin.math.sin(kotlin.math.PI.toFloat() * v) * (if (t.dark) 0.5f else 0.35f)
                    drawPath(edge, rim.copy(alpha = a), style = Stroke(with(density) { 1.5.dp.toPx() }))
                }
            })
            // The orb on top, exactly where (and as big as) it sits in the bar, the whole time:
            // the page leaves from its edge and returns to it, and the orb never moves.
            Box(Modifier.layout { m, c ->
                    val p = m.measure(androidx.compose.ui.unit.Constraints())
                    layout(c.maxWidth, c.maxHeight) {
                        val ctr = orbAt(c.maxWidth.toFloat()).center
                        p.place((ctr.x - p.width / 2f).roundToInt(), (ctr.y - p.height / 2f).roundToInt())
                    }
                }
                ) { orb() }
        }
    }
}

/** A row of rounded tiles separated by hairline gaps — Ember's grouped list. */
@Composable
fun GapDivider() {
    Box(Modifier.fillMaxWidth().height(2.dp).background(NammaTheme.tokens.bg))
}

/** A soft "working" line: the words shimmer while the agent thinks. */
@Composable
fun ShimmerText(text: String, modifier: Modifier = Modifier) {
    val t = NammaTheme.tokens
    val tr = androidx.compose.animation.core.rememberInfiniteTransition(label = "shimmer")
    val x by tr.animateFloat(-0.4f, 1.4f, androidx.compose.animation.core.infiniteRepeatable(tween(1500, easing = androidx.compose.animation.core.LinearEasing)), label = "x")
    BoxWithConstraints(modifier) {
        val wpx = with(LocalDensity.current) { maxWidth.toPx().coerceAtMost(600f) }
        Text(text, style = MaterialTheme.typography.bodyLarge.copy(
            brush = Brush.linearGradient(
                listOf(t.fgSubtle, t.fg, t.fgSubtle),
                start = Offset(wpx * (x - 0.3f), 0f), end = Offset(wpx * (x + 0.3f), 0f),
            ),
        ), modifier = Modifier.semantics { liveRegion = androidx.compose.ui.semantics.LiveRegionMode.Polite })
    }
}

/** A pill button: filled (ink on paper) or outlined. */
@Composable
fun PillButton(text: String, modifier: Modifier = Modifier, outlined: Boolean = true, enabled: Boolean = true, onClick: () -> Unit) {
    val t = NammaTheme.tokens
    val source = remember { MutableInteractionSource() }
    val tick = rememberTick()
    Box(
        modifier.height(40.dp).pressScale(source, 0.95f).clip(CircleShape)
            .background(if (outlined) Color.Transparent else t.fg)
            .then(if (outlined) Modifier.border(1.dp, t.fg.copy(alpha = if (t.dark) 0.22f else 0.18f), CircleShape) else Modifier)
            .clickable(source, indication = androidx.compose.material3.ripple(), enabled = enabled, role = Role.Button) { tick(false); onClick() }
            .padding(horizontal = 18.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(text, style = MaterialTheme.typography.labelLarge.copy(fontSize = 15.sp, fontWeight = FontWeight.SemiBold),
            color = (if (outlined) t.fg else t.bg).copy(alpha = if (enabled) 1f else 0.4f))
    }
}

/** A small rounded square with a service's initial, tinted by its name. */
@Composable
fun ServiceBadge(name: String, size: Dp = 40.dp) {
    val hues = listOf(Color(0xFF4F7DF3), Color(0xFFE0784F), Color(0xFF2FA37A), Color(0xFF9A6BEF), Color(0xFF1F9BB8), Color(0xFFD6577F), Color(0xFFC79A2B))
    val tone = hues[abs(name.lowercase().hashCode()) % hues.size]
    val t = NammaTheme.tokens
    Box(Modifier.size(size).clip(RoundedCornerShape(size * 0.3f)).background(if (t.dark) Color(0xFF111111) else Color.White)
        .border(1.dp, tone.copy(alpha = 0.35f), RoundedCornerShape(size * 0.3f)), contentAlignment = Alignment.Center) {
        Text(name.trim().take(1).uppercase().ifEmpty { "•" }, color = tone, fontWeight = FontWeight.Bold, fontSize = (size.value * 0.44f).sp)
    }
}

/** Overlapping badges for "what's connected" (at most four). */
@Composable
fun BadgeStack(names: List<String>, size: Dp = 26.dp) {
    val shown = names.take(4)
    Box(Modifier.width(size + size * 0.7f * (shown.size - 1).coerceAtLeast(0)).height(size)) {
        shown.forEachIndexed { i, n -> Box(Modifier.offset(x = size * 0.7f * i)) { ServiceBadge(n, size) } }
    }
}

@Suppress("unused")
private fun Float.roundPx() = this.roundToInt()

// ── Stack motion: pages move like the tabs ──────────────────────────────────
// A pushed page and the one under it slide side by side on the tab bar's own
// spring, easing back a touch (smaller, fainter) as they leave, exactly as the
// tab pages do. Translation, scale and alpha only: cheap to draw, never
// recomposed per frame, and the back swipe drags it with your finger.

/** The tab pager's spring. */
fun <T> pushSpring() = spring<T>(dampingRatio = 0.9f, stiffness = 340f)

/**
 * Places a page at [x] screen-widths (0 in place, 1 off to the right, -1 off
 * to the left), easing back with distance like a tab page.
 */
fun Modifier.stackLayer(x: () -> Float, t: com.namma.agent.ui.theme.Tokens, opaque: Boolean): Modifier = this
    .graphicsLayer {
        val v = x()
        val off = kotlin.math.abs(v).coerceAtMost(1f)
        translationX = v * size.width
        compositingStrategy = androidx.compose.ui.graphics.CompositingStrategy.ModulateAlpha
        val sc = 1f - 0.05f * off
        scaleX = sc; scaleY = sc
        alpha = 1f - 0.35f * off
    }
    .then(if (opaque) Modifier.drawBehind { drawRect(t.bg) } else Modifier)

/** A pushed screen: slides in from the right as the page before slides out left, like changing tabs. */
@Composable
fun androidx.compose.animation.AnimatedVisibilityScope.PushPage(
    isCovered: () -> Boolean,
    isRoot: () -> Boolean = { false },
    content: @Composable () -> Unit,
) {
    val t = NammaTheme.tokens
    val reduce = rememberReducedMotion()
    var entered by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    val firstTime = remember { !entered }
    LaunchedEffect(Unit) { entered = true }
    if (reduce) { content(); return }
    val x = transition.animateFloat(transitionSpec = { pushSpring() }, label = "push") { s ->
        when (s) {
            androidx.compose.animation.EnterExitState.PreEnter -> if (!firstTime) -1f else if (isRoot()) 0f else 1f
            androidx.compose.animation.EnterExitState.Visible -> 0f
            androidx.compose.animation.EnterExitState.PostExit -> if (isCovered()) -1f else 1f
        }
    }
    Box(Modifier.fillMaxSize().stackLayer({ x.value }, t, opaque = true)) { content() }
}

/** The bottom of a stack (the tabs, the Settings list): slides out left under a pushed page, back in on return. */
@Composable
fun androidx.compose.animation.AnimatedVisibilityScope.TabPage(content: @Composable () -> Unit) {
    val t = NammaTheme.tokens
    val x = transition.animateFloat(transitionSpec = { pushSpring() }, label = "base") { s ->
        if (s == androidx.compose.animation.EnterExitState.Visible) 0f else -1f
    }
    Box(Modifier.fillMaxSize().stackLayer({ x.value }, t, opaque = false)) { content() }
}

/**
 * The shell's stand-in inside the NavHost: draws nothing, but reports where
 * the (always-built) shell should sit as pages slide over it and away, so
 * going back never waits on rebuilding the chat.
 */
@Composable
fun androidx.compose.animation.AnimatedVisibilityScope.StackPosition(onX: (Float) -> Unit) {
    val x = transition.animateFloat(transitionSpec = { pushSpring() }, label = "base") { s ->
        if (s == androidx.compose.animation.EnterExitState.Visible) 0f else -1f
    }
    LaunchedEffect(x) { androidx.compose.runtime.snapshotFlow { x.value }.collect(onX) }
}
