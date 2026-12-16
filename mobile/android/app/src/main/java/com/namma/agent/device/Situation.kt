package com.namma.agent.device

import android.Manifest
import android.app.KeyguardManager
import android.app.NotificationManager
import android.app.UiModeManager
import android.content.Context
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.location.LocationManager
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.PowerManager
import androidx.core.content.ContextCompat
import com.namma.agent.data.Nudges
import com.namma.agent.data.TokenVault
import com.namma.agent.data.jsonOf
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.io.File
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Phase 24.3 (Lab: "Situation summary"): what the user is doing right now, worked out on
 * the phone with plain code (D-3: no model runs here).
 *
 * Sources, each read only when its permission is already granted (this never asks):
 * the calendar (in a meeting, the next one), Do Not Disturb, car mode or a car / earbuds
 * on Bluetooth audio, the last movement Android reported (walking, in a vehicle), the
 * rough place (only matched against the Home and Work the user saved; the coordinates
 * never leave the phone), whether the phone is in use, and how many notifications
 * arrived (counts only, never their text).
 *
 * Everything goes into a timeline on the phone, each line sealed with a Keystore key
 * ([TokenVault]), kept 48 hours. Only [summary] (one line) and a few yes/no [facts]
 * leave the phone, to feed when nudges are sent (`interruption_cost`, 20.1).
 */
object Situation {
    data class Facts(
        val inMeeting: Boolean = false,
        val meetingUntil: Long? = null,
        val nextMeetingAt: Long? = null,
        val focus: Boolean = false,
        val driving: Boolean = false,
        val activity: String? = null,        // walking | running | cycling | in a vehicle | still
        val audio: String? = null,           // car | earbuds
        val place: String = "unknown",       // home | work | out | unknown
        val usingPhone: Boolean = false,
        val notifications15m: Int = 0,
    )

    private const val PREFS = "namma_lab"
    const val K_ON = "situation"
    const val K_SHADOW = "shadow_display"
    private const val K_PLACES = "situation_places"
    private const val FILE = "situation.log"
    const val KEEP_MS = 48 * 3600 * 1000L
    private const val MAX_LINES = 800
    private const val SAME_EVERY_MS = 15 * 60 * 1000L
    const val PLACE_RADIUS_M = 250.0

