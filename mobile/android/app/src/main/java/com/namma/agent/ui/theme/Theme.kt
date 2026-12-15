package com.namma.agent.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontVariation
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.namma.agent.R

/**
 * The desktop app's design tokens (namma_agent/webui/src/index.css), one to
 * one: the same five themes, the same paper / ink / brand values, light and
 * dark. Screens read [NammaTheme.tokens] for anything Material doesn't name
 * (logo ink, coin face, the mode paints of the chat background).
 */
@Immutable
data class Tokens(
    val dark: Boolean,
    val bg: Color,
    val surface: Color,
    val surfaceRaised: Color,
    val surfaceSunken: Color,
    val surfaceHover: Color,
    val fg: Color,
    val fgMuted: Color,
    val fgSubtle: Color,
    val border: Color,
    val borderSoft: Color,
    val accent: Color,
    val accentFg: Color,
    val accentWash: Color,
    val accentSoft: Color,
    val accentDeep: Color,
    val accentBright: Color,
    val danger: Color,
    val warning: Color,
    val success: Color,
    val logoInk: Color,
    val coinFace: Color,
    val coinInk: Color,
    val ink: Color,              // the line art's ink (chat background)
    val serifIsCinzel: Boolean,
    // ── The Ember look (the phone's default): a quiet near-black / warm-white
    // canvas, monochrome controls, terracotta only where it means something.
    val ember: Boolean = false,
    val userBubble: Color = accentWash,      // the user's message pill
    val userBubbleFg: Color = fg,
    val bubble: Color = surfaceRaised,       // the assistant's reply card
    val chrome: Color = surfaceRaised,       // floating round controls (menu, back, account pill)
    val navBar: Color = surfaceRaised,       // the bottom capsule
    val navSelected: Color = accent,         // the selected tab's pill
    val navSelectedFg: Color = accentFg,
) {
    /** Paint of the chat background for a conversation mode (agent / chat / setup). */
    fun modePaint(mode: String): Color = when (mode) {
        "chat" -> if (dark) rgb(248, 128, 100) else rgb(194, 84, 64)     // Scriba: terracotta
        "setup" -> if (dark) rgb(45, 212, 191) else rgb(13, 148, 136)   // Architectus: teal
        else -> if (dark) rgb(251, 191, 36) else rgb(202, 138, 4)       // Imperator: gold
    }
    val paintA: Color get() = if (dark) accentBright else accent
}

private fun rgb(r: Int, g: Int, b: Int) = Color(r, g, b)

/** A desktop theme's raw palette (light surfaces + night surfaces). */
data class Palette(
    val id: String, val label: String,
    val paper: Color, val paperSoft: Color, val paperPanel: Color, val paperSink: Color,
    val ink: Color, val inkSoft: Color, val inkFaint: Color, val line: Color, val lineSoft: Color,
    val brand: Color, val brandSoft: Color, val brandDeep: Color, val brandWash: Color, val accentBright: Color,
    val night: Color, val nightSoft: Color, val nightPanel: Color, val nightLine: Color, val nightInk: Color, val nightFaint: Color,
    val darkBrand: Color? = null, val darkBrandDeep: Color? = null,
)

