package com.namma.agent

import com.namma.agent.data.AutomationRuns
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.obj
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDateTime
import java.time.ZoneId

/** Phase 16.8: the text the phone shows for automation runs (AutomationRuns.kt). */
class AutomationRunsTest {
    private val utc = ZoneId.of("UTC")
    // Sat 12 Dec 2026 10:00 UTC.
    private val now = LocalDateTime.of(2026, 12, 12, 10, 0).atZone(utc).toInstant().toEpochMilli()
    private val nowSec = now / 1000.0
    private fun json(s: String) = JsonCodec.parseToJsonElement(s).obj()

    @Test fun pillsSayPausedNeverRunOrTheStatus() {
        assertEquals("Paused", AutomationRuns.statusLabel("failed", paused = true))
        assertEquals("Never run", AutomationRuns.statusLabel(""))
        assertEquals("Filtered out", AutomationRuns.statusLabel("gated_out"))
        assertEquals("No output", AutomationRuns.statusLabel("no_output"))
        assertEquals("bad", AutomationRuns.statusTone("failed"))
        assertEquals("bad", AutomationRuns.statusTone("succeeded", paused = true))
        assertEquals("good", AutomationRuns.statusTone("succeeded"))
        assertEquals("warn", AutomationRuns.statusTone("missed"))
        assertEquals("muted", AutomationRuns.statusTone("gated_out"))
    }

    @Test fun durations() {
        assertEquals("900 ms", AutomationRuns.duration(900))
        assertEquals("1.3 s", AutomationRuns.duration(1300))
        assertEquals("12 s", AutomationRuns.duration(12400))
        assertEquals("2 min 5 s", AutomationRuns.duration(125_000))
        assertEquals("", AutomationRuns.duration(null))
    }

    @Test fun clockLabelsTheDay() {
        assertEquals("08:00", AutomationRuns.clock(nowSec - 2 * 3600, now, utc))
        assertEquals("yesterday 09:00", AutomationRuns.clock(nowSec - 25 * 3600, now, utc))
        assertEquals("tomorrow 08:00", AutomationRuns.clock(nowSec + 22 * 3600, now, utc))
        assertEquals("Wed 10:00", AutomationRuns.clock(nowSec - 3 * 86400, now, utc))
        assertEquals("1 Dec 10:00", AutomationRuns.clock(nowSec - 11 * 86400, now, utc))
        assertEquals("", AutomationRuns.clock(null, now, utc))
    }

    @Test fun rowRunLine() {
        val row = json("""{"enabled": true, "last_run_at": ${nowSec - 7200}, "last_duration_ms": 12400,
            "next_run_at": ${nowSec + 79200}, "success_rate": 0.7}""")
        assertEquals("last run 08:00 · 12 s · next tomorrow 08:00 · 70% ok", AutomationRuns.runLine(row, now, utc))
        // Off: no next run. Never run: nothing but what's known.
        val off = json("""{"enabled": false, "last_run_at": null, "next_run_at": ${nowSec + 60}, "success_rate": null}""")
        assertEquals("", AutomationRuns.runLine(off, now, utc))
    }

    @Test fun runMetaSummaryAndDelivery() {
        val run = json("""{"id": "r1", "kind": "watcher", "status": "gated_out", "trigger": "event",
            "started_at": ${nowSec - 3600}, "duration_ms": 700, "gate_decision": "ignore",
            "gate_reason": "only a temp file", "summary": "New file: ~tmp.pdf",
            "delivery": [{"channel": "telegram", "ok": true, "error": ""},
                         {"channel": "whatsapp", "ok": false, "error": "not ready"}],
            "tokens_in": 8800, "tokens_out": 540, "cost": 0.0037, "tool_steps": 3}""")
        assertEquals("09:00 · 700 ms · on a change", AutomationRuns.runMeta(run, now, utc))
        assertEquals("Gate: only a temp file", AutomationRuns.runSummary(run))
        assertEquals(listOf("✓ telegram", "✗ whatsapp — not ready"),
            AutomationRuns.deliveries(run).map { AutomationRuns.deliveryText(it) })
        assertEquals("9,340 tokens · $0.0037 · 3 tool steps", AutomationRuns.usageLine(run))
        assertTrue(AutomationRuns.canRetry(run))
        val failed = json("""{"kind": "reminder", "status": "failed", "error": "boom", "summary": "x",
            "started_at": $nowSec, "duration_ms": 10, "trigger": "manual"}""")
        assertEquals("boom", AutomationRuns.runSummary(failed))
        assertEquals("10:00 · 10 ms · run by hand", AutomationRuns.runMeta(failed, now, utc))
        assertFalse(AutomationRuns.canRetry(failed))
        val missed = json("""{"status": "missed", "started_at": $nowSec, "duration_ms": 0}""")
        assertEquals("10:00", AutomationRuns.runMeta(missed, now, utc))
    }

    @Test fun listPathFiltersByKindAndId() {
        assertEquals("/api/automations/runs?limit=25&offset=0&kind=routine&id=1",
            AutomationRuns.listPath("routine", "1", limit = 25))
        assertEquals("/api/automations/runs?limit=50&offset=0", AutomationRuns.listPath("", ""))
    }
}
