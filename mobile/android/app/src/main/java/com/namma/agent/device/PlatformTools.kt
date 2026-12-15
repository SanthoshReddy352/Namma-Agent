package com.namma.agent.device

import android.Manifest
import android.app.AppOpsManager
import android.app.NotificationManager
import android.app.usage.UsageStatsManager
import android.content.ContentUris
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioManager
import android.os.Build
import android.os.Environment
import android.os.Process
import android.os.StatFs
import android.os.SystemClock
import android.provider.MediaStore
import android.provider.Settings
import android.view.KeyEvent
import com.namma.agent.data.b
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import com.namma.agent.data.s
import kotlinx.serialization.json.JsonObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * Phase 21.1: the phone's own controls, as tools. Used by the on-device agent and,
 * through [com.namma.agent.data.PhoneBridge], by the linked desktop/VPS agent.
 *
 * Each asks for its Android permission at first use (saying why) through
 * [UiBridge] (the app's main screen, when it's in front), or opens the right Settings page for the special accesses
 * Android only grants there (Do Not Disturb, usage access), and says so.
 * Anything that changes a phone setting is destructive, so the agent asks first.
 */
class PlatformTools(private val context: Context) {

    fun all(): List<PhoneTool> = listOf(
        PhoneTool("media_control", "Control whatever is playing on the phone (music, podcasts, video): play, pause, play_pause, next, previous, stop.",
            schema("action" to enumOf("What to do", MEDIA_ACTIONS.keys.toList()), required = listOf("action")),
            group = GROUP) { a -> mediaControl(a.s("action")) },
        PhoneTool("set_volume", "Set the phone's volume for one sound: media, ring, notification or alarm. Give percent (0-100), or change up / down / mute / unmute.",
            schema("stream" to enumOf("Which sound (default media)", STREAMS.keys.toList()),
                "percent" to int("0-100"), "change" to enumOf("Relative change instead of percent", listOf("up", "down", "mute", "unmute"))),
            group = GROUP) { a -> setVolume(a.s("stream", "media"), if (a.containsKey("percent")) a.i("percent") else null, a.s("change")) },
        PhoneTool("sound_status", "The phone's sound state: ringer mode (normal / vibrate / silent), Do Not Disturb, and each volume.",
            schema(), readOnly = true, group = GROUP) { soundStatus() },
        PhoneTool("set_do_not_disturb", "Turn Do Not Disturb on or off. mode: priority (calls/messages you starred still come through), alarms (only alarms), total (complete silence).",
            schema("on" to bool("true = on, false = off"), "mode" to enumOf("When on (default priority)", DND_MODES.keys.toList()), required = listOf("on")),
            destructive = true, group = GROUP) { a -> setDnd(a.b("on"), a.s("mode", "priority")) },
        PhoneTool("set_ringer_mode", "Set the ringer to normal, vibrate or silent.",
            schema("mode" to enumOf("Ringer mode", RINGER_MODES.keys.toList()), required = listOf("mode")),
            destructive = true, group = GROUP) { a -> setRinger(a.s("mode")) },
        PhoneTool("find_photos", "Search the phone's photos and screenshots by date, file name or album (it can't see what's in them). Returns id, date, album and name; show one with show_photo.",
            schema("after" to str("On or after this date, YYYY-MM-DD"), "before" to str("Before this date, YYYY-MM-DD"),
                "name_contains" to str("Part of the file name, e.g. Screenshot or IMG_2024"), "album" to str("Album/folder, e.g. Camera, Screenshots, WhatsApp Images"),
                "limit" to int("1-50, default 15")),
            readOnly = true, group = GROUP) { a -> findPhotos(a.s("after"), a.s("before"), a.s("name_contains"), a.s("album"), a.i("limit", 15).coerceIn(1, 50)) },
        PhoneTool("show_photo", "Open one photo from find_photos in the phone's gallery.",
            schema("id" to int("The id from find_photos"), required = listOf("id")), group = GROUP) { a -> showPhoto(a.i("id").toLong()) },
        PhoneTool("storage_breakdown", "How the phone's storage is used: free and total space, and how much photos, videos, audio and downloads take.",
            schema(), readOnly = true, group = GROUP) { storage() },
        PhoneTool("app_usage", "Which apps were used most on this phone, and for how long (screen time), over the last 1-7 days.",
            schema("days" to int("1-7, default 1"), "limit" to int("1-30, default 10")), readOnly = true, group = GROUP) { a ->
            appUsage(a.i("days", 1).coerceIn(1, 7), a.i("limit", 10).coerceIn(1, 30))
        },
        PhoneTool("list_apps", "List the apps installed on the phone that can be opened, optionally only those whose name contains a word.",
            schema("query" to str("Part of the app name (optional)")), readOnly = true, group = GROUP) { a -> listApps(a.s("query")) },
        PhoneTool("open_app", "Open an app on the phone by its name (e.g. YouTube, Swiggy, Settings).",
            schema("name" to str("The app's name as on the home screen"), required = listOf("name")), group = GROUP) { a -> openApp(a.s("name")) },
    )