val Palettes = listOf(
    // Ember: the phone's own look (Phase 26). Surfaces sampled to sit like a
    // well-lit sheet of paper by day and a warm near-black by night.
    Palette("ember", "Ember",
        rgb(249, 249, 247), rgb(240, 240, 237), rgb(255, 255, 255), rgb(232, 232, 228),
        rgb(20, 20, 19), rgb(94, 93, 89), rgb(125, 124, 117), rgb(229, 228, 223), rgb(238, 237, 233),
        rgb(198, 97, 63), rgb(245, 201, 184), rgb(168, 78, 48), rgb(253, 238, 231), rgb(217, 119, 87),
        rgb(11, 11, 11), rgb(32, 32, 31), rgb(45, 45, 45), rgb(55, 55, 54), rgb(240, 239, 234), rgb(163, 161, 154),
        darkBrand = rgb(217, 119, 87), darkBrandDeep = rgb(224, 138, 109)),
    Palette("default", "Default",
        rgb(246, 248, 252), rgb(238, 241, 247), rgb(255, 255, 255), rgb(233, 237, 245),
        rgb(16, 19, 26), rgb(90, 96, 110), rgb(104, 110, 123), rgb(230, 233, 240), rgb(239, 241, 246),
        rgb(47, 107, 255), rgb(231, 238, 255), rgb(31, 79, 214), rgb(241, 245, 255), rgb(111, 155, 255),
        rgb(13, 16, 23), rgb(20, 25, 37), rgb(26, 32, 48), rgb(40, 48, 63), rgb(231, 236, 245), rgb(152, 161, 179)),
    Palette("slate", "Slate",
        rgb(244, 246, 249), rgb(233, 237, 242), rgb(255, 255, 255), rgb(226, 231, 238),
        rgb(27, 34, 48), rgb(92, 102, 120), rgb(98, 108, 125), rgb(221, 227, 234), rgb(234, 238, 243),
        rgb(61, 96, 148), rgb(228, 235, 243), rgb(45, 74, 120), rgb(238, 243, 248), rgb(138, 168, 211),
        rgb(17, 22, 30), rgb(26, 33, 44), rgb(33, 42, 56), rgb(48, 58, 75), rgb(221, 228, 238), rgb(139, 151, 168)),
    Palette("classic", "Classic",
        rgb(250, 249, 245), rgb(243, 241, 234), rgb(255, 255, 255), rgb(239, 236, 227),
        rgb(45, 42, 38), rgb(107, 103, 96), rgb(114, 109, 99), rgb(232, 228, 217), rgb(240, 237, 228),
        rgb(204, 120, 92), rgb(224, 168, 144), rgb(184, 98, 63), rgb(246, 236, 230), rgb(224, 168, 144),
        rgb(38, 38, 36), rgb(48, 48, 46), rgb(47, 47, 45), rgb(61, 61, 58), rgb(236, 233, 226), rgb(168, 163, 154)),
    Palette("mono", "Mono",
        rgb(250, 250, 250), rgb(242, 242, 242), rgb(255, 255, 255), rgb(235, 235, 235),
        rgb(23, 23, 23), rgb(92, 92, 92), rgb(110, 110, 110), rgb(228, 228, 228), rgb(239, 239, 239),
        rgb(63, 63, 70), rgb(231, 231, 234), rgb(24, 24, 27), rgb(244, 244, 245), rgb(161, 161, 170),
        rgb(18, 18, 18), rgb(31, 31, 31), rgb(38, 38, 38), rgb(56, 56, 56), rgb(237, 237, 237), rgb(150, 150, 150),
        darkBrand = rgb(82, 82, 91), darkBrandDeep = rgb(113, 113, 122)),
    Palette("imperium", "Imperium",
        rgb(248, 244, 236), rgb(240, 234, 222), rgb(255, 252, 246), rgb(233, 225, 211),
        rgb(38, 26, 24), rgb(98, 80, 72), rgb(110, 92, 82), rgb(228, 218, 202), rgb(238, 231, 219),
        rgb(122, 30, 78), rgb(238, 220, 230), rgb(94, 20, 60), rgb(247, 237, 241), rgb(222, 140, 186),
        rgb(22, 14, 18), rgb(33, 22, 28), rgb(44, 30, 37), rgb(64, 46, 54), rgb(242, 233, 224), rgb(178, 160, 152),
        darkBrand = rgb(150, 48, 102), darkBrandDeep = rgb(176, 64, 124)),
)

/**
 * Every palette wears the Ember look (fonts, shapes, chrome, motion); only the
 * colours change. Ember's own values are hand-tuned; the other palettes get
 * the same roles derived from their colours with the same proportions.
 */
