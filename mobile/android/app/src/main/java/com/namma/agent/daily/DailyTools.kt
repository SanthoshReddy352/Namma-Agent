package com.namma.agent.daily

import android.app.Notification
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.location.Location
import android.os.BatteryManager
import android.os.Bundle
import android.os.Environment
import android.os.StatFs
import android.provider.MediaStore
import com.namma.agent.data.b
import com.namma.agent.data.jsonOf
import com.namma.agent.data.s
import com.namma.agent.device.Automations
import com.namma.agent.device.LocationTools
import com.namma.agent.device.NammaNotificationListener
import com.namma.agent.device.NotificationTools
import com.namma.agent.device.PhoneTool
import com.namma.agent.device.ToolError
import com.namma.agent.device.reminderLabel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * Phase 21.9: daily jobs every build has: a digest of the chats waiting in the
 * notifications (in the owner's language), leave-now alerts, and a phone checkup
 * (battery and storage). SMS-based ones (bills, expenses, tickets, missed calls) are
 * in the `full` build's [com.namma.agent.flavor.FlavorTools].
 */
class DailyTools(private val context: Context, private val automations: () -> Automations) {

    fun all(): List<PhoneTool> = listOf(
        PhoneTool("chat_digest", "Collect the unread chat messages waiting in the notifications (WhatsApp, Telegram, SMS… only apps the owner allowed), " +
            "grouped by chat, for you to summarize — group chats first. Say the language to summarize in (e.g. Kannada, Hindi, Tamil) when the owner asks for one.",
            schema("groups_only" to bool("Only group chats (default false)"), "app" to str("Only this app (name), optional"),
                "language" to str("Language for the summary, optional")),
            readOnly = true, group = GROUP) { a -> digest(a.b("groups_only"), a.s("app"), a.s("language")) },
        PhoneTool("leave_now", "Work out when to leave for a place to arrive on time (from where the phone is now) and set a reminder for that moment.",
            schema("destination" to str("Where to (address or place name)"), "arrive_by" to str("Local time to arrive, HH:mm today or ISO like 2026-12-15T09:30"),
                required = listOf("destination", "arrive_by")),
            group = GROUP) { a -> leaveNow(a.s("destination"), a.s("arrive_by")) },
        PhoneTool("phone_checkup", "Battery (level, charging, temperature, health) and storage (free space, and what takes it: photos, videos, audio, downloads, screenshots).",
            schema(), readOnly = true, group = GROUP) { checkup() },
    ) + ScreenshotTools(context).all() + DocumentTools(context).all()

    // ── chat digest ─────────────────────────────────────────────────────────

    private fun digest(groupsOnly: Boolean, app: String, language: String): String {
        if (!NotificationTools.hasAccess(context)) throw ToolError("Reading chats needs Notification access. Only the owner can turn it on: " +
            "Settings → This phone → Notification access in Namma.")
        val l = NammaNotificationListener.live ?: throw ToolError("Notification access is on, but Android hasn't connected the reader yet. Open the app once.")
        val allowed = NotificationTools(context).allowed()
        if (allowed.isEmpty()) throw ToolError("The owner hasn't chosen any apps to read yet: Settings → This phone → Apps it may read.")
        val pm = context.packageManager
        val label = { p: String -> runCatching { pm.getApplicationLabel(pm.getApplicationInfo(p, 0)).toString() }.getOrDefault(p) }
        val lines = ArrayList<DailyParsers.ChatLine>()
        for (sbn in runCatching { l.activeNotifications }.getOrNull().orEmpty()) {
            if (sbn.packageName !in allowed) continue
            val n = sbn.notification ?: continue
            if (n.flags and Notification.FLAG_GROUP_SUMMARY != 0) continue
            val appName = label(sbn.packageName)
            if (app.isNotBlank() && !appName.contains(app.trim(), true)) continue
            val x = n.extras ?: Bundle()
            val convo = x.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE)?.toString()
            val title = convo ?: x.getCharSequence(Notification.EXTRA_TITLE)?.toString().orEmpty()
            val group = x.getBoolean(Notification.EXTRA_IS_GROUP_CONVERSATION) || convo != null
            @Suppress("DEPRECATION")
            val msgs = x.getParcelableArray(Notification.EXTRA_MESSAGES)?.mapNotNull { it as? Bundle }.orEmpty()
            if (msgs.isNotEmpty()) msgs.forEach { b ->
                val t = b.getCharSequence("text")?.toString() ?: return@forEach
                val who = b.getCharSequence("sender")?.toString()
                lines += DailyParsers.ChatLine(appName, title, group, NotificationTools.redactCodes(if (who.isNullOrBlank()) t else "$who: $t"),
                    b.getLong("time", sbn.postTime))
            } else {
                val t = (x.getCharSequence(Notification.EXTRA_BIG_TEXT) ?: x.getCharSequence(Notification.EXTRA_TEXT))?.toString() ?: continue
                lines += DailyParsers.ChatLine(appName, title, group, NotificationTools.redactCodes(t), sbn.postTime)
            }
        }
        val fmt = DateTimeFormatter.ofPattern("HH:mm")
        return DailyParsers.digest(lines, groupsOnly, language) { Instant.ofEpochMilli(it).atZone(ZoneId.systemDefault()).format(fmt) }
    }

    // ── leave now ───────────────────────────────────────────────────────────

    private suspend fun leaveNow(destination: String, arriveBy: String): String {
        val zone = ZoneId.systemDefault()
        val arrive = parseArrive(arriveBy, LocalDateTime.now(zone)) ?: throw ToolError("Couldn't read the time; use HH:mm or ISO like 2026-12-15T09:30.")
        val loc = LocationTools(context)
        val here = loc.here()
        val there = loc.lookup(destination) ?: throw ToolError("Couldn't find \"$destination\" on the map. Try a fuller address.")
        val out = FloatArray(1)
        Location.distanceBetween(here.latitude, here.longitude, there.latitude, there.longitude, out)
        val km = out[0] / 1000.0
        val mins = DailyParsers.travelMinutes(km)
        val arriveMs = arrive.atZone(zone).toInstant().toEpochMilli()
        val leaveMs = arriveMs - mins * 60_000L
        val now = System.currentTimeMillis()
        val dist = String.format(Locale.ENGLISH, "%.1f km", km)
        if (leaveMs <= now + 60_000) return "Leave now: $destination is about $dist away (about $mins min by road, with a margin), " +
            "and you want to be there by ${reminderLabel(arriveMs, zone)}."
        val set = automations().addReminder("Leave now for $destination (about $mins min) to arrive by ${arrive.format(DateTimeFormatter.ofPattern("HH:mm"))}", leaveMs)
        return "$destination is about $dist away: about $mins min by road with a 10-minute margin. Leave by ${reminderLabel(leaveMs, zone)}. $set\n" +
            "(A straight-line estimate, not live traffic: say so if the owner asks how sure it is.)"
    }

    // ── checkup ─────────────────────────────────────────────────────────────

    private suspend fun checkup(): String = withContext(Dispatchers.IO) {
        val b = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = b?.let { it.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) * 100 / it.getIntExtra(BatteryManager.EXTRA_SCALE, 100).coerceAtLeast(1) } ?: -1
        val plugged = (b?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0) != 0
        val temp = (b?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0) ?: 0) / 10.0
        val health = when (b?.getIntExtra(BatteryManager.EXTRA_HEALTH, 0)) {
            BatteryManager.BATTERY_HEALTH_GOOD -> "good"; BatteryManager.BATTERY_HEALTH_OVERHEAT -> "overheating"
            BatteryManager.BATTERY_HEALTH_DEAD -> "worn out"; BatteryManager.BATTERY_HEALTH_COLD -> "cold"; else -> "unknown"
        }
        val st = StatFs(Environment.getDataDirectory().path)
        val free = st.availableBytes; val total = st.totalBytes
        val media = listOf(
            "Photos" to MediaStore.Images.Media.EXTERNAL_CONTENT_URI, "Videos" to MediaStore.Video.Media.EXTERNAL_CONTENT_URI,
            "Audio" to MediaStore.Audio.Media.EXTERNAL_CONTENT_URI,
        ).map { (name, uri) -> Triple(name, sizeOf(uri, null), countOf(uri, null)) }
        val shots = MediaStore.Images.Media.EXTERNAL_CONTENT_URI.let { uri ->
            val sel = "${MediaStore.MediaColumns.RELATIVE_PATH} LIKE ?"
            Triple("Screenshots", sizeOf(uri, sel, "%Screenshots%"), countOf(uri, sel, "%Screenshots%"))
        }
        val readable = media.any { it.third > 0 }
        buildString {
            append("Battery: $level%${if (plugged) ", charging" else ""}, ${temp}°C, health $health.")
            if (temp >= 42) append(" It's hot: unplug fast chargers and close games or the camera.")
            append("\nStorage: ${gb(free)} free of ${gb(total)} (${(free * 100 / total.coerceAtLeast(1))}% free).")
            if (free * 10 < total) append(" Under 10% free: the phone slows down and may stop saving photos.")
            if (readable) {
                append("\nWhat takes space (that this app can see): ")
                append((media + shots).filter { it.third > 0 }.joinToString("; ") { "${it.first} ${gb(it.second)} (${it.third})" })
                append(".")
            } else append("\n(Allow Photos in Settings → This phone to see what takes the space.)")
        }
    }

    private fun countOf(uri: android.net.Uri, sel: String?, vararg args: String): Int = runCatching {
        context.contentResolver.query(uri, arrayOf(MediaStore.MediaColumns._ID), sel, args.takeIf { it.isNotEmpty() }, null)?.use { it.count } ?: 0
    }.getOrDefault(0)

    private fun sizeOf(uri: android.net.Uri, sel: String?, vararg args: String): Long = runCatching {
        context.contentResolver.query(uri, arrayOf(MediaStore.MediaColumns.SIZE), sel, args.takeIf { it.isNotEmpty() }, null)?.use { c ->
            var sum = 0L; while (c.moveToNext()) sum += c.getLong(0); sum
        } ?: 0L
    }.getOrDefault(0L)

    companion object {
        const val GROUP = "daily"

        fun gb(bytes: Long): String = if (bytes >= 1L shl 30) String.format(Locale.ENGLISH, "%.1f GB", bytes / (1L shl 30).toDouble())
            else String.format(Locale.ENGLISH, "%d MB", bytes / (1L shl 20))

        /** "09:30" → today (tomorrow if it has passed), or a full ISO local time. */
        fun parseArrive(raw: String, now: LocalDateTime): LocalDateTime? {
            val s = raw.trim()
            runCatching { return LocalDateTime.parse(s.take(19)) }
            val t = runCatching { LocalTime.parse(s.padStart(5, '0')) }.getOrNull() ?: return null
            val today = LocalDateTime.of(LocalDate.from(now), t)
            return if (today.isBefore(now)) today.plusDays(1) else today
        }

        internal fun schema(vararg props: Pair<String, JsonObject>, required: List<String> = emptyList()): JsonObject =
            jsonOf("type" to "object", "properties" to JsonObject(props.toMap()), "required" to required)
        internal fun str(desc: String) = jsonOf("type" to "string", "description" to desc)
        internal fun bool(desc: String) = jsonOf("type" to "boolean", "description" to desc)
    }
}
