package com.namma.agent.device

import android.Manifest
import android.app.PendingIntent
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.BatteryManager
import android.os.Build
import android.os.Environment
import android.os.StatFs
import android.provider.AlarmClock
import android.provider.CalendarContract
import android.provider.MediaStore
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.namma.agent.MainActivity
import com.namma.agent.R
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import com.namma.agent.data.l
import com.namma.agent.data.obj
import com.namma.agent.data.s
import com.namma.agent.work.InboxWorker
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import okhttp3.FormBody
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.net.Inet4Address
import java.net.Inet6Address
import java.net.InetAddress
import java.net.URLDecoder
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.concurrent.TimeUnit

/**
 * One tool the on-device agent can call. Parameters are JSON Schema (the model
 * calls tools natively, like the desktop agent). [destructive] tools ask the
 * user first; [readOnly] tools are the ones a sub-agent may use.
 */
class PhoneTool(
    val name: String,
    val description: String,
    val parameters: JsonObject,
    val destructive: Boolean = false,
    val readOnly: Boolean = false,
    val group: String = "phone",
    val handler: suspend (JsonObject) -> String,
) {
    val spec: ToolSpec get() = ToolSpec(name, description, parameters)
}

class ToolError(message: String) : Exception(message)

/** When a reminder fires, as epoch millis: [inMinutes] from [nowMs], or the local time [at]
 *  (ISO, e.g. 2026-12-01T21:00) in [zone]. */
internal fun reminderDueMillis(inMinutes: Int, at: String, nowMs: Long, zone: ZoneId): Long = when {
    inMinutes > 0 -> nowMs + inMinutes * 60_000L
    at.isNotBlank() -> {
        val due = runCatching { LocalDateTime.parse(at.trim().take(19)).atZone(zone).toInstant().toEpochMilli() }
            .getOrElse { throw ToolError("Couldn't read the time; use ISO like 2026-12-01T09:00.") }
        if (due <= nowMs) throw ToolError("That time has already passed.")
        due
    }
    else -> throw ToolError("Say when: in_minutes or at.")
}

/** When an alarm for [hour]:[minute] next rings: today if that's still ahead, else tomorrow. */
internal fun nextAlarmAt(hour: Int, minute: Int, nowMs: Long, zone: ZoneId): Long {
    val now = java.time.Instant.ofEpochMilli(nowMs).atZone(zone)
    var at = now.withHour(hour).withMinute(minute).withSecond(0).withNano(0)
    if (!at.isAfter(now)) at = at.plusDays(1)
    return at.toInstant().toEpochMilli()
}

/** The clock app's alarm rings in the same minute as the one asked for. */
internal fun alarmMatches(trigger: Long, target: Long) = kotlin.math.abs(trigger - target) < 60_000L

/** How far before the alarm a clock app may register its "alarm coming up" notice as the phone's next
 *  alarm. Xiaomi's clock does this an hour ahead (seen on the owner's Redmi: 11:00 for a 12:00 alarm). */
internal const val ALARM_HEADS_UP_MS = 2 * 60 * 60_000L

/** The phone's next alarm shows the requested one: the same minute, or it changed after the request to a
 *  time shortly before it (the clock app's heads-up for that alarm). */
internal fun alarmConfirmed(target: Long, before: Long?, next: Long?): Boolean = next != null &&
    (alarmMatches(next, target) || (next != before && next in (target - ALARM_HEADS_UP_MS)..target))

/** What set_alarm tells the model, from the phone's next alarm before ([before]) and after ([next]) the request. */
internal fun alarmVerdict(hour: Int, minute: Int, target: Long, before: Long?, next: Long?, zone: ZoneId): String {
    val hm = "%02d:%02d".format(hour, minute)
    val day = java.time.Instant.ofEpochMilli(target).atZone(zone).format(DateTimeFormatter.ofPattern("EEE d MMM"))
    return when {
        alarmConfirmed(target, before, next) -> "Alarm set for $hm ($day). The phone's clock confirms it."
        next != null && next < target -> "Asked the clock app to set an alarm for $hm. It can't be confirmed from here because an earlier " +
            "alarm (${java.time.Instant.ofEpochMilli(next).atZone(zone).format(DateTimeFormatter.ofPattern("EEE HH:mm"))}) rings first; " +
            "tell the user to check the clock app."
        else -> "NOT CONFIRMED: the clock app did not set an alarm for $hm on its own (it may have opened its screen instead). " +
            "Tell the user the alarm is not set unless they tap Save in the clock app."
    }
}