    fun enabled(ctx: Context): Boolean = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(K_ON, false)
    fun setEnabled(ctx: Context, on: Boolean) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean(K_ON, on).apply()
        if (!on) clear(ctx)
    }

    /** Phase 24.1: the Shadow Display Lab switch (full build + Shizuku). */
    fun shadowEnabled(ctx: Context): Boolean = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(K_SHADOW, false)
    fun setShadowEnabled(ctx: Context, on: Boolean) =
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean(K_SHADOW, on).apply()

    // ── pure parts (unit-tested) ──────────────────────────────────────────────

    /** The one line that leaves the phone. Empty when there is nothing worth saying. */
    fun summary(f: Facts, now: Long, zone: ZoneId): String {
        val hm = DateTimeFormatter.ofPattern("HH:mm")
        fun at(ms: Long) = Instant.ofEpochMilli(ms).atZone(zone).format(hm)
        val bits = mutableListOf<String>()
        when {
            f.driving -> bits += "Driving"
            f.activity == "walking" || f.activity == "running" || f.activity == "cycling" -> bits += f.activity.replaceFirstChar { it.uppercase() }
            f.activity == "in a vehicle" -> bits += "In a vehicle"
        }
        when (f.place) {
            "home" -> bits += "at home"
            "work" -> bits += "at work"
            "out" -> if (!f.driving && f.activity != "in a vehicle") bits += "out"
        }
        if (f.inMeeting) bits += f.meetingUntil?.let { "in a meeting until ${at(it)}" } ?: "in a meeting"
        else f.nextMeetingAt?.let { if (it - now in 0..(2 * 3600 * 1000L)) bits += "meeting at ${at(it)}" }
        if (f.focus) bits += "Do Not Disturb on"
        if (f.audio == "earbuds" && !f.driving) bits += "earbuds in"
        if (bits.isEmpty()) return ""
        val line = bits.joinToString(" · ")
        return line.replaceFirstChar { it.uppercase() }
    }

    /** The yes/no facts the server's attention rules read. */
    fun facts(f: Facts): JsonObject = jsonOf(
        "in_meeting" to f.inMeeting, "focus" to f.focus, "driving" to f.driving,
        "place" to f.place, "using_phone" to f.usingPhone,
    )

    /** Driving: car mode, a car on Bluetooth audio, or Android saying "in a vehicle" with the car's audio. */
    fun driving(carMode: Boolean, audio: String?, activity: String?): Boolean =
        carMode || audio == "car" || (activity == "in a vehicle" && audio != "earbuds")

    /** A Bluetooth audio device's kind from its type and name. */
    fun audioKind(type: Int, name: String): String? {
        val n = name.lowercase()
        val carWords = listOf("car", "auto", "carplay", "android auto", "sync", "uconnect", "mbux", "bmw", "audi", "hyundai",
            "kia", "toyota", "honda", "maruti", "suzuki", "tata", "mahindra", "skoda", "volkswagen", "vw", "mg ")
        return when (type) {
            AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_BLUETOOTH_SCO ->
                if (carWords.any { w -> Regex("(^|[^a-z])${Regex.escape(w.trim())}([^a-z]|$)").containsMatchIn(n) }) "car" else "earbuds"
            AudioDeviceInfo.TYPE_BLE_HEADSET, AudioDeviceInfo.TYPE_BLE_SPEAKER, AudioDeviceInfo.TYPE_HEARING_AID -> "earbuds"
            else -> null
        }
    }

    /** "home" / "work" when within [PLACE_RADIUS_M] of a saved place, else "out"; "unknown" without a fix. */
    fun placeFor(lat: Double?, lng: Double?, places: Map<String, Pair<Double, Double>>): String {
        if (lat == null || lng == null) return "unknown"
        val hit = places.entries.filter { distanceM(lat, lng, it.value.first, it.value.second) <= PLACE_RADIUS_M }
            .minByOrNull { distanceM(lat, lng, it.value.first, it.value.second) }
        return hit?.key ?: "out"
    }

    fun distanceM(a1: Double, o1: Double, a2: Double, o2: Double): Double {
        val r = 6_371_000.0
        val dLat = Math.toRadians(a2 - a1); val dLng = Math.toRadians(o2 - o1)
        val h = sin(dLat / 2) * sin(dLat / 2) + cos(Math.toRadians(a1)) * cos(Math.toRadians(a2)) * sin(dLng / 2) * sin(dLng / 2)
        return 2 * r * atan2(sqrt(h), sqrt(1 - h))
    }

    /** Timeline lines to keep: newer than 48 h, at most [MAX_LINES]. */
    fun prune(entries: List<Pair<Long, String>>, now: Long): List<Pair<Long, String>> =
        entries.filter { now - it.first <= KEEP_MS }.takeLast(MAX_LINES)

    /** Record when the line changed, or the same line again after 15 minutes. */
    fun shouldRecord(last: Pair<Long, String>?, line: String, now: Long): Boolean =
        last == null || last.second != line || now - last.first >= SAME_EVERY_MS

    // ── reading the phone ─────────────────────────────────────────────────────

    private fun granted(ctx: Context, perm: String) =
        ContextCompat.checkSelfPermission(ctx, perm) == PackageManager.PERMISSION_GRANTED

    /** Read the sources now. Any source that fails or isn't allowed reads as "don't know". */
    fun sample(ctx: Context, now: Long = System.currentTimeMillis()): Facts {
        var inMeeting = false; var until: Long? = null; var next: Long? = null
        if (granted(ctx, Manifest.permission.READ_CALENDAR)) runCatching {
            val events = PhoneCalendar(ctx).queryEvents(now - 12 * 3600_000L, now + 3 * 3600_000L).filter { !it.allDay }
            events.filter { it.begin <= now && it.end > now }.maxByOrNull { it.end }?.let { inMeeting = true; until = it.end }
            next = events.filter { it.begin > now }.minOfOrNull { it.begin }
        }
        val focus = runCatching { Nudges.isDnd(ctx.getSystemService(NotificationManager::class.java)?.currentInterruptionFilter ?: 0) }
            .getOrDefault(false)
        val carMode = runCatching {
            (ctx.getSystemService(Context.UI_MODE_SERVICE) as UiModeManager).currentModeType == Configuration.UI_MODE_TYPE_CAR
        }.getOrDefault(false)
        val audio = runCatching {
            (ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager).getDevices(AudioManager.GET_DEVICES_OUTPUTS)
                .mapNotNull { audioKind(it.type, it.productName?.toString().orEmpty()) }
                .let { kinds -> if ("car" in kinds) "car" else kinds.firstOrNull() }
        }.getOrNull()
        val activity = runCatching {
            val raw = ctx.getSharedPreferences(LocationTools.PREFS, Context.MODE_PRIVATE).getString(LocationTools.K_ACTIVITY, null)
                ?: return@runCatching null
            val o = Json.parseToJsonElement(raw).jsonObject
            val since = o["since"]?.jsonPrimitive?.content?.toLongOrNull() ?: 0L
            if (now - since > 6 * 3600_000L && o["type"]?.jsonPrimitive?.content?.toIntOrNull() != 3) null  // stale, unless "still"
            else LocationTools.ACTIVITIES[o["type"]?.jsonPrimitive?.content?.toIntOrNull()]
        }.getOrNull()
        val place = runCatching {
            if (!granted(ctx, Manifest.permission.ACCESS_COARSE_LOCATION) && !granted(ctx, Manifest.permission.ACCESS_FINE_LOCATION)) "unknown"
            else {
                val lm = ctx.getSystemService(Context.LOCATION_SERVICE) as LocationManager
                val fix = listOf(LocationManager.PASSIVE_PROVIDER, LocationManager.NETWORK_PROVIDER, LocationManager.GPS_PROVIDER)
                    .mapNotNull { p -> runCatching { lm.getLastKnownLocation(p) }.getOrNull() }
                    .filter { now - it.time < 2 * 3600_000L }.maxByOrNull { it.time }
                placeFor(fix?.latitude, fix?.longitude, places(ctx))
            }
        }.getOrDefault("unknown")
        val using = runCatching {
            (ctx.getSystemService(Context.POWER_SERVICE) as PowerManager).isInteractive &&
                !(ctx.getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager).isKeyguardLocked
        }.getOrDefault(false)
        val notes = runCatching { NotificationTools(ctx).recentCount(now - 15 * 60_000L) }.getOrDefault(0)
        return Facts(inMeeting, until, next, focus, driving(carMode, audio, activity), activity, audio, place, using, notes)
    }

    // ── saved places (on the phone only, sealed) ──────────────────────────────

    fun places(ctx: Context): Map<String, Pair<Double, Double>> = runCatching {
        val raw = TokenVault.open(ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(K_PLACES, "") ?: "")
        if (raw.isBlank()) emptyMap() else Json.parseToJsonElement(raw).jsonObject.mapValues { (_, v) ->
            val o = v.jsonObject
            o["lat"]!!.jsonPrimitive.content.toDouble() to o["lng"]!!.jsonPrimitive.content.toDouble()
        }
    }.getOrDefault(emptyMap())

    /** Save the phone's last known spot as "home" or "work". Returns false without a recent fix. */
    fun savePlace(ctx: Context, name: String): Boolean {
        if (name !in setOf("home", "work")) return false
        if (!granted(ctx, Manifest.permission.ACCESS_COARSE_LOCATION) && !granted(ctx, Manifest.permission.ACCESS_FINE_LOCATION)) return false
        val lm = ctx.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        val fix = listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER, LocationManager.PASSIVE_PROVIDER)
            .mapNotNull { p -> runCatching { lm.getLastKnownLocation(p) }.getOrNull() }
            .filter { System.currentTimeMillis() - it.time < 30 * 60_000L }.maxByOrNull { it.time } ?: return false
        val all = places(ctx) + (name to (fix.latitude to fix.longitude))
        val json = JsonObject(all.mapValues { (_, v) -> jsonOf("lat" to v.first, "lng" to v.second) })
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(K_PLACES, TokenVault.seal(json.toString())).apply()
        return true
    }

    fun forgetPlaces(ctx: Context) = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().remove(K_PLACES).apply()

    // ── the sealed timeline ───────────────────────────────────────────────────

    private fun file(ctx: Context) = File(ctx.noBackupFilesDir, FILE)
    private val lock = Any()

    fun timeline(ctx: Context): List<Pair<Long, String>> = synchronized(lock) {
        val f = file(ctx)
        if (!f.exists()) return emptyList()
        f.readLines().mapNotNull { line ->
            val plain = TokenVault.open(line)
            val cut = plain.indexOf('|')
            if (cut <= 0) null else plain.substring(0, cut).toLongOrNull()?.let { it to plain.substring(cut + 1) }
        }
    }

    /** Sample, record in the timeline when it changed, and return the line + facts to send. */
    fun current(ctx: Context, now: Long = System.currentTimeMillis()): Pair<String, JsonObject>? {
        if (!enabled(ctx)) return null
        val f = sample(ctx, now)
        val line = summary(f, now, ZoneId.systemDefault())
        val detail = buildString {
            append(line.ifBlank { "Nothing notable" })
            f.activity?.let { append(" [movement: $it]") }
            if (f.notifications15m > 0) append(" [${f.notifications15m} notifications in 15 min]")
            if (f.usingPhone) append(" [phone in use]")
        }
        synchronized(lock) {
            val existing = timeline(ctx)
            if (shouldRecord(existing.lastOrNull(), detail, now)) {
                val kept = prune(existing + (now to detail), now)
                file(ctx).writeText(kept.joinToString("\n") { TokenVault.seal("${it.first}|${it.second}") } + "\n")
            }
        }
        return line to facts(f)
    }

    fun clear(ctx: Context) = synchronized(lock) { file(ctx).delete(); Unit }
}
