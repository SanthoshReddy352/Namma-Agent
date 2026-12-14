package com.namma.agent

import androidx.test.core.app.ApplicationProvider
import com.namma.agent.data.ApiException
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.jsonOf
import com.namma.agent.data.l
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.device.AutoSchedule
import com.namma.agent.device.DeviceAgent
import com.namma.agent.device.DeviceApi
import com.namma.agent.device.Sealer
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.util.Collections

private object AutoSealer : Sealer {
    override fun seal(plain: String) = "s:$plain"
    override fun open(sealed: String) = sealed.removePrefix("s:")
}

/**
 * Phase 25.3: reminders, routines, watchers and run history on the phone. The schedule,
 * gate and run-record cases are ported from `test_routines.py`, `test_watchers.py` and
 * `test_automation_runs.py`; the rest drive the engine against a mock model.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class Phase25AutomationsTest {
    private val utc = ZoneOffset.UTC
    private fun ts(s: String) = LocalDateTime.parse(s).toEpochSecond(utc).toDouble()
    private fun sched(vararg p: Pair<String, Any?>) = jsonOf(*p)

    // ── schedules (pure) ────────────────────────────────────────────────────

    @Test fun nextOccurrenceForEachKind() {
        val mon10 = ts("2026-12-14T10:00:00")    // a Monday
        // the Routines screen shows these words, not the schedule's JSON (found on the phone)
        assertEquals("every 15 min", AutoSchedule.describe(sched("kind" to "interval", "every_minutes" to 15)))
        assertEquals("daily 08:00", AutoSchedule.describe(sched("kind" to "daily", "at" to "08:00")))
        assertEquals("Wed 18:30", AutoSchedule.describe(sched("kind" to "weekly", "weekday" to 2, "at" to "18:30")))
        assertEquals(mon10 + 90 * 60, AutoSchedule.next(sched("kind" to "interval", "every_minutes" to 90), mon10, utc))
        assertEquals(ts("2026-12-15T08:00:00"), AutoSchedule.next(sched("kind" to "daily", "at" to "08:00"), mon10, utc))
        assertEquals(ts("2026-12-14T18:30:00"), AutoSchedule.next(sched("kind" to "daily", "at" to "18:30"), mon10, utc))
        // Exactly at the time → the next day (strictly after).
        assertEquals(ts("2026-12-15T10:00:00"), AutoSchedule.next(sched("kind" to "daily", "at" to "10:00"), mon10, utc))
        assertEquals(ts("2026-12-18T09:00:00"), AutoSchedule.next(sched("kind" to "weekly", "weekday" to 4, "at" to "09:00"), mon10, utc))
        assertEquals(ts("2026-12-21T09:00:00"), AutoSchedule.next(sched("kind" to "weekly", "weekday" to 0, "at" to "09:00"), mon10, utc))
        for (bad in listOf(sched("kind" to "daily", "at" to "25:00"), sched("kind" to "weekly", "weekday" to 9, "at" to "09:00"),
            sched("kind" to "interval", "every_minutes" to 0), sched("kind" to "hourly"), sched()))
            assertNull(bad.toString(), AutoSchedule.next(bad, mon10, utc))
    }

    @Test fun missedOccurrencesAndDueRoutines() {
        val daily = sched("kind" to "daily", "at" to "08:00")
        val missed = AutoSchedule.missed(daily, ts("2026-12-10T09:00:00"), ts("2026-12-14T10:00:00"), zone = utc)
        assertEquals(listOf("11", "12", "13", "14").map { ts("2026-12-${it}T08:00:00") }, missed)
        val now = ts("2026-12-14T10:00:00")
        val items = listOf(
            jsonOf("id" to 1, "schedule" to daily, "created_at" to ts("2026-12-13T09:00:00")),          // due (08:00 today passed)
            jsonOf("id" to 2, "schedule" to daily, "last_run_ts" to ts("2026-12-14T08:00:05")),          // ran today
            jsonOf("id" to 3, "schedule" to daily, "created_at" to ts("2026-12-13T09:00:00"), "enabled" to false),
        )
        assertEquals(listOf(1L), AutoSchedule.dueRoutines(items, now, utc).map { it.l("id") })
    }

    @Test fun watcherCadenceHasThePhonesFloorAndTriggersAreValidated() {
        assertEquals(15 * 60.0, AutoSchedule.checkIntervalSeconds(jsonOf("trigger" to jsonOf("type" to "email"))), 0.0)
        assertEquals(30 * 60.0, AutoSchedule.checkIntervalSeconds(jsonOf("trigger" to jsonOf("type" to "web"))), 0.0)
        assertEquals(60 * 60.0, AutoSchedule.checkIntervalSeconds(jsonOf("trigger" to jsonOf("type" to "email"), "check_every_minutes" to 60)), 0.0)
        assertEquals("", AutoSchedule.validateTrigger(jsonOf("type" to "web", "url" to "https://x.org")))
        assertTrue(AutoSchedule.validateTrigger(jsonOf("type" to "web", "url" to "x.org")).contains("http"))
        assertTrue(AutoSchedule.validateTrigger(jsonOf("type" to "file")).contains("path"))
        assertTrue(AutoSchedule.validateTrigger(jsonOf("type" to "sms")).contains("one of"))
        val now = 10_000.0
        val due = AutoSchedule.dueWatchers(listOf(
            jsonOf("id" to 1, "trigger" to jsonOf("type" to "email")),                                // first check
            jsonOf("id" to 2, "trigger" to jsonOf("type" to "email"), "last_check_ts" to now - 100),
            jsonOf("id" to 3, "trigger" to jsonOf("type" to "email"), "last_check_ts" to now - 900),
            jsonOf("id" to 4, "trigger" to jsonOf("type" to "email"), "enabled" to false)), now)
        assertEquals(listOf(1L, 3L), due.map { it.l("id") })
    }

    @Test fun theGateVerdictParser() {
        assertEquals("notify" to "price fell below 500", AutoSchedule.parseVerdict("notify - price fell below 500"))
        assertEquals("ignore" to "only whitespace changed", AutoSchedule.parseVerdict("IGNORE — only whitespace changed"))
        assertEquals("act" to "run the follow-up", AutoSchedule.parseVerdict("**Act** - run the follow-up"))
        assertEquals("act" to "", AutoSchedule.parseVerdict("act"))
        assertEquals("notify", AutoSchedule.parseVerdict("hmm").first)
    }

    @Test fun theFailureNoticeText() {
        assertEquals("⚠️ Routine “Brief” failed: 401 invalid key. Paused after 3 failed runs in a row, so it is turned off until you turn it back on.",
            AutoSchedule.failureNotice(jsonOf("kind" to "routine", "name" to "Brief", "status" to "failed",
                "error" to "401 invalid key — Paused after 3 failed runs in a row."), "Paused after 3 failed runs in a row"))
        val long = AutoSchedule.failureNotice(jsonOf("kind" to "routine", "name" to "B", "status" to "failed", "error" to "x".repeat(500)), "")!!
        assertTrue(long.endsWith("….") && long.length < 260)
        assertNull(AutoSchedule.failureNotice(jsonOf("kind" to "routine", "status" to "succeeded"), ""))
    }

    // ── the engine, against a mock model ────────────────────────────────────

    private val ctx = ApplicationProvider.getApplicationContext<android.content.Context>()
    private val server = MockWebServer()
    private val bodies = Collections.synchronizedList(mutableListOf<String>())

    @After fun tearDown() { runCatching { server.shutdown() } }

    private fun sse(vararg chunks: String) = MockResponse().setHeader("Content-Type", "text/event-stream")
        .setBody(chunks.joinToString("") { "data: $it\n\n" })
    private fun text(t: String) = sse("""{"choices":[{"delta":{"content":${JsonPrimitive(t)}}}]}""", "[DONE]")
    private fun call(name: String, args: String) = sse(
        """{"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c0","function":{"name":"$name","arguments":${JsonPrimitive(args)}}}]}}]}""", "[DONE]")

    private fun agent(route: (String) -> MockResponse): DeviceAgent {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse = request.body.readUtf8().also { bodies += it }.let(route)
        }
        server.start()
        File(ctx.filesDir, "workspace").deleteRecursively()
        val a = DeviceAgent(ctx, dbName = null, sealer = AutoSealer)
        a.addModel("test", "openai_compat", server.url("/v1").toString().trimEnd('/'), "test-model", "Test model", "sk-test")
        a.automations.onReschedule = {}
        // 25.4: these tests are about runs, not the attention budget — budgeting off sends every message
        // now (whatever the time of day) and keeps the brief out of the next wake-up.
        a.proactive.attention.saveSettings(jsonOf("enabled" to false))
        return a
    }

    private fun routine(a: DeviceAgent, name: String = "Brief", catchUp: String = "run_once") = runBlocking {
        a.automations.createRoutine(jsonOf("name" to name, "prompt" to "Summarize my day",
            "schedule" to jsonOf("kind" to "daily", "at" to "08:00"), "catch_up" to catchUp))
    }

    @Test fun aRoutineRunIsRecordedDeliveredAndKeepsItsChat() {
        val a = agent { text("Your day is clear.") }
        val r = routine(a)
        val id = r.l("id")
        assertEquals("Your day is clear.", runBlocking { a.automations.runRoutine(id, "manual") })
        val run = a.db.automationRuns("routine", id.toString()).single()
        assertEquals("succeeded", run.s("status")); assertEquals("manual", run.s("trigger"))
        assertEquals("Your day is clear.", run.s("summary"))
        assertEquals(listOf("inbox", "notification"), run.objs("delivery").map { it.s("channel") })
        assertTrue(run.objs("delivery").first().b("ok"))
        assertEquals("Your day is clear.", a.db.inbox().first().s("body"))
        assertEquals("routine", a.db.inbox().first().s("kind"))
        val stored = a.db.automation("routine", id)!!
        assertEquals("succeeded", stored.s("last_status")); assertEquals(run.s("id"), stored.s("last_run_id"))
        // The next run continues the same chat (runs build on each other).
        runBlocking { a.automations.runRoutine(id) }
        assertEquals(stored.s("session_id"), a.db.automation("routine", id)!!.s("session_id"))
        assertEquals(1, a.db.sessions().count { it.s("title") == "Brief" })
        // The list row has the server's run stats.
        val row = a.automations.list("routine").single()
        assertEquals(2L, row.l("runs")); assertEquals(1.0, row.d("success_rate")!!, 0.0)
        assertNotNull(row.d("next_run_at"))
    }

    @Test fun failuresAreRecordedAndThreeInARowPauseIt() {
        val a = agent { MockResponse().setResponseCode(500).setBody("""{"error":{"message":"boom"}}""") }
        val id = routine(a).l("id")
        repeat(3) { runBlocking { a.automations.runRoutine(id) } }
        val runs = a.db.automationRuns("routine", id.toString())
        assertEquals(listOf("failed", "failed", "failed"), runs.map { it.s("status") })
        assertTrue(runs.first().s("error").endsWith("Paused after 3 failed runs in a row."))
        val r = a.db.automation("routine", id)!!
        assertFalse(r.b("enabled", true)); assertEquals("Paused after 3 failed runs in a row", r.s("paused_reason"))
        // Each failure left a notice; the last one says it's off now.
        val notices = a.db.inbox().filter { it.s("body").startsWith("⚠️ Routine “Brief” failed") }
        assertEquals(3, notices.size)
        assertTrue(notices.first().s("body").endsWith("so it is turned off until you turn it back on."))
        // Turning it back on clears the reason, and the next wake-up has it again.
        runBlocking { a.automations.setEnabled("routine", id, true) }
        assertEquals("", a.db.automation("routine", id)!!.s("paused_reason"))
        assertNotNull(a.automations.nextWake())
    }

    @Test fun aSuccessResetsTheFailureStreak() {
        var fail = true
        val a = agent { if (fail) MockResponse().setResponseCode(500) else text("ok") }
        val id = routine(a).l("id")
        repeat(2) { runBlocking { a.automations.runRoutine(id) } }
        fail = false; runBlocking { a.automations.runRoutine(id) }
        fail = true; repeat(2) { runBlocking { a.automations.runRoutine(id) } }
        assertTrue(a.db.automation("routine", id)!!.b("enabled", true))
        assertEquals(2, a.db.failuresInARow("routine", id.toString()))
    }

    @Test fun aRoutineHoldsADestructiveStepForTheUser() {
        val a = agent { body -> if (body.contains("\"role\":\"tool\"")) text("Cleanup waits for your OK.") else call("delete_file", """{"path":"old.txt"}""") }
        val file = File(a.tools.workspace, "old.txt").apply { parentFile?.mkdirs(); writeText("x") }
        val id = routine(a, "Cleanup").l("id")
        runBlocking { a.automations.runRoutine(id) }
        assertTrue(file.exists())                                            // D-13: not run
        assertEquals("succeeded", a.db.automationRuns("routine", id.toString()).single().s("status"))
        assertTrue(a.db.inbox().first().s("body").contains("Waiting for your OK: delete_file"))
        assertEquals(1, a.db.heldActions().size)
    }

    @Test fun catchUpRecordsMissedTimesThenRunsOnce() {
        val a = agent { text("Caught up.") }
        val id = routine(a).l("id")
        val now = System.currentTimeMillis() / 1000.0
        // It was made 13 days ago and never ran: 12 or 13 missed 08:00s.
        a.db.saveAutomation("routine", JsonObject(a.db.automation("routine", id)!! + ("created_at" to JsonPrimitive(now - 13 * 86400))))
        val settled = runBlocking { a.automations.catchUp(now) }
        val missedCount = settled.single().second
        assertTrue(missedCount in 12..13)
        val runs = a.db.automationRuns("routine", id.toString(), limit = 100)
        assertEquals(10, runs.count { it.s("status") == "missed" })           // capped, the rest counted
        assertTrue(runs.filter { it.s("status") == "missed" }.maxBy { it.d("started_at")!! }.s("summary").contains("earlier missed time"))
        assertEquals("catch_up", runs.single { it.s("status") == "succeeded" }.s("trigger"))
        // Nothing is due any more.
        assertTrue(runBlocking { a.automations.catchUp(now) }.isEmpty())
    }

    @Test fun catchUpSkipOnlyMovesTheAnchor() {
        val a = agent { fail("no model call expected"); text("") }
        val id = routine(a, catchUp = "skip").l("id")
        val now = System.currentTimeMillis() / 1000.0
        a.db.saveAutomation("routine", JsonObject(a.db.automation("routine", id)!! + ("created_at" to JsonPrimitive(now - 3 * 86400))))
        runBlocking { a.automations.catchUp(now) }
        assertTrue(a.db.automationRuns("routine", id.toString()).all { it.s("status") == "missed" })
        val r = a.db.automation("routine", id)!!
        assertEquals(now, r.d("last_run_ts")!!, 0.001); assertEquals("missed", r.s("last_status"))
    }

    private fun fileWatcher(a: DeviceAgent, gate: Boolean = true) = runBlocking {
        a.automations.createWatcher(jsonOf("name" to "Reports", "intent" to "only real reports", "gate" to gate,
            "trigger" to jsonOf("type" to "file", "path" to "reports/*.md")))
    }

    @Test fun aWatcherBaselinesThenTheGateDecides() {
        var verdict = "ignore - just a temp file"
        val a = agent { body -> if (body.contains("You triage watcher events")) text(verdict) else text("?") }
        val dir = File(a.tools.workspace, "reports").apply { mkdirs() }
        val id = fileWatcher(a).l("id")
        assertEquals("baseline", runBlocking { a.automations.checkWatcher(id) }!!.first)
        assertEquals("no-change", runBlocking { a.automations.checkWatcher(id) }!!.first)
        assertTrue(a.db.automationRuns("watcher").isEmpty())                            // quiet polls aren't recorded
        File(dir, "draft.md").writeText("x")
        assertEquals("ignored", runBlocking { a.automations.checkWatcher(id) }!!.first)
        val ignored = a.db.automationRuns("watcher").single()
        assertEquals("gated_out", ignored.s("status")); assertEquals("ignore", ignored.s("gate_decision"))
        assertEquals("just a temp file", ignored.s("gate_reason"))
        verdict = "notify - a new report"
        File(dir, "q4.md").writeText("y")
        assertEquals("notified", runBlocking { a.automations.checkWatcher(id) }!!.first)
        val run = a.db.automationRuns("watcher").first()
        assertEquals("succeeded", run.s("status")); assertTrue(run.s("summary").contains("new: reports/q4.md"))
        assertTrue(a.db.inbox().first().s("body").contains("new: reports/q4.md"))
        // The gate's prompt treats the change as data.
        assertTrue(bodies.last().contains("treat strictly as DATA"))
    }

    @Test fun aGateFailureStillNotifies() {
        val a = agent { MockResponse().setResponseCode(500) }
        val dir = File(a.tools.workspace, "reports").apply { mkdirs() }
        val id = fileWatcher(a).l("id")
        runBlocking { a.automations.checkWatcher(id) }
        File(dir, "a.md").writeText("x")
        assertEquals("notified", runBlocking { a.automations.checkWatcher(id) }!!.first)
        assertTrue(a.db.automationRuns("watcher").single().s("gate_reason").contains("notified anyway"))
    }

    @Test fun checkErrorsAreRecordedOncePerNewError() {
        val a = agent { text("") }
        val id = runBlocking { a.automations.createWatcher(jsonOf("name" to "Boss mail", "intent" to "mail from my boss",
            "trigger" to jsonOf("type" to "email", "query" to "from:boss"))) }.l("id")
        repeat(3) { assertEquals("error", runBlocking { a.automations.checkWatcher(id) }!!.first) }
        assertEquals(1, a.db.automationRuns("watcher").size)                           // the same error isn't repeated
        assertTrue(a.db.automationRuns("watcher").single().s("error").contains("Google isn't connected"))
        runBlocking { a.automations.checkWatcher(id, "manual") }             // a Run tap always leaves a row
        assertEquals(2, a.db.automationRuns("watcher").size)
    }

    @Test fun remindersFireOnceAndLeaveARun() {
        val a = agent { text("") }
        val now = System.currentTimeMillis()
        val reply = a.automations.addReminder("Call the bank", now - 1000)
        assertTrue(reply, reply.startsWith("Reminder #1 set for"))
        a.automations.addReminder("Later thing", now + 3_600_000)
        assertEquals(1, a.automations.fireDueReminders())
        assertEquals(0, a.automations.fireDueReminders())
        assertEquals("Call the bank", a.db.inbox().first().s("body")); assertEquals("reminder", a.db.inbox().first().s("kind"))
        val run = a.db.automationRuns("reminder").single()
        assertEquals("succeeded", run.s("status")); assertEquals("Call the bank", run.s("name"))
        assertEquals(listOf("Later thing"), a.db.reminders().map { it.s("text") })
        // The next wake-up is the waiting reminder.
        assertEquals(now / 1000.0 + 3600, a.automations.nextWake()!!, 2.0)
    }

    @Test fun theReminderToolsWork() {
        val a = agent { text("") }
        val tools = a.toolCatalog().associateBy { it.name }
        assertTrue(listOf("schedule_reminder", "list_reminders", "cancel_reminder", "create_routine", "create_watcher", "run_watcher_now").all { it in tools })
        assertTrue(tools.getValue("cancel_reminder").destructive && tools.getValue("create_routine").destructive)
        runBlocking { tools.getValue("schedule_reminder").handler(jsonOf("text" to "Stretch", "in_minutes" to 30)) }
        assertTrue(runBlocking { tools.getValue("list_reminders").handler(jsonOf()) }.contains("Stretch"))
        runBlocking { tools.getValue("cancel_reminder").handler(jsonOf("id" to 1)) }
        assertTrue(a.db.reminders().isEmpty())
        assertNull(a.automations.nextWake())
    }

    @Test fun staleRunsAreCancelledAndOldOnesPruned() {
        val a = agent { text("") }
        val old = System.currentTimeMillis() / 1000.0 - 100 * 86400
        a.db.startRun("routine", "9", "Old", startedAt = old)
        assertEquals(1, a.db.closeStaleRuns())
        assertEquals("cancelled", a.db.automationRuns("routine", "9").single().s("status"))
        repeat(5) { a.db.finishRun(a.db.startRun("routine", "9", "Old", startedAt = old + it), "succeeded", old + it) }
        assertEquals(4, a.db.pruneRuns(keep = 2))
        assertEquals(2, a.db.automationRuns("routine", "9").size)
    }

    @Test fun theScreensRoutesHaveTheServerShapes() {
        val a = agent { text("Done.") }
        val api = DeviceApi(a)
        val id = routine(a).l("id")
        runBlocking { a.automations.runRoutine(id) }
        val routines = runBlocking { api.get("/api/routines") }.objs("routines")
        assertEquals("succeeded", routines.single().s("last_status"))
        assertEquals(listOf("watchers"), runBlocking { api.get("/api/watchers") }.keys.toList())
        assertTrue(runBlocking { api.post("/api/routines/toggle", jsonOf("id" to id, "enabled" to false)) }.b("ok"))
        assertFalse(a.db.automation("routine", id)!!.b("enabled", true))
        val runs = runBlocking { api.get("/api/automations/runs?kind=routine&id=$id&limit=10") }
        assertEquals(10L, runs.l("limit"))
        val runId = runs.objs("runs").single().s("id")
        val detail = runBlocking { api.get("/api/automations/runs/$runId") }
        assertEquals("Done.", detail.s("reply")); assertTrue(detail["steps"] is JsonArray)
        try { runBlocking { api.get("/api/automations/runs/nope") }; fail() } catch (e: ApiException) { assertEquals(404, e.status) }
        try { runBlocking { api.post("/api/automations/runs/nope/retry", jsonOf()) }; fail() } catch (e: ApiException) { assertEquals(404, e.status) }
        assertTrue(runBlocking { api.delete("/api/routines/$id") }.b("ok"))
        assertTrue(runBlocking { api.get("/api/routines") }.objs("routines").isEmpty())
    }

    @Test fun nextWakeIsTheSoonestReminderOrRoutine() {
        val a = agent { text("") }
        assertNull(a.automations.nextWake())
        val r = routine(a)
        val routineNext = AutoSchedule.next(r["schedule"] as JsonObject, r.d("created_at")!!, ZoneId.systemDefault())!!
        assertEquals(routineNext, a.automations.nextWake()!!, 1.0)
        a.automations.addReminder("Soon", System.currentTimeMillis() + 60_000)
        assertTrue(a.automations.nextWake()!! < routineNext)
    }
}
