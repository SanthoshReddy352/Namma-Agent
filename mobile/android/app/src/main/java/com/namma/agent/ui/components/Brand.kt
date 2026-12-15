package com.namma.agent.ui.components

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ColorFilter
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.namma.agent.R
import android.graphics.BitmapFactory
import androidx.annotation.DrawableRes
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.painter.BitmapPainter
import androidx.compose.ui.graphics.painter.Painter
import androidx.compose.ui.platform.LocalContext
import com.namma.agent.ui.theme.NammaTheme

private fun Color.mix(other: Color, t: Float) = Color(
    red * (1 - t) + other.red * t, green * (1 - t) + other.green * t, blue * (1 - t) + other.blue * t, 1f)

/**
 * The brand mark: the laurel-crowned statue on a coin (Logo.jsx "medallion").
 * [solid] is the home screen's opaque coin with a crisp accent rim.
 */
@Composable
fun Medallion(size: Dp, modifier: Modifier = Modifier, solid: Boolean = false, glow: Boolean = true, contentDescription: String? = null) {
    val t = NammaTheme.tokens
    val face = if (t.dark) t.coinFace else t.surfaceRaised
    val bg = if (solid) Brush.radialGradient(listOf(t.coinFace, t.coinFace))
    else if (t.dark) Brush.radialGradient(listOf(t.coinFace, t.accent.mix(Color(232, 230, 224), 0.84f), t.accent.mix(Color(205, 203, 198), 0.66f)))
    else Brush.radialGradient(listOf(t.surfaceRaised, t.accentWash, t.accent.copy(alpha = 0.22f).compositeOn(t.accentWash)))
    val ink = if (solid || t.dark) t.coinInk else t.logoInk
    val bold = solid || size <= 40.dp
    Box(
        modifier
            .size(size)
            .then(if (glow) Modifier.shadow(if (solid) 14.dp else 8.dp, CircleShape, ambientColor = t.accent, spotColor = t.accent) else Modifier)
            .clip(CircleShape)
            .background(bg)
            .border(if (solid) 2.dp else 1.dp, t.accent.copy(alpha = if (solid) 0.55f else 0.35f), CircleShape)
            .then(if (contentDescription != null) Modifier.semantics { this.contentDescription = contentDescription } else Modifier),
    ) {
        // Silhouette filled with the coin face, then the engraving in ink (86% wide, from 12% down).
        val m = Modifier.fillMaxWidth(0.86f).align(Alignment.TopCenter).padding(top = size * 0.08f)
        Image(smoothPainter(R.drawable.brand_logo_fill), null, m, contentScale = ContentScale.FillWidth,
            colorFilter = ColorFilter.tint(if (solid) t.coinFace else face, BlendMode.SrcIn))
        Image(smoothPainter(if (bold) R.drawable.brand_logo_mask_bold else R.drawable.brand_logo_mask), null, m,
            contentScale = ContentScale.FillWidth, colorFilter = ColorFilter.tint(ink, BlendMode.SrcIn))
    }
}

private fun Color.compositeOn(bg: Color): Color {
    val a = alpha
    return Color(red * a + bg.red * (1 - a), green * a + bg.green * (1 - a), blue * a + bg.blue * (1 - a), 1f)
}

private val PERSONA_ART = mapOf(
    "augustus" to Triple(R.drawable.persona_augustus, R.drawable.persona_augustus_bold, R.drawable.persona_augustus_fill),
    "aurelius" to Triple(R.drawable.persona_aurelius, R.drawable.persona_aurelius_bold, R.drawable.persona_aurelius_fill),
    "caesar" to Triple(R.drawable.persona_caesar, R.drawable.persona_caesar_bold, R.drawable.persona_caesar_fill),
    "cicero" to Triple(R.drawable.persona_cicero, R.drawable.persona_cicero_bold, R.drawable.persona_cicero_fill),
    "seneca" to Triple(R.drawable.persona_seneca, R.drawable.persona_seneca_bold, R.drawable.persona_seneca_fill),
)

/** The id of a bundled engraving for a persona (by id, or by its portrait url). */
fun personaArtId(id: String, portrait: String = ""): String? {
    val key = id.lowercase()
    if (key in PERSONA_ART) return key
    return Regex("/brand/personas/([a-z0-9_-]+)\\.").find(portrait)?.groupValues?.get(1)?.takeIf { it in PERSONA_ART }
}

private val TONES = listOf(Color(37, 99, 235), Color(217, 119, 6), Color(5, 150, 105), Color(124, 58, 237), Color(8, 145, 178), Color(219, 39, 119))

/**
 * A persona's portrait exactly like PersonaPortrait.jsx: the engraving as two
 * tinted masks (silhouette fill + line ink) on a solid coin with an accent rim;
 * the default persona is the brand medallion; others get a monogram.
 */