fun tokensFor(p: Palette, dark: Boolean): Tokens {
    val base = baseTokensFor(p, dark)
    if (p.id == "ember") return if (dark) base.copy(
        ember = true, surfaceHover = rgb(38, 38, 37), accentWash = rgb(43, 26, 20), accentSoft = rgb(86, 36, 18),
        userBubble = rgb(86, 36, 18), userBubbleFg = rgb(250, 236, 229), bubble = rgb(36, 36, 36),
        chrome = rgb(45, 45, 45), navBar = rgb(21, 21, 21), navSelected = rgb(45, 45, 45), navSelectedFg = base.fg,
    ) else base.copy(
        ember = true, surfaceRaised = rgb(255, 255, 255), surfaceHover = rgb(240, 240, 237),
        userBubble = rgb(253, 206, 186), userBubbleFg = rgb(38, 20, 12), bubble = rgb(240, 240, 237),
        chrome = rgb(255, 255, 255), navBar = rgb(255, 255, 255), navSelected = rgb(20, 20, 19), navSelectedFg = rgb(249, 249, 247),
    )
    fun mix(a: Color, b: Color, f: Float) = Color(a.red + (b.red - a.red) * f, a.green + (b.green - a.green) * f, a.blue + (b.blue - a.blue) * f)
    return if (dark) {
        val brand = p.darkBrand ?: p.brand
        base.copy(
            ember = true, surfaceHover = mix(p.nightSoft, p.nightPanel, 0.5f),
            accentWash = mix(p.night, brand, 0.16f), accentSoft = mix(p.night, brand, 0.36f),
            userBubble = mix(p.night, brand, 0.36f), userBubbleFg = mix(p.nightInk, Color.White, 0.6f),
            bubble = mix(p.night, p.nightPanel, 0.75f), chrome = p.nightPanel,
            navBar = mix(p.night, p.nightSoft, 0.5f), navSelected = p.nightPanel, navSelectedFg = base.fg,
        )
    } else base.copy(
        ember = true, surfaceRaised = p.paperPanel, surfaceHover = p.paperSoft,
        userBubble = mix(Color.White, p.brand, 0.27f), userBubbleFg = mix(p.ink, p.brandDeep, 0.35f),
        bubble = p.paperSoft, chrome = p.paperPanel, navBar = p.paperPanel,
        navSelected = p.ink, navSelectedFg = p.paper,
    )
}

private fun baseTokensFor(p: Palette, dark: Boolean): Tokens = if (!dark) Tokens(
    dark = false, bg = p.paper, surface = p.paperPanel, surfaceRaised = p.paperPanel, surfaceSunken = p.paperSoft,
    surfaceHover = p.paperSoft, fg = p.ink, fgMuted = p.inkSoft, fgSubtle = p.inkFaint, border = p.line, borderSoft = p.lineSoft,
    accent = p.brand, accentFg = Color.White, accentWash = p.brandWash, accentSoft = p.brandSoft, accentDeep = p.brandDeep,
    accentBright = p.accentBright, danger = rgb(200, 30, 30), warning = rgb(161, 98, 7), success = rgb(4, 120, 87),
    logoInk = rgb(44, 56, 104), coinFace = p.paperPanel, coinInk = rgb(44, 56, 104), ink = p.ink,
    serifIsCinzel = false,
) else Tokens(
    dark = true, bg = p.night, surface = p.nightSoft, surfaceRaised = p.nightPanel, surfaceSunken = p.night,
    surfaceHover = p.nightSoft, fg = p.nightInk, fgMuted = p.nightFaint, fgSubtle = p.nightFaint, border = p.nightLine,
    borderSoft = p.nightLine.copy(alpha = 0.6f),
    accent = p.darkBrand ?: p.brand, accentFg = Color.White, accentWash = p.nightSoft, accentSoft = p.nightPanel,
    accentDeep = p.darkBrandDeep ?: p.brandDeep, accentBright = p.accentBright,
    danger = rgb(248, 113, 113), warning = rgb(251, 191, 36), success = rgb(52, 211, 153),
    logoInk = rgb(178, 192, 238), coinFace = rgb(247, 245, 239), coinInk = rgb(28, 31, 46), ink = p.nightInk,
    serifIsCinzel = false,
)

private fun schemeFor(t: Tokens): ColorScheme {
    val s = baseSchemeFor(t)
    // Ember keeps controls monochrome (switches, buttons, progress): ink on paper.
    return if (!t.ember) s else s.copy(
        // The palette's own ink, a touch softened (Ember: 214,213,206 by night, 56,56,53 by day).
        primary = Color(t.fg.red + (t.bg.red - t.fg.red) * (if (t.dark) 0.11f else 0.155f),
            t.fg.green + (t.bg.green - t.fg.green) * (if (t.dark) 0.11f else 0.155f),
            t.fg.blue + (t.bg.blue - t.fg.blue) * (if (t.dark) 0.11f else 0.155f)), onPrimary = t.bg,
        primaryContainer = t.surfaceRaised, onPrimaryContainer = t.fg,
        secondaryContainer = t.surfaceHover, onSecondaryContainer = t.fg,
        surfaceContainer = t.surface, surfaceContainerHigh = t.surface, surfaceContainerHighest = t.surfaceHover,
        inversePrimary = t.accent,
    )
}

