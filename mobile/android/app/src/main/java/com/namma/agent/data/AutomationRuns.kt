package com.namma.agent.data

import kotlinx.serialization.json.JsonObject
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * Phase 16.8: automation run history on the phone. Plain text helpers for the
 * status pills, the "last run · next · % ok" line and the run detail, kept free
 * of Compose so unit tests can check them.
 *
 * Rows come from `/api/routines`, `/api/watchers` (with last_status, last_run_at,
 * last_duration_ms, next_run_at, success_rate, runs, paused_reason) and runs from
 * `/api/automations/runs` (one row per run; times are epoch seconds).
 */
object AutomationRuns {
    val STATUS_LABEL = mapOf(
        "succeeded" to "Succeeded", "failed" to "Failed", "no_output" to "No output",
        "gated_out" to "Filtered out", "skipped" to "Skipped", "missed" to "Missed",
        "cancelled" to "Cancelled", "running" to "Running",
    )
    val KIND_LABEL = mapOf(
        "routine" to "Routine", "watcher" to "Watcher", "reminder" to "Reminder",
        "background" to "Background task",
    )
    private val TRIGGER_LABEL = mapOf("manual" to "run by hand", "catch_up" to "catch-up", "event" to "on a change")

    /** The pill a row or run shows: Paused wins, then the last status, else "Never run". */
    fun statusLabel(status: String, paused: Boolean = false): String = when {
        paused -> "Paused"
        status.isBlank() -> "Never run"
        else -> STATUS_LABEL[status] ?: status.replace('_', ' ').replaceFirstChar { it.uppercase() }
    }

    /** The pill's tone: "bad", "good", "warn" or "muted" (the screen maps it to a colour). */
    fun statusTone(status: String, paused: Boolean = false): String = when {
        paused || status == "failed" -> "bad"
        status == "succeeded" -> "good"
        status == "no_output" || status == "missed" || status == "running" -> "warn"
        else -> "muted"
    }

    fun duration(ms: Long?): String {
        if (ms == null || ms < 0) return ""
        if (ms < 1000) return "$ms ms"
        val s = ms / 1000.0
        if (s < 10) return String.format(Locale.US, "%.1f s", s)
        if (s < 60) return "${s.toLong()} s"
        val m = (s / 60).toLong()
        return "$m min ${(s - m * 60).toLong()} s"
    }

    /** "09:20" today, "yesterday 09:20", "tomorrow 08:00", "Sat 09:20" within a week, else "12 Dec 09:20". */
    fun clock(epochSec: Double?, nowMillis: Long = System.currentTimeMillis(), zone: ZoneId = ZoneId.systemDefault()): String {
        if (epochSec == null || epochSec <= 0) return ""
        val t = Instant.ofEpochMilli((epochSec * 1000).toLong()).atZone(zone)
        val today = Instant.ofEpochMilli(nowMillis).atZone(zone).toLocalDate()
        val hm = DateTimeFormatter.ofPattern("HH:mm").format(t)
        val days = java.time.temporal.ChronoUnit.DAYS.between(today, t.toLocalDate())
        return when {
            days == 0L -> hm
            days == -1L -> "yesterday $hm"
            days == 1L -> "tomorrow $hm"
            days in -6L..6L -> DateTimeFormatter.ofPattern("EEE", Locale.US).format(t) + " $hm"
            else -> DateTimeFormatter.ofPattern("d MMM", Locale.US).format(t) + " $hm"
        }
    }

    /** "last run 09:20 · 12 s · next tomorrow 08:00 · 70% ok" for a routine / watcher row. */
    fun runLine(o: JsonObject, nowMillis: Long = System.currentTimeMillis(), zone: ZoneId = ZoneId.systemDefault()): String {
        val parts = mutableListOf<String>()
        val last = o.d("last_run_at")
        if (last != null && last > 0) {
            parts += "last run " + clock(last, nowMillis, zone)
            o.d("last_duration_ms")?.let { parts += duration(it.toLong()) }
        }
        val next = o.d("next_run_at")
        if (next != null && next > 0 && o.b("enabled", true)) parts += "next " + clock(next, nowMillis, zone)
        o.d("success_rate")?.let { parts += "${Math.round(it * 100)}% ok" }
        return parts.filter { it.isNotBlank() }.joinToString(" · ")
    }

    /** "09:20 · 12 s · run by hand" under a run's pill. */
    fun runMeta(run: JsonObject, nowMillis: Long = System.currentTimeMillis(), zone: ZoneId = ZoneId.systemDefault()): String {
        val parts = mutableListOf(clock(run.d("started_at"), nowMillis, zone))
        if (run.s("status") != "missed" && run.s("status") != "running") run.d("duration_ms")?.let { parts += duration(it.toLong()) }
        TRIGGER_LABEL[run.s("trigger")]?.let { parts += it }
        return parts.filter { it.isNotBlank() }.joinToString(" · ")
    }

    /** The one-line reason under a run: its error, else the gate's reason, else its result. */
    fun runSummary(run: JsonObject): String = run.s("error").ifBlank {
        if (run.s("status") == "gated_out" && run.s("gate_reason").isNotBlank()) "Gate: " + run.s("gate_reason")
        else run.s("summary")
    }.trim()

    /** One delivery entry per channel: ("telegram", true, "") / ("whatsapp", false, "not ready"). */
    fun deliveries(run: JsonObject): List<Triple<String, Boolean, String>> =
        run.objs("delivery").map { Triple(it.s("channel"), it.b("ok"), it.s("error")) }

    fun deliveryText(d: Triple<String, Boolean, String>): String =
        if (d.second) "✓ ${d.first}" else "✗ ${d.first}" + (if (d.third.isNotBlank()) " — ${d.third}" else "")

    /** "9,340 tokens · $0.0037 · 3 tool steps" (blank parts left out). */
    fun usageLine(run: JsonObject): String {
        val parts = mutableListOf<String>()
        val tokens = run.l("tokens_in") + run.l("tokens_out")
        if (tokens > 0) parts += String.format(Locale.US, "%,d tokens", tokens)
        run.d("cost")?.takeIf { it > 0 }?.let { parts += String.format(Locale.US, "$%.4f", it) }
        val steps = run.i("tool_steps")
        if (steps > 0) parts += "$steps tool step" + if (steps == 1) "" else "s"
        return parts.joinToString(" · ")
    }

    /** Only routine and watcher runs can be run again from the app (16.6 retry). */
    fun canRetry(run: JsonObject): Boolean = run.s("kind") == "routine" || run.s("kind") == "watcher"

    /** The query for one automation's runs, or every run when kind is blank. */
    fun listPath(kind: String, id: String, limit: Int = 50, offset: Int = 0): String {
        val q = mutableListOf("limit=$limit", "offset=$offset")
        if (kind.isNotBlank()) q += "kind=$kind"
        if (id.isNotBlank()) q += "id=" + java.net.URLEncoder.encode(id, "UTF-8")
        return "/api/automations/runs?" + q.joinToString("&")
    }
}
