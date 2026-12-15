package com.namma.agent.ui.components

import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.util.LruCache
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.o
import com.namma.agent.data.obj
import com.namma.agent.data.s
import com.namma.agent.data.strings
import com.namma.agent.device.Geo
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.util.concurrent.TimeUnit
import kotlin.math.PI
import kotlin.math.floor
import kotlin.math.ln
import kotlin.math.tan

/**
 * Web Mercator math for the map cards (unit-tested): where a point lands, in
 * tile-size units, at a zoom level, and the largest zoom that fits a set of points
 * in a frame.
 */
object TileMath {
    const val TILE = 256.0

    fun x(lng: Double, z: Int): Double = (lng + 180.0) / 360.0 * TILE * (1 shl z)
    fun y(lat: Double, z: Int): Double {
        val r = Math.toRadians(lat.coerceIn(-85.0, 85.0))
        return (1.0 - ln(tan(r) + 1.0 / Math.cos(r)) / PI) / 2.0 * TILE * (1 shl z)
    }

    /** The highest zoom (≤ [maxZoom]) at which every point fits in [w]×[h] map units, less [pad] on each side. */
    fun fitZoom(points: List<Pair<Double, Double>>, w: Double, h: Double, pad: Double, maxZoom: Int = 17): Int {
        if (points.size < 2) return 15.coerceAtMost(maxZoom)
        for (z in maxZoom downTo 1) {
            val xs = points.map { x(it.second, z) }; val ys = points.map { y(it.first, z) }
            if (xs.max() - xs.min() <= w - 2 * pad && ys.max() - ys.min() <= h - 2 * pad) return z
        }
        return 1
    }

    /** Tiles (x, y) covering a [w]×[h] frame centred on world point ([cx], [cy]) at zoom [z]. */
    fun tiles(cx: Double, cy: Double, w: Double, h: Double, z: Int): List<Pair<Int, Int>> {
        val n = 1 shl z
        val x0 = floor((cx - w / 2) / TILE).toInt(); val x1 = floor((cx + w / 2) / TILE).toInt()
        val y0 = floor((cy - h / 2) / TILE).toInt().coerceAtLeast(0); val y1 = floor((cy + h / 2) / TILE).toInt().coerceAtMost(n - 1)
        return (y0..y1).flatMap { ty -> (x0..x1).map { tx -> tx to ty } }
    }
}

/** OpenStreetMap tiles, cached in memory and on disk for a week (the tile policy asks for caching and a real User-Agent). */
private object Tiles {
    private val http = OkHttpClient.Builder().connectTimeout(8, TimeUnit.SECONDS).readTimeout(10, TimeUnit.SECONDS).build()
    private val memory = LruCache<String, ImageBitmap>(48)
    private const val WEEK_MS = 7L * 24 * 3600 * 1000

    fun cached(key: String): ImageBitmap? = memory.get(key)

    suspend fun load(context: Context, z: Int, x: Int, y: Int): ImageBitmap? = withContext(Dispatchers.IO) {
        val n = 1 shl z
        val wx = ((x % n) + n) % n
        val key = "$z/$wx/$y"
        memory.get(key)?.let { return@withContext it }
        val file = File(context.cacheDir, "osm-tiles/$z-$wx-$y.png")
        val bytes = if (file.exists() && System.currentTimeMillis() - file.lastModified() < WEEK_MS) file.readBytes() else runCatching {
            http.newCall(Request.Builder().url("https://tile.openstreetmap.org/$key.png")
                .header("User-Agent", "Namma-Agent-Android/2.0 (map card)").build()).execute().use { r ->
                if (!r.isSuccessful) null else r.body?.bytes()
            }
        }.getOrNull()?.also { b -> runCatching { file.parentFile?.mkdirs(); file.writeBytes(b) } }
        val img = bytes?.let { runCatching { BitmapFactory.decodeByteArray(it, 0, it.size)?.asImageBitmap() }.getOrNull() }
        img?.also { memory.put(key, it) }
    }
}