/** The confirmation shows the due time itself. It used to rebuild it as "now + delay in whole
 *  seconds", which printed 9 PM as 20:59 (seen recording the 2.4 launch demo). */
internal fun reminderLabel(dueMs: Long, zone: ZoneId): String =
    java.time.Instant.ofEpochMilli(dueMs).atZone(zone).format(DateTimeFormatter.ofPattern("EEE d MMM, HH:mm"))

private fun schema(vararg props: Pair<String, JsonObject>, required: List<String> = emptyList()): JsonObject =
    jsonOf("type" to "object", "properties" to JsonObject(props.toMap()), "required" to required)

private fun str(desc: String) = jsonOf("type" to "string", "description" to desc)
private fun int(desc: String) = jsonOf("type" to "integer", "description" to desc)
private fun bool(desc: String) = jsonOf("type" to "boolean", "description" to desc)

/**
 * The phone's toolset. It is NOT the desktop's: there is no shell and no access
 * to the whole file system. Instead the agent works the way a phone app can —
 * files in its own private workspace, Android intents that open the right app
 * with the details filled in (the user taps Send/Save there), notifications and
 * reminders, the web, and its own memory.
 */
class PhoneTools(private val context: Context, private val db: DeviceDb, private val http: OkHttpClient = WEB_HTTP) {

    val workspace: File = File(context.filesDir, "workspace").apply { mkdirs() }

    /** Called by `update_todos`; the agent turns it into a `todo_updated` event. */
    var onTodos: ((List<JsonObject>, String) -> Unit)? = null