@Composable
fun PersonaCoin(id: String, name: String, size: Dp, modifier: Modifier = Modifier, portrait: String = "", active: Boolean = false) {
    val t = NammaTheme.tokens
    val ring = if (active) Modifier.border(2.dp, t.accent, CircleShape).padding(3.dp) else Modifier
    Box(modifier.then(ring).semantics { contentDescription = name }) {
        val art = personaArtId(id, portrait)
        when {
            id == "core" -> Medallion(if (active) size - 6.dp else size, solid = true, glow = false)
            art != null -> {
                val (line, bold, fill) = PERSONA_ART.getValue(art)
                val s = if (active) size - 6.dp else size
                Box(
                    Modifier.size(s).clip(CircleShape).background(t.coinFace)
                        .border(1.5.dp, t.accent.copy(alpha = 0.55f), CircleShape),
                ) {
                    val m = Modifier.fillMaxSize(0.92f).align(Alignment.BottomCenter)
                    Image(smoothPainter(fill), null, m, colorFilter = ColorFilter.tint(t.coinFace, BlendMode.SrcIn))
                    Image(smoothPainter(if (s <= 40.dp) bold else line), null, m, colorFilter = ColorFilter.tint(t.coinInk, BlendMode.SrcIn))
                }
            }
            else -> {
                val tone = TONES[(id.fold(0) { h, c -> h * 31 + c.code }.toUInt() % TONES.size.toUInt()).toInt()]
                val words = name.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }
                val mono = when {
                    words.isEmpty() -> "?"
                    words.size == 1 -> words[0].take(2)
                    else -> "${words[0][0]}${words[1][0]}"
                }.uppercase()
                Box(Modifier.size(if (active) size - 6.dp else size).clip(CircleShape).background(tone.copy(alpha = 0.16f)), contentAlignment = Alignment.Center) {
                    Text(mono, color = tone, fontWeight = FontWeight.SemiBold, fontSize = (size.value * 0.32f).sp)
                }
            }
        }
    }
}

/**
 * The chat background (ChatBackdrop.jsx + index.css .chat-bg): two colour
 * washes (the theme accent and the mode's paint), the owner's ink drawing
 * reaching in from the top-right, crumpled paper, and a calm veil over the
 * reading area. Washes drift slowly; while a turn runs the ink pulses.
 */
@Composable
fun ChatBackdrop(mode: String = "agent", busy: Boolean = false, page: Boolean = false, modifier: Modifier = Modifier) {
    val t = NammaTheme.tokens
    // Ember is a quiet, flat canvas: no paper, no ink.
    if (t.ember) { Box(modifier.fillMaxSize().background(t.bg)); return }
    val paint by animateColorAsState(t.modePaint(mode), tween(800), label = "paint")
    // No perpetual animation: a static backdrop costs nothing per frame. Only the
    // ink pulses, and only while a reply is streaming.
    val inkPulse = if (busy) {
        val pulse = rememberInfiniteTransition(label = "ink")
        pulse.animateFloat(0f, 1f, infiniteRepeatable(tween(1300), RepeatMode.Reverse), label = "ink").value
    } else 0f
    val aA = if (t.dark) 0.36f else 0.40f
    val aB = if (t.dark) 0.28f else 0.32f
    val artA = if (t.dark) 0.20f else 0.30f
    BoxWithConstraints(modifier.fillMaxSize().background(t.bg)) {
        val wash = Modifier.fillMaxSize().graphicsLayer { scaleX = 1.02f; scaleY = 1.02f }
        Image(painterResource(R.drawable.bg_wash_a), null, wash, contentScale = ContentScale.Crop,
            colorFilter = ColorFilter.tint(t.paintA.copy(alpha = aA), BlendMode.SrcIn))
        Image(painterResource(R.drawable.bg_wash_b), null, wash.graphicsLayer { scaleX = 1.03f; scaleY = 1.03f }, contentScale = ContentScale.Crop,
            colorFilter = ColorFilter.tint(paint.copy(alpha = aB), BlendMode.SrcIn))
        // Top-right: the inked hand hangs in from the top edge (fades out downwards).
        val inkColor = if (busy) t.ink.copy(alpha = artA).mixAlpha(paint, inkPulse * 0.5f) else t.ink.copy(alpha = artA)
        Image(
            painterResource(R.drawable.bg_art_drip), null,
            Modifier.align(Alignment.TopEnd).offset(x = (-20).dp).fillMaxHeight(0.42f).aspectRatio(350f / 640f)
                .graphicsLayer { alpha = 0.99f }
                .drawWithContent {
                    drawContent()
                    drawRect(Brush.verticalGradient(0.5f to Color.Black, 1f to Color.Transparent), blendMode = BlendMode.DstIn)
                },
            contentScale = ContentScale.Fit, colorFilter = ColorFilter.tint(inkColor, BlendMode.SrcIn),
        )
        if (maxWidth > 600.dp) {
            Image(painterResource(R.drawable.bg_art_masks), null,
                Modifier.align(Alignment.BottomStart).padding(16.dp).fillMaxHeight(0.3f).aspectRatio(515f / 731f).graphicsLayer { rotationZ = -6f },
                colorFilter = ColorFilter.tint(t.ink.copy(alpha = artA), BlendMode.SrcIn))
        }
        Image(
            painterResource(if (t.dark) R.drawable.bg_paper else R.drawable.bg_paper_shade), null, Modifier.fillMaxSize(),
            contentScale = ContentScale.Crop, alpha = if (t.dark) 0.10f else 0.45f,
        )
        Box(Modifier.fillMaxSize().background(t.bg.copy(alpha = if (page) 0.42f else if (t.dark) 0.60f else 0.66f)))
    }
}

private fun Color.mixAlpha(other: Color, t: Float): Color =
    Color(red * (1 - t) + other.red * t, green * (1 - t) + other.green * t, blue * (1 - t) + other.blue * t, alpha + (0.25f * t))

private val smoothCache = HashMap<Int, BitmapPainter>()

/**
 * The engravings are large bitmaps (up to 1024px) drawn at 30–90dp. With the
 * default filter that shrink aliases into a pixelated smudge; mipmaps plus
 * high-quality filtering keep the fine lines smooth at every size.
 */
@Composable
fun smoothPainter(@DrawableRes id: Int): Painter {
    val res = LocalContext.current.resources
    return remember(id) {
        synchronized(smoothCache) {
            smoothCache.getOrPut(id) {
                val bmp = BitmapFactory.decodeResource(res, id).also { it.setHasMipMap(true) }
                BitmapPainter(bmp.asImageBitmap(), filterQuality = FilterQuality.High)
            }
        }
    }
}