    // ── sound ────────────────────────────────────────────────────────────────

    private val audio get() = context.getSystemService(AudioManager::class.java)
    private val notifications get() = context.getSystemService(NotificationManager::class.java)

    private fun mediaControl(action: String): String {
        val key = MEDIA_ACTIONS[action] ?: throw ToolError("Unknown action '$action'. Use: ${MEDIA_ACTIONS.keys.joinToString()}.")
        val now = SystemClock.uptimeMillis()
        audio.dispatchMediaKeyEvent(KeyEvent(now, now, KeyEvent.ACTION_DOWN, key, 0))
        audio.dispatchMediaKeyEvent(KeyEvent(now, now, KeyEvent.ACTION_UP, key, 0))
        return when (action) {
            "next" -> "Skipped to the next track."
            "previous" -> "Went back a track."
            else -> "Sent ${action.replace('_', '/')} to what's playing" + if (audio.isMusicActive || action != "play") "." else " (nothing was playing)."
        }
    }

    private fun setVolume(streamName: String, percent: Int?, change: String): String {
        val stream = STREAMS[streamName] ?: throw ToolError("Unknown sound '$streamName'. Use: ${STREAMS.keys.joinToString()}.")
        try {
            when {
                percent != null -> audio.setStreamVolume(stream, volumeIndex(percent, audio.getStreamMaxVolume(stream), audio.getStreamMinVolume(stream)), 0)
                change == "up" -> audio.adjustStreamVolume(stream, AudioManager.ADJUST_RAISE, 0)
                change == "down" -> audio.adjustStreamVolume(stream, AudioManager.ADJUST_LOWER, 0)
                change == "mute" -> audio.adjustStreamVolume(stream, AudioManager.ADJUST_MUTE, 0)
                change == "unmute" -> audio.adjustStreamVolume(stream, AudioManager.ADJUST_UNMUTE, 0)
                else -> throw ToolError("Give percent (0-100) or change (up, down, mute, unmute).")
            }
        } catch (_: SecurityException) {
            throw ToolError("Android won't change the $streamName volume while Do Not Disturb is on unless this app has Do Not Disturb access. Turn DND off first, or allow the access (set_do_not_disturb asks for it).")
        }
        return "${streamName.replaceFirstChar { it.uppercase() }} volume is now ${volumePercent(stream)}%."
    }

    private fun volumePercent(stream: Int): Int {
        val max = audio.getStreamMaxVolume(stream).coerceAtLeast(1)
        return (audio.getStreamVolume(stream) * 100 + max / 2) / max
    }

    private fun soundStatus(): String {
        val ringer = RINGER_MODES.entries.firstOrNull { it.value == audio.ringerMode }?.key ?: "unknown"
        val dnd = when (notifications.currentInterruptionFilter) {
            NotificationManager.INTERRUPTION_FILTER_ALL -> "off"
            NotificationManager.INTERRUPTION_FILTER_PRIORITY -> "on (priority only)"
            NotificationManager.INTERRUPTION_FILTER_ALARMS -> "on (alarms only)"
            NotificationManager.INTERRUPTION_FILTER_NONE -> "on (total silence)"
            else -> "unknown"
        }
        val volumes = STREAMS.entries.joinToString(", ") { (n, s) -> "$n ${volumePercent(s)}%" }
        return "Ringer: $ringer. Do Not Disturb: $dnd. Volumes: $volumes." +
            if (audio.isMusicActive) " Something is playing." else ""
    }