    fun all(): List<PhoneTool> = listOf(
        // ── about the phone ──
        PhoneTool("device_info", "Facts about this phone: model, Android version, battery, network, free storage, language and time zone.",
            schema(), readOnly = true, group = "device") { deviceInfo() },
        PhoneTool("current_time", "The current local date, time, weekday and time zone on this phone.",
            schema(), readOnly = true, group = "device") {
            val now = ZonedDateTime.now()
            "${now.format(DateTimeFormatter.ofPattern("EEEE d MMMM yyyy, HH:mm"))} (${now.zone.id}, UTC${now.offset})"
        },
        // ── web ──
        PhoneTool("web_search", "Search the web. Returns titles, links and snippets.",
            schema("query" to str("What to search for"), "max_results" to int("1-10, default 6"), required = listOf("query")),
            readOnly = true, group = "web") { a -> webSearch(a.s("query"), a.i("max_results", 6).coerceIn(1, 10)) },
        PhoneTool("web_fetch", "Read a web page (or text/JSON URL) and return its main text.",
            schema("url" to str("http(s) URL"), "max_chars" to int("Default 6000"), required = listOf("url")),
            readOnly = true, group = "web") { a -> webFetch(a.s("url"), a.i("max_chars", 6000).coerceIn(500, 20000)) },
        // ── files (the agent's private workspace on this phone) ──
        PhoneTool("list_files", "List files in the agent's workspace on this phone (its private folder; attachments land in uploads/).",
            schema("path" to str("Folder inside the workspace, default '.'")), readOnly = true, group = "files") { a -> listFiles(a.s("path", ".")) },
        PhoneTool("read_file", "Read a text file from the workspace (attachments are under uploads/).",
            schema("path" to str("Path inside the workspace"), "max_chars" to int("Default 20000"), required = listOf("path")),
            readOnly = true, group = "files") { a -> readFile(a.s("path"), a.i("max_chars", 20000).coerceIn(200, 100000)) },
        PhoneTool("write_file", "Create or overwrite a text file in the workspace (notes, drafts, lists, code).",
            schema("path" to str("Path inside the workspace"), "content" to str("The full text"), "append" to bool("Add to the end instead of replacing"),
                required = listOf("path", "content")), group = "files") { a -> writeFile(a.s("path"), a.s("content"), a.b("append")) },
        PhoneTool("delete_file", "Delete a file from the workspace.", schema("path" to str("Path inside the workspace"), required = listOf("path")),
            destructive = true, group = "files") { a -> deleteFile(a.s("path")) },
        PhoneTool("save_to_downloads", "Copy a workspace file into the phone's shared Downloads folder so other apps can open it.",
            schema("path" to str("Path inside the workspace"), required = listOf("path")), destructive = true, group = "files") { a -> saveToDownloads(a.s("path")) },
        // ── apps (intents: the user confirms in the app that opens) ──
        PhoneTool("open_url", "Open a link in the phone's browser or the app that handles it.",
            schema("url" to str("http(s) URL"), required = listOf("url")), group = "apps") { a ->
            val u = a.s("url"); if (!u.startsWith("http://") && !u.startsWith("https://")) throw ToolError("Only http(s) links can be opened.")
            launch(Intent(Intent.ACTION_VIEW, Uri.parse(u)), "open links"); "Opened $u."
        },
        PhoneTool("compose_email", "Open the email app with a drafted message. The user reviews and taps Send.",
            schema("to" to str("Recipient address(es), comma-separated"), "subject" to str("Subject"), "body" to str("Message text"), required = listOf("body")),
            group = "apps") { a ->
            val i = Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:")).putExtra(Intent.EXTRA_SUBJECT, a.s("subject")).putExtra(Intent.EXTRA_TEXT, a.s("body"))
            a.s("to").split(',').map { it.trim() }.filter { it.isNotEmpty() }.takeIf { it.isNotEmpty() }?.let { i.putExtra(Intent.EXTRA_EMAIL, it.toTypedArray()) }
            launch(i, "send email"); "The email app is open with the draft — the user taps Send to send it."
        },
        PhoneTool("compose_sms", "Open the messaging app with a drafted text message. The user reviews and taps Send.",
            schema("to" to str("Phone number"), "body" to str("Message text"), required = listOf("body")), group = "apps") { a ->
            launch(Intent(Intent.ACTION_SENDTO, Uri.parse("smsto:" + Uri.encode(a.s("to")))).putExtra("sms_body", a.s("body")), "send text messages")
            "The messaging app is open with the draft — the user taps Send."
        },
        PhoneTool("dial_number", "Open the phone dialer with a number filled in (the user taps Call).",
            schema("number" to str("Phone number"), required = listOf("number")), group = "apps") { a ->
            launch(Intent(Intent.ACTION_DIAL, Uri.parse("tel:" + Uri.encode(a.s("number")))), "make calls"); "The dialer is open with ${a.s("number")}."
        },
        PhoneTool("add_calendar_event", "Open the calendar with a new event filled in (the user taps Save).",
            schema("title" to str("Event title"), "start" to str("Local start, ISO like 2026-12-01T15:30"), "end" to str("Local end (optional)"),
                "location" to str("Where (optional)"), "description" to str("Notes (optional)"), "all_day" to bool("All-day event"),
                required = listOf("title", "start")), group = "apps") { a -> calendarEvent(a) },
        PhoneTool("set_alarm", "Set an alarm in the phone's clock app directly, with no tap needed. The result says whether " +
            "the phone confirmed the alarm; repeat that exactly and never claim more.",
            schema("hour" to int("0-23"), "minute" to int("0-59"), "label" to str("Alarm label"), required = listOf("hour", "minute")), group = "apps") { a ->
            setAlarm(a.i("hour").coerceIn(0, 23), a.i("minute").coerceIn(0, 59), a.s("label"))
        },
        PhoneTool("set_timer", "Start a countdown timer in the phone's clock app.",
            schema("seconds" to int("Length in seconds"), "label" to str("Timer label"), required = listOf("seconds")), group = "apps") { a ->
            launch(Intent(AlarmClock.ACTION_SET_TIMER).putExtra(AlarmClock.EXTRA_LENGTH, a.i("seconds").coerceIn(1, 86400))
                .putExtra(AlarmClock.EXTRA_MESSAGE, a.s("label")).putExtra(AlarmClock.EXTRA_SKIP_UI, true), "set timers")
            "Timer started for ${a.i("seconds")} seconds."
        },
        PhoneTool("open_map", "Show a place or search on the map app (or start directions).",
            schema("query" to str("Place or address"), "directions" to bool("Start navigation to it"), required = listOf("query")), group = "apps") { a ->
            val q = Uri.encode(a.s("query"))
            val uri = if (a.b("directions")) "google.navigation:q=$q" else "geo:0,0?q=$q"
            try { launch(Intent(Intent.ACTION_VIEW, Uri.parse(uri)), "show maps") }
            catch (_: ToolError) { launch(Intent(Intent.ACTION_VIEW, Uri.parse("https://www.google.com/maps/search/?api=1&query=$q")), "show maps") }
            "The map is open on ${a.s("query")}."
        },
        PhoneTool("share_text", "Open the share sheet with some text (to send it with any app).",
            schema("text" to str("What to share"), required = listOf("text")), group = "apps") { a ->
            val send = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, a.s("text"))
            launch(Intent.createChooser(send, "Share"), "share"); "The share sheet is open."
        },
        PhoneTool("copy_to_clipboard", "Copy text to the clipboard.", schema("text" to str("Text to copy"), required = listOf("text")), group = "apps") { a ->
            withContext(Dispatchers.Main) {
                context.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("text", a.s("text")))
            }
            "Copied to the clipboard."
        },
        PhoneTool("read_clipboard", "Read the text currently on the clipboard (asks the user first).", schema(),
            destructive = true, group = "apps") {
            withContext(Dispatchers.Main) {
                context.getSystemService(ClipboardManager::class.java)?.primaryClip?.takeIf { it.itemCount > 0 }
                    ?.getItemAt(0)?.coerceToText(context)?.toString()?.take(10000)
            } ?: "(the clipboard is empty)"
        },
        // ── notifications & reminders ──
        PhoneTool("notify", "Show a notification on this phone now.",
            schema("title" to str("Title"), "body" to str("Text"), required = listOf("body")), group = "reminders") { a ->
            if (!notifyNow(context, a.s("title").ifBlank { "Reminder" }, a.s("body"), db = db))
                "Notifications are turned off for this app, so nothing popped up; it's in the app's inbox (the bell on Chats)."
            else "Notification shown."
        },
        // schedule_reminder, list_reminders and cancel_reminder are in Automations (25.3: exact alarms, kept in DeviceDb).
        // ── memory ──
        PhoneTool("remember", "Save a lasting fact about the user or their preferences (e.g. 'Prefers vegetarian food').",
            schema("fact" to str("One short, self-contained fact"), required = listOf("fact")), group = "memory") { a ->
            val f = a.s("fact").trim(); if (f.isEmpty()) throw ToolError("Nothing to remember.")
            "Remembered (#${db.addFact(f)})."
        },
        PhoneTool("recall", "Search what you've remembered about the user.",
            schema("query" to str("Words to look for; empty lists recent facts")), readOnly = true, group = "memory") { a ->
            val hits = db.facts(a.s("query"), 20)
            if (hits.isEmpty()) "Nothing remembered about that." else hits.joinToString("\n") { "#${it.l("id")}: ${it.s("content")}" }
        },
        PhoneTool("forget", "Delete a remembered fact by its number.", schema("id" to int("The fact's number from recall"), required = listOf("id")),
            destructive = true, group = "memory") { a -> if (db.deleteFact(a.l("id"))) "Forgotten." else throw ToolError("No fact #${a.l("id")}.") },
        // ── planning ──
        PhoneTool("update_todos", "Show (and update) a short plan for a multi-step task. Send the whole list each time.",
            schema("todos" to jsonOf("type" to "array", "items" to jsonOf("type" to "object", "properties" to jsonOf(
                "content" to str("Step"), "status" to jsonOf("type" to "string", "enum" to listOf("pending", "in_progress", "completed"))),
                "required" to listOf("content", "status"))), required = listOf("todos")), readOnly = true, group = "planning") { a ->
            val todos = a.a("todos").mapNotNull { it as? JsonObject }
            onTodos?.invoke(todos, "")
            "Plan updated (${todos.count { it.s("status") == "completed" }}/${todos.size} done)."
        },
    )

    // ── implementations ─────────────────────────────────────────────────────

    /** How long set_alarm waits for the clock app to register the alarm (tests shorten it). */
    internal var alarmConfirmMs = 4000L

    /**
     * Asks the clock app to create the alarm without showing its screen (`EXTRA_SKIP_UI`), then
     * reads Android's next alarm (`AlarmManager.nextAlarmClock`) to see whether it really exists.
     * It used to open the clock app and answer "Alarm set" whether or not the user tapped Save.
     */
    private suspend fun setAlarm(hour: Int, minute: Int, label: String): String {
        val am = context.getSystemService(android.app.AlarmManager::class.java)
        val before = am?.nextAlarmClock?.triggerTime
        launch(Intent(AlarmClock.ACTION_SET_ALARM).putExtra(AlarmClock.EXTRA_HOUR, hour).putExtra(AlarmClock.EXTRA_MINUTES, minute)
            .putExtra(AlarmClock.EXTRA_MESSAGE, label).putExtra(AlarmClock.EXTRA_SKIP_UI, true), "set alarms")
        val zone = ZoneId.systemDefault()
        val target = nextAlarmAt(hour, minute, System.currentTimeMillis(), zone)
        var next: Long? = null
        val deadline = System.currentTimeMillis() + alarmConfirmMs
        while (true) {
            next = am?.nextAlarmClock?.triggerTime
            if (alarmConfirmed(target, before, next) || System.currentTimeMillis() >= deadline) break
            kotlinx.coroutines.delay(250)
        }
        return alarmVerdict(hour, minute, target, before, next, zone)
    }

    private fun launch(intent: Intent, what: String) {
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        try { context.startActivity(intent) } catch (_: ActivityNotFoundException) {
            throw ToolError("No app on this phone can $what.")
        } catch (e: SecurityException) {
            throw ToolError("Android didn't allow that (${e.message}).")
        }
    }

    private fun deviceInfo(): String {
        val bm = context.getSystemService(BatteryManager::class.java)
        val level = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) ?: -1
        val charging = bm?.isCharging == true
        val cm = context.getSystemService(ConnectivityManager::class.java)
        val caps = cm?.getNetworkCapabilities(cm.activeNetwork)
        val net = when {
            caps == null -> "offline"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "Wi-Fi"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "mobile data"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "ethernet"
            else -> "connected"
        }
        val stat = StatFs(context.filesDir.absolutePath)
        val freeGb = stat.availableBytes / 1e9
        return listOf(
            "Phone: ${Build.MANUFACTURER} ${Build.MODEL}",
            "Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})",
            "Battery: ${if (level >= 0) "$level%" else "unknown"}${if (charging) ", charging" else ""}",
            "Network: $net",
            "Free storage: %.1f GB".format(freeGb),
            "Language: ${java.util.Locale.getDefault().toLanguageTag()}, time zone: ${ZoneId.systemDefault().id}",
        ).joinToString("\n")
    }

    /** A path inside the workspace; anything that escapes it is refused. */
    fun resolve(path: String): File {
        val clean = path.trim().removePrefix("/").ifBlank { "." }
        val f = File(workspace, clean).canonicalFile
        if (!f.path.startsWith(workspace.canonicalPath)) throw ToolError("That path is outside the agent's workspace.")
        return f
    }

    private fun listFiles(path: String): String {
        val dir = resolve(path)
        if (!dir.exists()) throw ToolError("No such folder: $path")
        if (!dir.isDirectory) throw ToolError("$path is a file.")
        val items = dir.listFiles()?.sortedWith(compareBy({ !it.isDirectory }, { it.name })).orEmpty()
        if (items.isEmpty()) return "(empty)"
        return items.take(300).joinToString("\n") { if (it.isDirectory) "${it.name}/" else "${it.name}  (${it.length()} bytes)" }
    }

    private fun readFile(path: String, max: Int): String {
        val f = resolve(path)
        if (!f.isFile) throw ToolError("No such file: $path")
        val bytes = f.readBytes()
        val sample = bytes.take(4000)
        if (sample.count { it == 0.toByte() } > 0) return "$path is a binary file (${bytes.size} bytes) — it can't be read as text here."
        val text = String(bytes, Charsets.UTF_8)
        return if (text.length > max) text.take(max) + "\n…[${text.length - max} more characters]" else text
    }

    private fun writeFile(path: String, content: String, append: Boolean): String {
        val f = resolve(path)
        if (f == workspace.canonicalFile || f.isDirectory) throw ToolError("Give a file name.")
        f.parentFile?.mkdirs()
        if (append) f.appendText(content) else f.writeText(content)
        return "${if (append) "Appended to" else "Saved"} ${f.relativeTo(workspace.canonicalFile).path} (${f.length()} bytes)."
    }

    private fun deleteFile(path: String): String {
        val f = resolve(path)
        if (f == workspace.canonicalFile) throw ToolError("The workspace itself can't be deleted.")
        if (!f.exists()) throw ToolError("No such file: $path")
        if (f.isDirectory) f.deleteRecursively() else f.delete()
        return "Deleted $path."
    }

    private fun saveToDownloads(path: String): String {
        val f = resolve(path)
        if (!f.isFile) throw ToolError("No such file: $path")
        if (Build.VERSION.SDK_INT < 29) throw ToolError("Saving to Downloads needs Android 10 or newer.")
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, f.name)
            put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
        }
        val uri = context.contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: throw ToolError("Android refused to create the file.")
        context.contentResolver.openOutputStream(uri)?.use { out -> f.inputStream().use { it.copyTo(out) } }
        return "Saved ${f.name} to Downloads."
    }

    private fun calendarEvent(a: JsonObject): String {
        val zone = ZoneId.systemDefault()
        fun parse(s: String): Long? = runCatching { LocalDateTime.parse(s.trim().take(19)).atZone(zone).toInstant().toEpochMilli() }.getOrNull()
            ?: runCatching { java.time.LocalDate.parse(s.trim().take(10)).atStartOfDay(zone).toInstant().toEpochMilli() }.getOrNull()
        val start = parse(a.s("start")) ?: throw ToolError("Couldn't read the start time; use ISO like 2026-12-01T15:30.")
        val end = parse(a.s("end")) ?: (start + 60 * 60 * 1000)
        val i = Intent(Intent.ACTION_INSERT).setData(CalendarContract.Events.CONTENT_URI)
            .putExtra(CalendarContract.Events.TITLE, a.s("title"))
            .putExtra(CalendarContract.EXTRA_EVENT_BEGIN_TIME, start).putExtra(CalendarContract.EXTRA_EVENT_END_TIME, end)
            .putExtra(CalendarContract.EXTRA_EVENT_ALL_DAY, a.b("all_day"))
        if (a.s("location").isNotBlank()) i.putExtra(CalendarContract.Events.EVENT_LOCATION, a.s("location"))
        if (a.s("description").isNotBlank()) i.putExtra(CalendarContract.Events.DESCRIPTION, a.s("description"))
        launch(i, "add calendar events")
        return "The calendar is open with \"${a.s("title")}\" filled in — the user taps Save."
    }

    // ── web ─────────────────────────────────────────────────────────────────

    private suspend fun webSearch(query: String, max: Int): String = withContext(Dispatchers.IO) {
        if (query.isBlank()) throw ToolError("Give a search query.")
        val req = Request.Builder().url("https://html.duckduckgo.com/html/").header("User-Agent", UA)
            .post(FormBody.Builder().add("q", query).build()).build()
        val html = http.newCall(req).execute().use { r ->
            if (!r.isSuccessful) throw ToolError("The search service answered HTTP ${r.code}.")
            r.body?.string().orEmpty()
        }
        val results = parseDuckDuckGo(html).take(max)
        if (results.isEmpty()) "No results for \"$query\"."
        else results.mapIndexed { i, (title, url, snip) -> "${i + 1}. $title\n   $url\n   $snip" }.joinToString("\n")
    }

    private suspend fun webFetch(url: String, max: Int): String = withContext(Dispatchers.IO) {
        val u = url.trim()
        if (!u.startsWith("http://") && !u.startsWith("https://")) throw ToolError("Only http(s) URLs can be read.")
        val host = Uri.parse(u).host ?: throw ToolError("That URL has no host.")
        // The model can be steered by page text: never let it reach this phone or the home network.
        val addrs = runCatching { InetAddress.getAllByName(host).toList() }.getOrElse { throw ToolError("Couldn't find $host.") }
        if (addrs.any { isPrivate(it) }) throw ToolError("Pages on this phone or the local network can't be read.")
        val req = Request.Builder().url(u).header("User-Agent", UA).header("Accept", "text/html,text/plain,application/json;q=0.9,*/*;q=0.5").get().build()
        http.newCall(req).execute().use { r ->
            if (!r.isSuccessful) throw ToolError("The page answered HTTP ${r.code}.")
            val type = r.header("Content-Type").orEmpty()
            val raw = r.body?.source()?.let { src -> src.request(MAX_PAGE); src.buffer.readUtf8(minOf(src.buffer.size, MAX_PAGE)) }.orEmpty()
            val text = if (type.contains("html") || raw.trimStart().startsWith("<")) htmlToText(raw) else raw
            if (text.length > max) text.take(max) + "\n…[truncated]" else text.ifBlank { "(the page had no readable text)" }
        }
    }

    companion object {
        private const val UA = "Mozilla/5.0 (Linux; Android) NammaAgent"
        private const val MAX_PAGE = 2_000_000L
        val WEB_HTTP: OkHttpClient = OkHttpClient.Builder().connectTimeout(15, TimeUnit.SECONDS).readTimeout(30, TimeUnit.SECONDS)
            .followRedirects(true).build()

        fun isPrivate(a: InetAddress): Boolean = a.isLoopbackAddress || a.isSiteLocalAddress || a.isLinkLocalAddress ||
            a.isAnyLocalAddress || a.isMulticastAddress ||
            (a is Inet4Address && (a.address[0].toInt() and 0xff) == 100 && (a.address[1].toInt() and 0xc0) == 64) ||   // CGNAT 100.64/10
            (a is Inet6Address && (a.address[0].toInt() and 0xfe) == 0xfc)                                            // fc00::/7

        /** Visible text of a page: scripts/styles dropped, block tags as line breaks, entities decoded. */
        fun htmlToText(html: String): String {
            // News and blog pages wrap the story in <article>/<main>; menus, headers and
            // footers otherwise bury it (seen live: a page came back as its nav bar).
            val main = Regex("(?is)<article[^>]*>(.*?)</article>").findAll(html).map { it.groupValues[1] }.maxByOrNull { it.length }
                ?: Regex("(?is)<main[^>]*>(.*?)</main>").find(html)?.groupValues?.get(1)
            val body = if (main != null && main.length > 500) main else html
            var s = body.replace(Regex("(?is)<(script|style|noscript|svg|head|nav|header|footer|aside|form|button|select|iframe)[^>]*>.*?</\\1>"), " ")
            s = s.replace(Regex("(?i)<(br|/p|/div|/li|/h[1-6]|/tr|/section|/article)[^>]*>"), "\n")
            s = s.replace(Regex("(?s)<[^>]+>"), " ")
            s = decodeEntities(s)
            return s.lines().map { it.replace(Regex("[ \\t\\u00a0]+"), " ").trim() }.filter { it.isNotEmpty() }.joinToString("\n")
        }

        fun decodeEntities(s: String): String = s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            .replace("&quot;", "\"").replace("&#39;", "'").replace("&#x27;", "'")
            .replace(Regex("&#(\\d+);")) { m -> m.groupValues[1].toIntOrNull()?.let { String(Character.toChars(it)) } ?: m.value }

        /** (title, url, snippet) from DuckDuckGo's HTML results page. */
        fun parseDuckDuckGo(html: String): List<Triple<String, String, String>> {
            val links = Regex("""(?s)<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>""").findAll(html).toList()
            val snippets = Regex("""(?s)<a[^>]*class="result__snippet"[^>]*>(.*?)</a>""").findAll(html).map { it.groupValues[1] }.toList()
            return links.mapIndexed { i, m ->
                var href = decodeEntities(m.groupValues[1])
                Regex("[?&]uddg=([^&]+)").find(href)?.let { href = URLDecoder.decode(it.groupValues[1], "UTF-8") }
                if (href.startsWith("//")) href = "https:$href"
                Triple(htmlToText(m.groupValues[2]), href, htmlToText(snippets.getOrElse(i) { "" }))
            }.filter { it.second.startsWith("http") && !it.second.contains("duckduckgo.com/y.js") }
        }

        /**
         * Show a notification, and keep it in the on-device inbox ([db]; Phase 25.0) so the
         * bell on Chats lists it even after it's swiped away — or when notifications are off.
         */
        fun notifyNow(context: Context, title: String, body: String, id: Int = (System.currentTimeMillis() % 100000).toInt(),
                      db: DeviceDb? = null, kind: String = "message"): Boolean {
            db?.let { runCatching { it.addInbox(title, body, kind) } }
            if (Build.VERSION.SDK_INT >= 33 &&
                ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return false
            val open = PendingIntent.getActivity(context, 0, Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            val n = NotificationCompat.Builder(context, InboxWorker.CHANNEL)
                .setSmallIcon(R.drawable.ic_stat_namma).setContentTitle(title).setContentText(body.take(200))
                .setStyle(NotificationCompat.BigTextStyle().bigText(body.take(1500))).setContentIntent(open).setAutoCancel(true).build()
            NotificationManagerCompat.from(context).notify(id, n)
            return true
        }
    }
}

/** Fires a reminder set before Phase 25.3 (WorkManager delay); new ones use [Automations] alarms. */
class ReminderWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val db = (applicationContext as? com.namma.agent.NammaApplication)?.state?.device?.db
        PhoneTools.notifyNow(applicationContext, "Reminder", inputData.getString("text").orEmpty(), db = db, kind = "reminder")
        return Result.success()
    }
}