private fun baseSchemeFor(t: Tokens): ColorScheme = if (!t.dark) lightColorScheme(
    primary = t.accent, onPrimary = t.accentFg, primaryContainer = t.accentWash, onPrimaryContainer = t.accentDeep,
    secondary = t.accentDeep, onSecondary = Color.White, secondaryContainer = t.surfaceSunken, onSecondaryContainer = t.fg,
    tertiary = t.success, onTertiary = Color.White, tertiaryContainer = t.accentWash, onTertiaryContainer = t.fg,
    background = t.bg, onBackground = t.fg, surface = t.bg, onSurface = t.fg,
    surfaceVariant = t.surfaceSunken, onSurfaceVariant = t.fgMuted,
    surfaceContainerLowest = t.surface, surfaceContainerLow = t.surface, surfaceContainer = t.surfaceSunken,
    surfaceContainerHigh = t.surfaceSunken, surfaceContainerHighest = t.surfaceHover,
    outline = t.fgSubtle.copy(alpha = 0.6f), outlineVariant = t.border,
    error = t.danger, onError = Color.White, errorContainer = Color(0xFFFDECEC), onErrorContainer = Color(0xFF7F1D1D),
    inverseSurface = t.fg, inverseOnSurface = t.bg, inversePrimary = t.accentBright,
) else darkColorScheme(
    primary = t.accent, onPrimary = t.accentFg, primaryContainer = t.surfaceRaised, onPrimaryContainer = t.fg,
    secondary = t.accentBright, onSecondary = t.bg, secondaryContainer = t.surfaceRaised, onSecondaryContainer = t.fg,
    tertiary = t.success, onTertiary = t.bg, tertiaryContainer = t.surfaceRaised, onTertiaryContainer = t.fg,
    background = t.bg, onBackground = t.fg, surface = t.bg, onSurface = t.fg,
    surfaceVariant = t.surface, onSurfaceVariant = t.fgMuted,
    surfaceContainerLowest = t.surface, surfaceContainerLow = t.surface, surfaceContainer = t.surfaceRaised,
    surfaceContainerHigh = t.surfaceRaised, surfaceContainerHighest = t.surfaceRaised,
    outline = t.fgSubtle.copy(alpha = 0.7f), outlineVariant = t.border,
    error = t.danger, onError = t.bg, errorContainer = Color(0xFF3B1414), onErrorContainer = Color(0xFFFECACA),
    inverseSurface = t.fg, inverseOnSurface = t.bg, inversePrimary = t.accent,
)

// ── Type: the desktop's stacks. Body = the platform's UI font (Segoe UI on
// Windows, Roboto/Google Sans here); headings = Georgia's open twin Gelasio, or
// Cinzel in the Imperium theme; code = JetBrains Mono. ───────────────────────

private fun variable(id: Int, w: Int) = Font(id, FontWeight(w), variationSettings = FontVariation.Settings(FontVariation.weight(w)))

val Gelasio = FontFamily(variable(R.font.gelasio, 400), variable(R.font.gelasio, 500), variable(R.font.gelasio, 600), variable(R.font.gelasio, 700))
val Cinzel = FontFamily(variable(R.font.cinzel, 400), variable(R.font.cinzel, 600), variable(R.font.cinzel, 700))
/** Figtree (SIL OFL 1.1): the phone's UI face, open and round like a friendly grotesque. */
val Figtree = FontFamily(variable(R.font.figtree, 400), variable(R.font.figtree, 500), variable(R.font.figtree, 600), variable(R.font.figtree, 700))
val JetBrainsMono = FontFamily(variable(R.font.jetbrains_mono, 400), variable(R.font.jetbrains_mono, 600))

// Ligatures off: code must show what was typed (`-->` stays three characters, not an arrow).
val MonoStyle = TextStyle(fontFamily = JetBrainsMono, fontSize = 13.sp, lineHeight = 19.sp, fontFeatureSettings = "liga 0, calt 0")

