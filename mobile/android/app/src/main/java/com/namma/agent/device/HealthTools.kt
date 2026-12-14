package com.namma.agent.device

import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.request.AggregateGroupByPeriodRequest
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import kotlinx.serialization.json.JsonObject
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.Period
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * Phase 21.1: steps and sleep from Health Connect, read-only. Health Connect is built
 * into Android 14+; on older phones it's an app from the Play Store. The data is
 * whatever other apps (Google Fit, Mi Fitness, a watch's app) wrote there: this app
 * writes nothing.
 *
 * On Android 14+ the read permissions are ordinary runtime permissions, so the
 * shared [UiBridge] prompt asks for them; on 13 and older they're granted inside the
 * Health Connect app, which the tool opens.
 */
class HealthTools(private val context: Context) {

    fun all(): List<PhoneTool> = listOf(
        PhoneTool("steps", "Steps walked per day from Health Connect (what the phone, a watch or a fitness app recorded), for today or the last few days.",
            schema("days" to int("1-30, default 1 (today)")), readOnly = true, group = GROUP) { a -> steps(a.i("days", 1).coerceIn(1, 30)) },
        PhoneTool("sleep", "Sleep from Health Connect: when you fell asleep, woke up and how long, for last night or the last few nights. Only there if a watch or sleep app records it.",
            schema("nights" to int("1-14, default 1 (last night)")), readOnly = true, group = GROUP) { a -> sleep(a.i("nights", 1).coerceIn(1, 14)) },
    )

    private suspend fun client(perms: Set<String>, what: String): HealthConnectClient {
        when (HealthConnectClient.getSdkStatus(context)) {
            HealthConnectClient.SDK_AVAILABLE -> Unit
            HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED -> {
                open(Intent(Intent.ACTION_VIEW, android.net.Uri.parse("market://details?id=$PROVIDER&url=healthconnect%3A%2F%2Fonboarding")))
                throw ToolError("Health Connect needs installing or updating first. I've opened it in the Play Store; ask again after.")
            }
            else -> throw ToolError("Health Connect isn't available on this phone, so there are no steps or sleep to read.")
        }
        val client = HealthConnectClient.getOrCreate(context)
        if (client.permissionController.getGrantedPermissions().containsAll(perms)) return client
        if (Build.VERSION.SDK_INT >= 34) {
            val ok = UiBridge.ensure(context, perms.toTypedArray(),
                "To read your $what, allow it in Health Connect. It's only read when you ask, and nothing is written there.")
            if (ok && client.permissionController.getGrantedPermissions().containsAll(perms)) return client
            throw ToolError(if (UiBridge.host == null) "Reading $what isn't allowed yet. Open the app on the phone and ask again, and it will ask for it."
                            else "Reading $what wasn't allowed in Health Connect. Only the owner can allow it: Settings → This phone → Health.")
        }
        open(HealthConnectClient.getHealthConnectManageDataIntent(context))
        throw ToolError("Reading $what needs Health Connect access, which this Android version grants in the Health Connect app. " +
            "I've opened it on the phone: only the owner can allow Namma Agent there. Then ask again.")
    }

    private suspend fun steps(days: Int): String {
        val client = client(setOf(READ_STEPS), "steps")
        val zone = ZoneId.systemDefault()
        val today = LocalDate.now(zone)
        val start = today.minusDays(days - 1L).atStartOfDay()
        val groups = client.aggregateGroupByPeriod(AggregateGroupByPeriodRequest(
            metrics = setOf(StepsRecord.COUNT_TOTAL),
            timeRangeFilter = TimeRangeFilter.between(start, LocalDateTime.now(zone)),
            timeRangeSlicer = Period.ofDays(1),
        ))
        val byDay = groups.associate { it.startTime.toLocalDate() to it.result[StepsRecord.COUNT_TOTAL] }
        return formatSteps((0 until days).map { today.minusDays(it.toLong()) }.map { it to byDay[it] }, today)
    }

    private suspend fun sleep(nights: Int): String {
        val client = client(setOf(READ_SLEEP), "sleep")
        val zone = ZoneId.systemDefault()
        val now = Instant.now()
        val from = LocalDate.now(zone).minusDays(nights.toLong()).atTime(12, 0).atZone(zone).toInstant()
        val records = client.readRecords(ReadRecordsRequest(SleepSessionRecord::class, TimeRangeFilter.between(from, now))).records
        return formatSleep(records.map { it.startTime to it.endTime }, nights, zone, LocalDate.now(zone))
    }

    private fun open(i: Intent) {
        runCatching { context.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
    }

    companion object {
        const val GROUP = "health"
        const val PROVIDER = "com.google.android.apps.healthdata"
        val READ_STEPS: String = HealthPermission.getReadPermission(StepsRecord::class)
        val READ_SLEEP: String = HealthPermission.getReadPermission(SleepSessionRecord::class)
        val PERMISSIONS = setOf(READ_STEPS, READ_SLEEP)

        private val DAY = DateTimeFormatter.ofPattern("EEE d MMM")
        private val HM = DateTimeFormatter.ofPattern("HH:mm")

        /** One line per day, newest first; null = nothing recorded that day. */
        fun formatSteps(days: List<Pair<LocalDate, Long?>>, today: LocalDate): String {
            if (days.all { it.second == null || it.second == 0L })
                return "Health Connect has no steps for ${if (days.size == 1) "today" else "the last ${days.size} days"}. " +
                    "Steps appear there only if an app records them (Google Fit, Mi Fitness, a watch's app) and is allowed to write to Health Connect."
            fun label(d: LocalDate) = when (d) { today -> "Today"; today.minusDays(1) -> "Yesterday"; else -> d.format(DAY) }
            val lines = days.map { (d, n) -> "${label(d)}: ${n?.let { "%,d steps".format(it) } ?: "nothing recorded"}" }
            val known = days.mapNotNull { it.second }.filter { it > 0 }
            val avg = if (days.size > 1 && known.isNotEmpty()) "\nAverage on days with data: ${"%,d".format(known.sum() / known.size)} steps." else ""
            return lines.joinToString("\n") + avg
        }

        /** Sessions grouped by the morning they ended (a nap counts on its own day), newest first. */
        fun formatSleep(sessions: List<Pair<Instant, Instant>>, nights: Int, zone: ZoneId, today: LocalDate): String {
            if (sessions.isEmpty())
                return "Health Connect has no sleep for ${if (nights == 1) "last night" else "the last $nights nights"}. " +
                    "Sleep appears there only if a watch or sleep app records it and is allowed to write to Health Connect."
            val byDay = sessions.sortedBy { it.first }.groupBy { it.second.atZone(zone).toLocalDate() }.toSortedMap(compareByDescending { it })
            return byDay.entries.joinToString("\n") { (day, list) ->
                val total = list.fold(Duration.ZERO) { acc, s -> acc + Duration.between(s.first, s.second) }
                val label = when (day) { today -> "Last night"; today.minusDays(1) -> "Night before"; else -> "Night to ${day.format(DAY)}" }
                val span = "${list.first().first.atZone(zone).format(HM)} → ${list.last().second.atZone(zone).format(HM)}"
                "$label: $span, ${hours(total)}${if (list.size > 1) " (${list.size} sessions)" else ""}"
            }
        }

        fun hours(d: Duration): String = "${d.toHours()}h ${d.toMinutes() % 60}m"

        private fun schema(vararg props: Pair<String, JsonObject>, required: List<String> = emptyList()): JsonObject =
            jsonOf("type" to "object", "properties" to JsonObject(props.toMap()), "required" to required)
        private fun int(desc: String) = jsonOf("type" to "integer", "description" to desc)
    }
}