    private fun needDndAccess(): Nothing {
        launchSettings(Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS))
        throw ToolError("Android only lets an app change Do Not Disturb after you allow it. I've opened that page on the phone: turn it on for this app, then ask again.")
    }

    private fun setDnd(on: Boolean, mode: String): String {
        if (!notifications.isNotificationPolicyAccessGranted) needDndAccess()
        val filter = if (on) DND_MODES[mode] ?: throw ToolError("Unknown mode '$mode'. Use: ${DND_MODES.keys.joinToString()}.")
                     else NotificationManager.INTERRUPTION_FILTER_ALL
        notifications.setInterruptionFilter(filter)
        return if (on) "Do Not Disturb is on ($mode)." else "Do Not Disturb is off."
    }

    private fun setRinger(mode: String): String {
        val m = RINGER_MODES[mode] ?: throw ToolError("Unknown mode '$mode'. Use: ${RINGER_MODES.keys.joinToString()}.")
        try { audio.ringerMode = m } catch (_: SecurityException) { needDndAccess() }
        return "The ringer is set to $mode."
    }

    // ── photos and storage ───────────────────────────────────────────────────

    private val imagePerm = photoPermission()

    private suspend fun findPhotos(after: String, before: String, name: String, album: String, limit: Int): String {
        if (!UiBridge.ensure(context, arrayOf(imagePerm), "To search your photos by date, name or album, allow access to photos. Nothing leaves the phone unless you ask to share it."))
            throw ToolError(if (UiBridge.host == null) "Photo access isn't allowed yet. Open the app on the phone and ask again, and it will ask for it."
                            else "Photo access wasn't allowed, so I can't search photos.")
        val zone = ZoneId.systemDefault()
        val (sel, args) = photoSelection(dayStart(after, zone), dayStart(before, zone), name, album)
        val cols = arrayOf(MediaStore.Images.Media._ID, MediaStore.Images.Media.DISPLAY_NAME, MediaStore.Images.Media.DATE_TAKEN,
            MediaStore.Images.Media.DATE_ADDED, MediaStore.Images.Media.BUCKET_DISPLAY_NAME, MediaStore.Images.Media.SIZE)
        val rows = mutableListOf<String>()
        var total = 0
        context.contentResolver.query(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, cols, sel, args,
            "$PHOTO_WHEN DESC")?.use { c ->
            total = c.count
            while (c.moveToNext() && rows.size < limit) {
                val taken = c.getLong(2).takeIf { it > 0 } ?: (c.getLong(3) * 1000)
                val whenText = Instant.ofEpochMilli(taken).atZone(zone).format(DateTimeFormatter.ofPattern("d MMM yyyy HH:mm"))
                rows += "id ${c.getLong(0)} · $whenText · ${c.getString(4) ?: "?"} · ${c.getString(1)} · ${humanBytes(c.getLong(5))}"
            }
        }
        if (rows.isEmpty()) return "No photos match."
        return "$total photo${if (total == 1) "" else "s"} match" + (if (total > rows.size) " (newest ${rows.size} shown)" else "") + ":\n" + rows.joinToString("\n")
    }

    private fun showPhoto(id: Long): String {
        val uri = ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, id)
        try {
            context.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, "image/*")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION))
        } catch (e: Exception) { throw ToolError("Couldn't open that photo (${e.message}).") }
        return "Opened photo $id in the gallery."
    }

    private fun storage(): String {
        val stat = StatFs(Environment.getDataDirectory().path)
        val lines = mutableListOf("Free ${humanBytes(stat.availableBytes)} of ${humanBytes(stat.totalBytes)}.")
        val media = listOf(
            Triple("Photos", MediaStore.Images.Media.EXTERNAL_CONTENT_URI, imagePerm),
            Triple("Videos", MediaStore.Video.Media.EXTERNAL_CONTENT_URI, if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_VIDEO else Manifest.permission.READ_EXTERNAL_STORAGE),
            Triple("Audio", MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_AUDIO else Manifest.permission.READ_EXTERNAL_STORAGE),
        )
        val unseen = mutableListOf<String>()
        for ((label, uri, perm) in media) {
            if (!UiBridge.granted(context, arrayOf(perm))) { unseen += label.lowercase(); continue }
            val (n, bytes) = sumSizes(uri)
            lines += "$label: $n files, ${humanBytes(bytes)}."
        }
        if (Build.VERSION.SDK_INT >= 29) {
            val (n, bytes) = sumSizes(MediaStore.Downloads.EXTERNAL_CONTENT_URI)
            lines += "Downloads this app can see: $n files, ${humanBytes(bytes)}."
        }
        if (unseen.isNotEmpty()) lines += "Not counted (no access yet): ${unseen.joinToString()}. find_photos asks for photo access."
        return lines.joinToString("\n")
    }

    private fun sumSizes(uri: android.net.Uri): Pair<Int, Long> {
        var n = 0; var bytes = 0L
        runCatching {
            context.contentResolver.query(uri, arrayOf(MediaStore.MediaColumns.SIZE), null, null, null)?.use { c ->
                while (c.moveToNext()) { n++; bytes += c.getLong(0) }
            }
        }
        return n to bytes
    }

    // ── apps ─────────────────────────────────────────────────────────────────

    private fun usageAllowed(): Boolean = hasUsageAccess(context)

    private fun appUsage(days: Int, limit: Int): String {
        if (!usageAllowed()) {
            launchSettings(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS))
            throw ToolError("Screen time needs Usage access, which Android only grants in Settings. I've opened that page on the phone: turn it on for this app, then ask again.")
        }
        val usm = context.getSystemService(UsageStatsManager::class.java)
        val end = System.currentTimeMillis()
        val start = LocalDate.now().minusDays((days - 1).toLong()).atStartOfDay(ZoneId.systemDefault()).toInstant().toEpochMilli()
        val pm = context.packageManager
        val usage = usm.queryAndAggregateUsageStats(start, end)
            .mapNotNull { (pkg, s) -> s.totalTimeInForeground.takeIf { it >= 60_000 }?.let { appLabel(pm, pkg) to it } }
        return formatUsage(usage, limit, days)
    }

    private fun appLabel(pm: PackageManager, pkg: String): String =
        runCatching { pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)).toString() }.getOrDefault(pkg)

    private fun launchable(): List<Pair<String, String>> = launchableApps(context)

    private fun listApps(query: String): String {
        val apps = launchable().filter { query.isBlank() || it.first.contains(query, ignoreCase = true) }
        if (apps.isEmpty()) return "No app matches \"$query\"."
        return "${apps.size} app${if (apps.size == 1) "" else "s"}: " + apps.take(80).joinToString(", ") { it.first }
    }

    private fun openApp(name: String): String {
        val pkg = bestAppMatch(name, launchable()) ?: throw ToolError("No app called \"$name\" on this phone. list_apps shows what's installed.")
        val launch = context.packageManager.getLaunchIntentForPackage(pkg.second)
            ?: throw ToolError("${pkg.first} can't be opened directly.")
        try { context.startActivity(launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
        catch (e: Exception) { throw ToolError("Android didn't open ${pkg.first} (${e.message}). The app may need to be on screen to open others.") }
        return "Opened ${pkg.first}."
    }

    private fun launchSettings(i: Intent) {
        runCatching { context.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
    }

    companion object {
        const val GROUP = "platform"

        /** Usage access (screen time) is granted in Settings → Usage access, not by a prompt. */
        fun hasUsageAccess(context: Context): Boolean {
            val ops = context.getSystemService(AppOpsManager::class.java)
            val mode = if (Build.VERSION.SDK_INT >= 29) ops.unsafeCheckOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), context.packageName)
                       else @Suppress("DEPRECATION") ops.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), context.packageName)
            return mode == AppOpsManager.MODE_ALLOWED
        }

        /** Apps on the home screen, as (label, package), sorted by label. */
        fun launchableApps(context: Context): List<Pair<String, String>> {
            val pm = context.packageManager
            val main = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
            return pm.queryIntentActivities(main, 0)
                .map { it.loadLabel(pm).toString() to it.activityInfo.packageName }
                .distinctBy { it.second }
                .sortedBy { it.first.lowercase() }
        }

        fun photoPermission(): String =
            if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_IMAGES else Manifest.permission.READ_EXTERNAL_STORAGE

        val MEDIA_ACTIONS = linkedMapOf(
            "play" to KeyEvent.KEYCODE_MEDIA_PLAY, "pause" to KeyEvent.KEYCODE_MEDIA_PAUSE,
            "play_pause" to KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE, "next" to KeyEvent.KEYCODE_MEDIA_NEXT,
            "previous" to KeyEvent.KEYCODE_MEDIA_PREVIOUS, "stop" to KeyEvent.KEYCODE_MEDIA_STOP,
        )
        val STREAMS = linkedMapOf(
            "media" to AudioManager.STREAM_MUSIC, "ring" to AudioManager.STREAM_RING,
            "notification" to AudioManager.STREAM_NOTIFICATION, "alarm" to AudioManager.STREAM_ALARM,
        )
        val RINGER_MODES = linkedMapOf(
            "normal" to AudioManager.RINGER_MODE_NORMAL, "vibrate" to AudioManager.RINGER_MODE_VIBRATE,
            "silent" to AudioManager.RINGER_MODE_SILENT,
        )
        val DND_MODES = linkedMapOf(
            "priority" to NotificationManager.INTERRUPTION_FILTER_PRIORITY, "alarms" to NotificationManager.INTERRUPTION_FILTER_ALARMS,
            "total" to NotificationManager.INTERRUPTION_FILTER_NONE,
        )

        /** 0-100 % to a stream index, kept within the stream's range. */
        fun volumeIndex(percent: Int, max: Int, min: Int = 0): Int =
            ((percent.coerceIn(0, 100) * max + 50) / 100).coerceIn(min, max)

        /** Local midnight of YYYY-MM-DD as epoch millis, or null for blank. */
        fun dayStart(day: String, zone: ZoneId): Long? {
            if (day.isBlank()) return null
            val d = runCatching { LocalDate.parse(day.trim().take(10)) }.getOrNull()
                ?: runCatching { LocalDateTime.parse(day.trim()).toLocalDate() }.getOrNull()
                ?: throw ToolError("Dates are YYYY-MM-DD, like 2026-12-01.")
            return d.atStartOfDay(zone).toInstant().toEpochMilli()
        }

        /**
         * When a photo was taken, in millis: DATE_TAKEN, or DATE_ADDED for files copied onto the
         * phone without one (they were left out of date searches and sorted last).
         */
        const val PHOTO_WHEN = "COALESCE(${MediaStore.Images.Media.DATE_TAKEN}, ${MediaStore.Images.Media.DATE_ADDED} * 1000)"

        /** MediaStore selection for find_photos. Dates in millis ([PHOTO_WHEN]), text matched case-insensitively. */
        fun photoSelection(afterMs: Long?, beforeMs: Long?, name: String, album: String): Pair<String?, Array<String>?> {
            val parts = mutableListOf<String>(); val args = mutableListOf<String>()
            // Numbers in the SQL itself: a bound "?" is text, and an expression (unlike a bare
            // column) doesn't turn it back into a number, so every comparison failed.
            afterMs?.let { parts += "$PHOTO_WHEN >= $it" }
            beforeMs?.let { parts += "$PHOTO_WHEN < $it" }
            if (name.isNotBlank()) { parts += "${MediaStore.Images.Media.DISPLAY_NAME} LIKE ?"; args += "%${name.trim()}%" }
            if (album.isNotBlank()) { parts += "${MediaStore.Images.Media.BUCKET_DISPLAY_NAME} LIKE ?"; args += "%${album.trim()}%" }
            return if (parts.isEmpty()) null to null else parts.joinToString(" AND ") to args.takeIf { it.isNotEmpty() }?.toTypedArray()
        }

        /** The app the user meant: exact name, then starts-with, then contains (labels to packages). */
        fun bestAppMatch(name: String, apps: List<Pair<String, String>>): Pair<String, String>? {
            val q = name.trim().lowercase()
            if (q.isEmpty()) return null
            return apps.firstOrNull { it.first.lowercase() == q }
                ?: apps.firstOrNull { it.second.lowercase() == q }
                ?: apps.filter { it.first.lowercase().startsWith(q) }.minByOrNull { it.first.length }
                ?: apps.filter { it.first.lowercase().contains(q) }.minByOrNull { it.first.length }
        }

        fun formatUsage(usage: List<Pair<String, Long>>, limit: Int, days: Int): String {
            if (usage.isEmpty()) return "No app was used for a minute or more ${if (days == 1) "today" else "in the last $days days"}."
            val merged = usage.groupBy({ it.first }, { it.second }).mapValues { it.value.sum() }.toList().sortedByDescending { it.second }
            val total = merged.sumOf { it.second }
            val head = "Screen time ${if (days == 1) "today" else "over the last $days days"}: ${duration(total)}."
            return head + "\n" + merged.take(limit).joinToString("\n") { "${it.first}: ${duration(it.second)}" }
        }

        fun duration(ms: Long): String {
            val m = ms / 60_000
            return if (m >= 60) "${m / 60} h ${m % 60} min" else "$m min"
        }

        fun humanBytes(b: Long): String = when {
            b >= 1L shl 30 -> "%.1f GB".format(b / (1L shl 30).toDouble())
            b >= 1L shl 20 -> "%.0f MB".format(b / (1L shl 20).toDouble())
            b >= 1L shl 10 -> "%.0f KB".format(b / 1024.0)
            else -> "$b B"
        }

        private fun schema(vararg props: Pair<String, JsonObject>, required: List<String> = emptyList()): JsonObject =
            jsonOf("type" to "object", "properties" to JsonObject(props.toMap()), "required" to required)
        private fun str(desc: String) = jsonOf("type" to "string", "description" to desc)
        private fun int(desc: String) = jsonOf("type" to "integer", "description" to desc)
        private fun bool(desc: String) = jsonOf("type" to "boolean", "description" to desc)
        private fun enumOf(desc: String, values: List<String>) = jsonOf("type" to "string", "description" to desc, "enum" to values)
    }
}