private fun typographyFor(serif: FontFamily, cinzel: Boolean, sansHeadings: Boolean = false): Typography {
    val b = Typography().let { d ->
        // Every style in Figtree first; headings then take the theme's own face.
        fun f(s: TextStyle) = s.copy(fontFamily = Figtree)
        Typography(
            displayLarge = f(d.displayLarge), displayMedium = f(d.displayMedium), displaySmall = f(d.displaySmall),
            headlineLarge = f(d.headlineLarge), headlineMedium = f(d.headlineMedium), headlineSmall = f(d.headlineSmall),
            titleLarge = f(d.titleLarge), titleMedium = f(d.titleMedium), titleSmall = f(d.titleSmall),
            bodyLarge = f(d.bodyLarge), bodyMedium = f(d.bodyMedium), bodySmall = f(d.bodySmall),
            labelLarge = f(d.labelLarge), labelMedium = f(d.labelMedium), labelSmall = f(d.labelSmall),
        )
    }
    val ls = if (sansHeadings) (-0.3).sp else if (cinzel) 0.4.sp else (-0.2).sp
    val face = if (sansHeadings) Figtree else serif
    fun h(s: TextStyle, w: FontWeight = FontWeight.SemiBold) = s.copy(fontFamily = face, fontWeight = w, letterSpacing = ls)
    return Typography(
        displayLarge = h(b.displayLarge), displayMedium = h(b.displayMedium), displaySmall = h(b.displaySmall),
        headlineLarge = h(b.headlineLarge), headlineMedium = h(b.headlineMedium.copy(fontSize = 26.sp)),
        headlineSmall = h(b.headlineSmall.copy(fontSize = 22.sp)),
        titleLarge = h(b.titleLarge.copy(fontSize = 20.sp)),
        titleMedium = b.titleMedium.copy(fontWeight = if (sansHeadings) FontWeight.Medium else FontWeight.SemiBold, fontSize = if (sansHeadings) 17.sp else 15.sp),
        titleSmall = b.titleSmall.copy(fontWeight = FontWeight.SemiBold),
        bodyLarge = b.bodyLarge.copy(fontSize = if (sansHeadings) 16.sp else 15.sp, lineHeight = if (sansHeadings) 24.sp else 23.sp, letterSpacing = 0.1.sp),
        bodyMedium = b.bodyMedium.copy(fontSize = 14.sp, lineHeight = 20.sp, letterSpacing = 0.1.sp),
        bodySmall = b.bodySmall.copy(fontSize = 12.5.sp, lineHeight = 17.sp),
        labelLarge = b.labelLarge.copy(fontWeight = if (sansHeadings) FontWeight.Medium else FontWeight.SemiBold, fontSize = 14.sp),
        labelMedium = b.labelMedium.copy(fontSize = 12.sp, fontWeight = FontWeight.Medium),
        labelSmall = b.labelSmall.copy(fontSize = 11.sp),
    )
}

// Desktop radii: rounded-lg 8, rounded-xl 12, rounded-2xl 16, cards 20.
val AppShapes = Shapes(
    extraSmall = RoundedCornerShape(6.dp),
    small = RoundedCornerShape(8.dp),
    medium = RoundedCornerShape(12.dp),
    large = RoundedCornerShape(16.dp),
    extraLarge = RoundedCornerShape(22.dp),
)

val LocalTokens = staticCompositionLocalOf { tokensFor(Palettes[0], false) }

/** Ember's softer, larger radii (Duet-like cards and sheets). */
val EmberShapes = Shapes(
    extraSmall = RoundedCornerShape(8.dp),
    small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(16.dp),
    large = RoundedCornerShape(22.dp),
    extraLarge = RoundedCornerShape(28.dp),
)

object NammaTheme {
    val tokens: Tokens @Composable get() = LocalTokens.current
}

/** Old settings stored "dynamic" / "clay"; map them onto the desktop themes. */
fun normalizeThemeId(id: String): String = when (id) {
    "clay" -> "classic"
    "dynamic", "" -> "ember"
    else -> if (Palettes.any { it.id == id }) id else "ember"
}

@Composable
fun NammaTheme(themeId: String = "ember", darkMode: String = "system", content: @Composable () -> Unit) {
    val dark = when (darkMode) { "dark" -> true; "light" -> false; else -> isSystemInDarkTheme() }
    val palette = Palettes.firstOrNull { it.id == normalizeThemeId(themeId) } ?: Palettes[0]
    val tokens = tokensFor(palette, dark)
    val serif = if (tokens.serifIsCinzel) Cinzel else Gelasio
    CompositionLocalProvider(LocalTokens provides tokens) {
        MaterialTheme(colorScheme = schemeFor(tokens), typography = typographyFor(serif, tokens.serifIsCinzel, sansHeadings = tokens.ember),
            shapes = if (tokens.ember) EmberShapes else AppShapes) {
            // Text outside a Surface (the connect screen, dialogs' custom content)
            // would otherwise default to black — unreadable in dark mode.
            CompositionLocalProvider(LocalContentColor provides tokens.fg, content = content)
        }
    }
}