/** Open a maps link in Google Maps when it's installed, else whatever handles it. */
internal fun openMaps(context: Context, uri: String) {
    if (uri.isBlank()) return
    val intent = Intent(Intent.ACTION_VIEW, Uri.parse(uri)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    runCatching { context.startActivity(Intent(intent).setPackage("com.google.android.apps.maps")) }
        .recoverCatching { context.startActivity(intent) }
}

/** A map frame: tiles, then an optional route line, a start dot and a destination pin. */
@Composable
private fun MapFrame(
    line: List<Pair<Double, Double>>, start: Pair<Double, Double>?, end: Pair<Double, Double>,
    dashed: Boolean, modifier: Modifier = Modifier,
) {
    val t = NammaTheme.tokens
    val ctx = LocalContext.current
    val density = LocalDensity.current.density
    BoxWithConstraints(modifier.background(t.surfaceSunken)) {
        val w = maxWidth.value.toDouble(); val h = maxHeight.value.toDouble()
        val pts = (line + listOfNotNull(start) + end).distinct()
        val z = remember(pts, w, h) { TileMath.fitZoom(pts, w, h, pad = 30.0) }
        val cx = remember(pts, z) { pts.map { TileMath.x(it.second, z) }.let { (it.min() + it.max()) / 2 } }
        val cy = remember(pts, z) { pts.map { TileMath.y(it.first, z) }.let { (it.min() + it.max()) / 2 } }
        val tiles = remember(cx, cy, z, w, h) { TileMath.tiles(cx, cy, w, h, z) }
        val loaded = remember(z) { mutableStateMapOf<Pair<Int, Int>, ImageBitmap>() }
        tiles.forEach { tile ->
            LaunchedEffect(z, tile) {
                val n = 1 shl z
                Tiles.cached("$z/${((tile.first % n) + n) % n}/${tile.second}")?.let { loaded[tile] = it; return@LaunchedEffect }
                Tiles.load(ctx, z, tile.first, tile.second)?.let { loaded[tile] = it }
            }
        }
        val accent = t.accent
        val scrim = if (t.dark) Color.Black.copy(alpha = 0.28f) else Color.Transparent
        val grid = t.border.copy(alpha = 0.5f)
        Canvas(Modifier.fillMaxSize()) {
            fun px(lat: Double, lng: Double) = Offset(
                ((TileMath.x(lng, z) - cx + w / 2) * density).toFloat(), ((TileMath.y(lat, z) - cy + h / 2) * density).toFloat())
            // the fallback grid shows until (or unless) tiles arrive
            val step = 32.dp.toPx()
            var gx = 0f; while (gx < size.width) { drawLine(grid, Offset(gx, 0f), Offset(gx, size.height), 1f); gx += step }
            var gy = 0f; while (gy < size.height) { drawLine(grid, Offset(0f, gy), Offset(size.width, gy), 1f); gy += step }
            val tilePx = (TileMath.TILE * density).toFloat()
            for (tile in tiles) {
                val img = loaded[tile] ?: continue
                val left = ((tile.first * TileMath.TILE - cx + w / 2) * density).toFloat()
                val top = ((tile.second * TileMath.TILE - cy + h / 2) * density).toFloat()
                drawImage(img, dstOffset = IntOffset(left.toInt(), top.toInt()), dstSize = IntSize(tilePx.toInt() + 1, tilePx.toInt() + 1))
            }
            if (scrim.alpha > 0f) drawRect(scrim)
            if (line.size >= 2) {
                val path = Path().apply { line.forEachIndexed { i, (la, ln) -> val p = px(la, ln); if (i == 0) moveTo(p.x, p.y) else lineTo(p.x, p.y) } }
                val effect = if (dashed) PathEffect.dashPathEffect(floatArrayOf(14f, 12f)) else null
                drawPath(path, Color.White, style = Stroke(7.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round, pathEffect = effect))
                drawPath(path, accent, style = Stroke(4.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round, pathEffect = effect))
            }
            start?.let { (la, ln) -> dot(px(la, ln), Color(0xFF2563EB)) }
            pin(px(end.first, end.second), accent)
        }
        Text("© OpenStreetMap", fontSize = 9.sp, color = Color(0xFF333333),
            modifier = Modifier.align(Alignment.BottomEnd).background(Color.White.copy(alpha = 0.75f), RoundedCornerShape(topStart = 6.dp))
                .padding(horizontal = 5.dp, vertical = 1.dp))
    }
}

private fun DrawScope.dot(c: Offset, color: Color) {
    drawCircle(color.copy(alpha = 0.22f), 13.dp.toPx(), c)
    drawCircle(Color.White, 7.dp.toPx(), c)
    drawCircle(color, 5.dp.toPx(), c)
}

private fun DrawScope.pin(c: Offset, color: Color) {
    val r = 9.dp.toPx()
    val head = Offset(c.x, c.y - 2.2f * r)
    val p = Path().apply {
        moveTo(c.x, c.y)
        lineTo(head.x - r * 0.82f, head.y + r * 0.6f)
        lineTo(head.x + r * 0.82f, head.y + r * 0.6f)
        close()
    }
    drawCircle(Color.Black.copy(alpha = 0.18f), r * 0.5f, Offset(c.x, c.y + 1.5f))
    drawPath(p, Color.White, style = Stroke(4.dp.toPx(), join = StrokeJoin.Round))
    drawCircle(Color.White, r + 2.dp.toPx(), head)
    drawPath(p, color)
    drawCircle(color, r, head)
    drawCircle(Color.White, r * 0.38f, head)
}

private fun modeIcon(mode: String): @Composable () -> ImageVector = when (mode) {
    "walk" -> { { T.Walk } }
    "bike" -> { { T.Bike } }
    "transit" -> { { T.Bus } }
    else -> { { T.Car } }
}

/** The `route` card: a map with the route, time and distance, and one tap into Google Maps. */
@Composable
fun RouteCard(source: String) {
    val t = NammaTheme.tokens
    val ctx = LocalContext.current
    val o = remember(source) { runCatching { JsonCodec.parseToJsonElement(source).obj() }.getOrNull() }
    if (o == null || o.o("to").isEmpty()) { CodeBlock("route", source); return }
    val from = o.o("from"); val to = o.o("to"); val mode = o.s("mode").ifBlank { "drive" }
    val line = remember(source) { Geo.decode(o.s("poly")) }
    val straight = o.b("straight")
    val dur = o.d("duration_s")
    val dist = o.d("distance_m") ?: 0.0
    val steps = o.a("steps").strings()
    var turns by rememberSaveable(source) { mutableStateOf(false) }
    val icon = modeIcon(mode)()
    val headline = when {
        dur != null -> Geo.duration(dur)
        mode == "transit" -> "Transit"
        else -> Geo.distance(dist)
    }
    val sub = listOfNotNull(
        if (dur != null) Geo.distance(dist) else null,
        if (straight) "straight line" else null,
        o.s("via").takeIf { it.isNotBlank() }?.let { "via $it" },
    ).joinToString(" · ")

    Surface(shape = RoundedCornerShape(20.dp), color = t.surfaceRaised, border = BorderStroke(1.dp, t.border), modifier = Modifier.fillMaxWidth()) {
        Column {
            Box(Modifier.fillMaxWidth().height(200.dp).clip(RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp))
                .clickable(role = Role.Button, onClickLabel = "Open the route in Google Maps") { openMaps(ctx, o.s("maps_url")) }
                .semantics { contentDescription = "Map of the route to ${o.s("title")}" }) {
                MapFrame(line, from.d("lat")?.let { it to (from.d("lng") ?: 0.0) }, (to.d("lat") ?: 0.0) to (to.d("lng") ?: 0.0),
                    dashed = straight, modifier = Modifier.fillMaxSize())
                Row(Modifier.align(Alignment.TopStart).padding(10.dp).clip(CircleShape).background(t.surfaceRaised.copy(alpha = 0.94f))
                    .padding(horizontal = 10.dp, vertical = 5.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(icon, null, Modifier.size(16.dp), tint = t.accent)
                    Spacer(Modifier.width(6.dp))
                    Text(headline, style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold, color = t.fg)
                }
            }
            Column(Modifier.padding(horizontal = 16.dp, vertical = 14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(o.s("title"), style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
                if (sub.isNotBlank()) Text(sub, style = MaterialTheme.typography.bodyMedium, color = t.fgMuted, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(8.dp).clip(CircleShape).background(Color(0xFF2563EB)))
                    Spacer(Modifier.width(8.dp))
                    Text("From ${from.s("label").ifBlank { "your location" }}", style = MaterialTheme.typography.bodySmall, color = t.fgSubtle,
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                if (steps.isNotEmpty()) {
                    TextButton(onClick = { turns = !turns }, contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 0.dp),
                        modifier = Modifier.heightIn(min = TouchTarget)) {
                        Text(if (turns) "Hide turns" else "Show ${steps.size} turns", style = MaterialTheme.typography.labelLarge)
                        Icon(if (turns) T.ChevronUp else T.ChevronDown, null, Modifier.size(18.dp))
                    }
                    AnimatedVisibility(turns) {
                        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            steps.forEachIndexed { i, s ->
                                Row {
                                    Text("${i + 1}", style = MaterialTheme.typography.labelMedium, color = t.accent, modifier = Modifier.width(22.dp))
                                    Text(s, style = MaterialTheme.typography.bodyMedium)
                                }
                            }
                        }
                    }
                }
                Spacer(Modifier.height(6.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    if (o.s("nav_uri").isNotBlank()) Button(onClick = { openMaps(ctx, o.s("nav_uri")) },
                        colors = ButtonDefaults.buttonColors(containerColor = t.accent, contentColor = t.accentFg),
                        modifier = Modifier.weight(1f).heightIn(min = TouchTarget)) {
                        Icon(T.Navigation, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("Start")
                    }
                    OutlinedButton(onClick = { openMaps(ctx, o.s("maps_url")) }, modifier = Modifier.weight(1f).heightIn(min = TouchTarget)) {
                        Icon(T.ExternalLink, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("Maps", maxLines = 1)
                    }
                }
                if (o.s("source").isNotBlank()) Text("Route from OSRM (OpenStreetMap). Traffic isn't included; Google Maps has live traffic.",
                    style = MaterialTheme.typography.labelSmall, color = t.fgSubtle)
            }
        }
    }
}

/** The `place` card: a pin on a map, the address, and Maps / Directions. */
@Composable
fun PlaceCard(source: String) {
    val t = NammaTheme.tokens
    val ctx = LocalContext.current
    val o = remember(source) { runCatching { JsonCodec.parseToJsonElement(source).obj() }.getOrNull() }
    val at = o?.o("at")
    if (o == null || at == null || at.d("lat") == null) { CodeBlock("place", source); return }
    val near = o.o("near")
    val p = (at.d("lat") ?: 0.0) to (at.d("lng") ?: 0.0)
    val you = near.d("lat")?.let { it to (near.d("lng") ?: 0.0) }
    // Show "you" too only when it's close enough that both fit at a useful zoom.
    val showYou = you != null && Geo.haversine(you.first, you.second, p.first, p.second) < 25_000
    Surface(shape = RoundedCornerShape(20.dp), color = t.surfaceRaised, border = BorderStroke(1.dp, t.border), modifier = Modifier.fillMaxWidth()) {
        Column {
            Box(Modifier.fillMaxWidth().height(172.dp).clip(RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp))
                .clickable(role = Role.Button, onClickLabel = "Open in Google Maps") { openMaps(ctx, o.s("maps_url")) }
                .semantics { contentDescription = "Map showing ${o.s("title")}" }) {
                MapFrame(emptyList(), if (showYou) you else null, p, dashed = false, modifier = Modifier.fillMaxSize())
            }
            Column(Modifier.padding(horizontal = 16.dp, vertical = 14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(T.MapPin, null, Modifier.size(18.dp), tint = t.accent)
                    Spacer(Modifier.width(8.dp))
                    Text(o.s("title"), style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
                }
                if (you != null) Text("${Geo.distance(Geo.haversine(you.first, you.second, p.first, p.second))} away (straight line)",
                    style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Button(onClick = { openMaps(ctx, o.s("nav_uri")) }, colors = ButtonDefaults.buttonColors(containerColor = t.accent, contentColor = t.accentFg),
                        modifier = Modifier.weight(1f).heightIn(min = TouchTarget)) {
                        Icon(T.Navigation, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("Directions")
                    }
                    OutlinedButton(onClick = { openMaps(ctx, o.s("maps_url")) }, modifier = Modifier.weight(1f).heightIn(min = TouchTarget)) {
                        Icon(T.ExternalLink, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("Maps", maxLines = 1)
                    }
                }
            }
        }
    }
}
