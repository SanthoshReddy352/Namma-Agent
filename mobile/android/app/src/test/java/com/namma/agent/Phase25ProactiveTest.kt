package com.namma.agent

import androidx.test.core.app.ApplicationProvider
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.jsonOf
import com.namma.agent.data.l
import com.namma.agent.data.o
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.device.Attention
import com.namma.agent.device.AttentionRules
import com.namma.agent.device.BriefEvent
import com.namma.agent.device.Candidate
import com.namma.agent.device.DeviceAgent
import com.namma.agent.device.DeviceApi
import com.namma.agent.device.DeviceDb
import com.namma.agent.device.DeviceProactive
import com.namma.agent.device.ProactiveSources
import com.namma.agent.device.ProactiveStore
import com.namma.agent.device.ProactiveText
import com.namma.agent.device.Sealer
import com.namma.agent.device.TaskDoneByAgent
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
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
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneOffset

private object ProSealer : Sealer {
    override fun seal(plain: String) = "s:$plain"
    override fun open(sealed: String) = sealed.removePrefix("s:")
}

/**
 * Phase 25.4: the attention budget, Tasks, the brief and the daily scans on the phone.
 * Cases follow `test_attention.py`, `test_proactive.py` and `test_tasks.py`.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class Phase25ProactiveTest {
    private val ctx = ApplicationProvider.getApplicationContext<android.app.Application>()
    private val utc = ZoneOffset.UTC
    private fun ts(s: String) = LocalDateTime.parse(s).toEpochSecond(utc).toDouble()
    private fun at(s: String) = LocalDateTime.parse(s).atZone(utc)
    private val mon10 = "2026-12-14T10:00:00"       // a Monday

    private var now = ts(mon10)
    private var ctxNow = Attention.Context()
    private val sent = mutableListOf<Candidate>()

    private fun attention(): Attention {
        val db = DeviceDb(ctx, null)
        return Attention(ProactiveStore(db) { now }, db, { c, _ -> sent += c; listOf(jsonOf("channel" to "inbox", "ok" to true)) },
            { ctxNow }, { now }, { utc })
    }

    private fun cand(u: Double = 0.9, r: Double = 0.9, c: Double = 0.9, cat: String = "routine", dedupe: String = "") =
        Candidate("routine", cat, "Title", "Body", u, r, c, dedupe = dedupe, why = "Routine “x” you scheduled")

    // ── the rules (pure) ────────────────────────────────────────────────────

    @Test fun weightIsTheBetaMeanClamped() {
        assertEquals(1.0, AttentionRules.weightFrom(jsonOf()), 1e-9)
        assertEquals(2.0 * 4 / 5, AttentionRules.weightFrom(jsonOf("acted" to 3)), 1e-9)
        assertEquals(2.0 * 2 / 4, AttentionRules.weightFrom(jsonOf("acted" to 1, "not_useful" to 0.5)), 1e-9)
        assertEquals(0.2, AttentionRules.weightFrom(jsonOf("not_useful" to 50)), 1e-9)
        assertEquals(2.0 * 501 / 502, AttentionRules.weightFrom(jsonOf("acted" to 500)), 1e-9)
        assertEquals(0.2, AttentionRules.weightFrom(jsonOf("dismissed" to 30)), 1e-9)
    }

    @Test fun quietHoursSpanMidnight() {
        val q = jsonOf("start" to "22:00", "end" to "07:00")
        assertTrue(AttentionRules.inQuietHours(LocalTime.of(23, 30), q))
        assertTrue(AttentionRules.inQuietHours(LocalTime.of(6, 59), q))
        assertFalse(AttentionRules.inQuietHours(LocalTime.of(7, 0), q))
        assertFalse(AttentionRules.inQuietHours(LocalTime.of(12, 0), q))
        assertTrue(AttentionRules.inQuietHours(LocalTime.of(13, 0), jsonOf("start" to "12:00", "end" to "14:00")))
        assertFalse(AttentionRules.inQuietHours(LocalTime.of(13, 0), jsonOf("start" to "00:00", "end" to "00:00")))
    }

    @Test fun aSlotIsDueOnceWithinThreeHours() {
        assertFalse(AttentionRules.nextSlotDue(at("2026-12-14T07:59:00"), "08:00", null))
        assertTrue(AttentionRules.nextSlotDue(at("2026-12-14T08:05:00"), "08:00", null))
        assertFalse(AttentionRules.nextSlotDue(at("2026-12-14T08:05:00"), "08:00", ts("2026-12-14T08:01:00")))
        assertTrue(AttentionRules.nextSlotDue(at("2026-12-14T08:05:00"), "08:00", ts("2026-12-13T08:01:00")))
        assertFalse(AttentionRules.nextSlotDue(at("2026-12-14T11:30:00"), "08:00", null))    // missed by >3h: skip today
        assertEquals(ts("2026-12-15T08:00:00"), AttentionRules.nextSlotAt(at("2026-12-14T11:30:00"), "08:00", null)!!, 0.1)
        assertNull(AttentionRules.nextSlotAt(at(mon10), "", null))
    }

    // ── decide / submit / feedback (test_attention.py) ──────────────────────

    @Test fun scoresDecideNowBatchOrDropWithTheMathsInWhy() {
        val a = attention()
        val d = a.decide(cand())
        assertEquals("now", d.decision)
        assertEquals(0.729, d.base, 1e-6)
        assertEquals("Routine “x” you scheduled. urgency 0.90 × relevance 0.90 × confidence 0.90 × weight 1.00 = 0.73 → sent now (1 of 6 today).", d.why)
        assertEquals("batch", a.decide(cand(u = 0.3, r = 0.5, c = 0.8)).decision)                  // 0.12: held
        assertTrue(a.decide(cand(u = 0.3, r = 0.5, c = 0.8)).why.contains("not urgent enough to interrupt"))
        val drop = a.decide(cand(u = 0.1, r = 0.5, c = 0.5))
        assertEquals("drop", drop.decision); assertTrue(drop.why.contains("below 0.08"))
        assertEquals("explicit", a.decide(cand().copy(explicit = true, why = "A reminder you set")).decision)
    }

    @Test fun meetingsFocusAndTheBudgetHoldMessages() {
        val a = attention()
        ctxNow = Attention.Context(inMeeting = true)
        val m = a.decide(cand(u = 0.7, r = 0.9, c = 0.9))       // 0.567 − 0.40
        assertEquals("batch", m.decision); assertTrue(m.why, m.why.contains("because you're in a meeting"))
        ctxNow = Attention.Context(focus = true)
        assertTrue(a.decide(cand()).why.contains("focus / do not disturb is on"))
        ctxNow = Attention.Context()
        a.saveSettings(jsonOf("daily_budget" to 2))
        repeat(2) { assertEquals("now", a.submit(cand()).s("decision")) }
        val over = a.submit(cand())
        assertEquals("batch", over.s("decision"))
        assertTrue(over.s("why").contains("daily budget used (2 of 2)"))
        assertEquals("brief", over.objs("delivery").single().s("channel"))
        assertEquals(2, sent.size)
        // Quiet hours: held, never sent.
        now = ts("2026-12-14T23:00:00")
        assertTrue(a.decide(cand()).why.contains("quiet hours (22:00–07:00)"))
    }

    @Test fun aRepeatWithinADayIsDroppedAndHeldOnesFoldIntoTheBrief() {
        val a = attention()
        assertEquals("now", a.submit(cand(dedupe = "bill:1")).s("decision"))
        assertEquals("drop", a.submit(cand(dedupe = "bill:1")).s("decision"))
        a.submit(cand(u = 0.3, r = 0.5, c = 0.8)); a.submit(cand(u = 0.3, r = 0.5, c = 0.8))
        assertEquals(2, a.status().l("held").toInt())
        assertEquals(2, a.foldBatch().size)
        assertEquals(0, a.status().l("held").toInt())
        assertEquals(2, a.store.nudges(status = "folded").size)
    }

    @Test fun feedbackLearnsTheWeightAndDismissalsCostMore() {
        val a = attention()
        val id = a.submit(cand(cat = "news")).s("id")
        a.feedback(id, "not_useful")
        assertEquals(2.0 * 1 / 4, a.weight("news"), 1e-9)
        a.feedback(id, "not_useful")                              // the same answer twice counts once
        assertEquals(1.0, a.store.weightCounts("news").d("not_useful")!!, 1e-9)
        assertTrue(a.decide(cand(cat = "news")).why.contains("you dismissed 1 like this today"))
        val id2 = a.submit(cand(cat = "bill")).s("id")
        a.feedback(id2, "acted")
        assertTrue(a.weight("bill") > 1.0)
        a.saveSettings(jsonOf("weights" to jsonOf("bill" to 0.5)))
        assertEquals(AttentionRules.weightFrom(jsonOf("acted" to 1)) * 0.5, a.weight("bill"), 1e-9)
        assertEquals(listOf("bill", "news"), a.weights().map { it.s("category") })
        try { a.feedback("nope", "acted"); fail() } catch (_: NoSuchElementException) {}
    }

    // ── text (test_proactive.py) ────────────────────────────────────────────

    @Test fun duePhrases() {
        val n = at(mon10)
        fun due(s: String) = ProactiveText.parseDuePhrase(s, n)
        assertEquals(ts("2026-12-15T18:00:00"), due("tomorrow")!!, 0.1)
        assertEquals(ts("2026-12-18T18:00:00"), due("by Friday")!!, 0.1)
        assertEquals(ts("2026-12-21T18:00:00"), due("monday")!!, 0.1)              // "Monday" on a Monday is next week's
        assertEquals(ts("2026-12-17T18:00:00"), due("in 3 days")!!, 0.1)
        assertEquals(ts("2026-12-14T13:00:00"), due("in three hours")!!, 0.1)
        assertEquals(ts("2026-12-31T18:00:00"), due("end of the month")!!, 0.1)
        assertEquals(ts("2026-12-18T18:00:00"), due("end of week")!!, 0.1)
        assertEquals(ts("2026-12-19T10:00:00"), due("over the weekend")!!, 0.1)
        assertEquals(ts("2026-12-21T10:00:00"), due("next week")!!, 0.1)
        assertEquals(ts("2026-12-14T18:00:00"), due("EOD")!!, 0.1)
        assertEquals(ts("2026-12-19T18:00:00"), due("before 20 Dec")!!, 0.1)
        assertEquals(ts("2026-12-20T18:00:00"), due("on December 20")!!, 0.1)
        assertEquals(ts("2027-01-05T18:00:00"), due("by the 5th")!!, 0.1)
        assertEquals(ts("2026-12-20T18:00:00"), due("2026-12-20")!!, 0.1)
        assertNull(due("soon-ish")); assertNull(due(""))
    }

    @Test fun billsAreReadDayFirstWithTheirAmount() {
        val z = utc
        val (due, amount) = ProactiveText.parseBill("Statement\nPayment due date: 18 Dec 2026\nTotal amount due: ₹ 1,234.50", z)!!
        assertEquals(ts("2026-12-18T18:00:00"), due, 0.1); assertEquals("₹ 1,234.50", amount)
        assertEquals(ts("2026-12-05T18:00:00"), ProactiveText.parseBill("Pay by 05/12/2026 to avoid a fee. Rs. 499", z)!!.first, 0.1)
        assertEquals(ts("2026-12-16T18:00:00"), ProactiveText.parseBill("Due on Dec 16th, 2026", z)!!.first, 0.1)
        assertEquals(ts("2026-12-16T18:00:00"), ProactiveText.parseBill("Last date of payment: 16-12-26", z)!!.first, 0.1)
        assertNull(ProactiveText.parseBill("Thanks for your payment", z))
        val mails = listOf(
            jsonOf("id" to "a", "from" to "Airtel <bills@airtel.in>", "subject" to "Your bill", "text" to "Due date: 16 Dec 2026. Amount due: ₹ 799"),
            jsonOf("id" to "b", "from" to "Airtel <bills@airtel.in>", "subject" to "Reminder", "text" to "Due date: 16 Dec 2026"),
            jsonOf("id" to "c", "from" to "HDFC", "subject" to "Card statement", "text" to "Payment due date 30 Dec 2026"),
            jsonOf("id" to "d", "from" to "BESCOM", "subject" to "Overdue", "text" to "Due date: 12 Dec 2026"))
        val bills = ProactiveText.billsDue(mails, at(mon10))
        assertEquals(listOf("d", "a"), bills.map { it.s("id") })                 // soonest first; one per sender+day; the 30th is too far
        assertEquals("Airtel", bills[1].s("from"))
        val sentNudges = mutableListOf<Candidate>()
        // A nudge only within two days: the overdue one now, Airtel (Wed 18:00) not yet.
        assertEquals(1, ProactiveText.billNudges({ sentNudges += it }, bills, at(mon10)))
        assertEquals("Bill overdue: BESCOM", sentNudges[0].title)
        assertEquals(2, ProactiveText.billNudges({ sentNudges += it }, bills, at("2026-12-14T19:00:00")))
        assertEquals("Bill due Wed 16 Dec: Airtel", sentNudges.last().title)
    }

    @Test fun theBriefHasItsSections() {
        val n = at("2026-12-14T08:00:00")
        val (title, body) = ProactiveText.buildBrief("morning", n,
            listOf(BriefEvent("Standup", n.withHour(10).toInstant().toEpochMilli(), n.withHour(10).withMinute(15).toInstant().toEpochMilli(), false, "Room 4"),
                BriefEvent("Holiday", 0, 0, true, "")),
            listOf(jsonOf("from" to "Ravi <r@x.in>", "subject" to "Budget")),
            listOf(jsonOf("id" to 3, "kind" to "follow_up", "title" to "Ping Ravi", "due_at" to ts("2026-12-13T18:00:00")),
                jsonOf("id" to 4, "kind" to "commitment", "title" to "Send the deck", "direction" to "mine", "who" to "Asha")),
            held = listOf(jsonOf("title" to "Watcher", "body" to "Price fell\nmore")))
        assertEquals("Morning brief — Mon 14 Dec", title)
        assertTrue(body, body.contains("📅 Today\n- 10:00–10:15 Standup (Room 4)\n- all day · Holiday"))
        assertTrue(body.contains("📬 Mail — 1 unread in Primary\n- Ravi: Budget"))
        assertTrue(body.contains("- #3 ↩️ Follow up: Ping Ravi · overdue"))
        assertTrue(body.contains("🤝 Commitments\n- You → Asha: Send the deck"))
        assertTrue(body.contains("🔔 Held for you (1)\n- Watcher: Price fell"))
        assertEquals("Nothing needs you right now.", ProactiveText.buildBrief("evening", n, null, null, emptyList()).second)
        assertEquals("📅 Tomorrow: nothing on your calendar.", ProactiveText.buildBrief("evening", n, emptyList(), null, emptyList()).second)
    }

    @Test fun commitmentsMustNameAGivenMessage() {
        val msgs = listOf(jsonOf("id" to "m1", "from" to "a@b.c"), jsonOf("id" to "turn:3", "label" to "You (chat message)"))
        val raw = """Sure: [{"what":"Send the report","direction":"mine","who":"Asha","due":"by Friday","message_id":"m1"},
            {"what":"x","direction":"sideways","message_id":"m1"},{"what":"Pay back","direction":"owed","who":"Ravi","message_id":"nope"}]"""
        val out = ProactiveText.parseCommitments(raw, msgs, at(mon10))
        assertEquals(1, out.size)
        assertEquals(ts("2026-12-18T18:00:00"), out[0].d("due_at")!!, 0.1)
        assertTrue(ProactiveText.commitmentInput(msgs).contains("### id=turn:3 · You (chat message)"))
        assertTrue(ProactiveText.parseCommitments("no json here", msgs, at(mon10)).isEmpty())
    }

    // ── Tasks, the engine and the routes ────────────────────────────────────

    private class Fake : ProactiveSources {
        var threads = listOf<JsonObject>()
        var recent = listOf<JsonObject>()
        var answer: String? = "[]"
        var calls = 0
        override suspend fun events(span: String) = listOf(BriefEvent("Standup", 0, 0, true, ""))
        override suspend fun unreadMail(): List<JsonObject>? = null
        override suspend fun bills() = listOf(jsonOf("id" to "b1", "from" to "Airtel", "subject" to "Bill", "text" to "Due date: 15 Dec 2026. Amount due: ₹ 799"))
        override suspend fun quietThreads(minDays: Int) = threads
        override suspend fun recentMail() = recent
        override suspend fun generate(system: String, user: String): String? { calls++; return answer }
    }

    private fun engine(fake: Fake = Fake()): Pair<DeviceAgent, DeviceProactive> {
        val a = DeviceAgent(ctx, dbName = null, sealer = ProSealer)
        a.automations.onReschedule = {}
        val p = DeviceProactive(a, ctx, fake, { now }, { utc })
        p.notifier = { _, _, _ -> true }
        return a to p
    }

    @Test fun onlyTheUserClosesATaskAndWaitingOnesComeFirst() {
        val (_, p) = engine()
        val s = p.store
        val t1 = s.addTask("Write report", status = "in_progress", dueAt = ts("2026-12-20T18:00:00"))
        val t2 = s.addTask("Approve mail", kind = "draft", status = "waiting")
        s.addTask("Maybe call", status = "proposed")
        assertEquals(listOf("Approve mail", "Maybe call", "Write report"), s.tasks(openOnly = true).map { it.s("title") })
        try { s.updateTask(t1.l("id"), false, mapOf("status" to "done")); fail() } catch (_: TaskDoneByAgent) {}
        assertEquals("done", s.updateTask(t1.l("id"), true, mapOf("status" to "done")).s("status"))
        try { s.updateTask(t1.l("id"), false, mapOf("status" to "in_progress")); fail() } catch (_: TaskDoneByAgent) {}
        try { s.addTask("x", status = "done"); fail() } catch (_: IllegalArgumentException) {}
        assertEquals("user", s.task(t1.l("id"))!!.s("done_by"))
        assertTrue(s.deleteTask(t2.l("id")))
    }

    @Test fun quietThreadsBecomeDraftedFollowUpsOnce() {
        val (_, p) = engine()
        val threads = (1..5).map { jsonOf("thread_id" to "t$it", "to" to "Ravi Kumar <ravi@x.in>", "subject" to "Plan $it", "date" to "Mon",
            "snippet" to if (it == 5) "Can you confirm?" else "fyi") }
        assertEquals(3, p.scanFollowUps(threads))
        val tasks = p.store.tasks(kind = "follow_up")
        assertEquals(3, tasks.size)
        assertNotNull(p.store.findTask("follow_up", "t5"))                         // the question goes first
        val action = p.store.findTask("follow_up", "t5")!!.o("action")
        assertEquals("gmail_send", action.s("tool"))
        assertEquals("ravi@x.in", action.o("args").s("to")); assertEquals("Re: Plan 5", action.o("args").s("subject"))
        assertTrue(action.o("args").s("body").startsWith("Hi Ravi,"))
        assertEquals(2, p.scanFollowUps(threads))                                   // the rest, later
        assertEquals(0, p.scanFollowUps(threads))
    }

    @Test fun aFollowUpWithNoSubjectReadsCleanly() {
        val (_, p) = engine()
        assertEquals(1, p.scanFollowUps(listOf(jsonOf("thread_id" to "t9", "to" to "info@shop.example", "subject" to "",
            "date" to "Fri, 11 Dec 2026 15:11:15 +0530", "snippet" to "fyi"))))
        val t = p.store.findTask("follow_up", "t9")!!
        assertEquals("info@shop.example: (no subject)", t.s("title"))
        assertEquals("No reply since Fri 11 Dec.", t.s("detail"))
    }

    @Test fun approvingADraftGoesThroughTheGate() = runBlocking {
        val (a, p) = engine()
        val draft = p.store.addTask("Add a task for me", kind = "draft", status = "waiting",
            action = jsonOf("tool" to "add_task", "args" to jsonOf("title" to "Buy milk")))
        val ok = p.approveTask(draft.l("id"))
        assertTrue(ok.toString(), ok.b("ok"))
        assertEquals("done", p.store.task(draft.l("id"))!!.s("status"))
        assertTrue(p.store.tasks().any { it.s("title") == "Buy milk" })
        // The user's own "never" rule still stops a one-tap approve.
        a.db.put("policy_rules", """[{"id":"no-tasks","level":"never","tool":"add_task"}]""")
        val d2 = p.store.addTask("Another", kind = "draft", status = "waiting", action = jsonOf("tool" to "add_task", "args" to jsonOf("title" to "x")))
        val blocked = p.approveTask(d2.l("id"))
        assertFalse(blocked.b("ok"))
        assertTrue(blocked.s("error").startsWith("Blocked"))
        assertTrue(p.store.task(d2.l("id"))!!.s("result").startsWith("Blocked"))
        assertEquals("waiting", p.store.task(d2.l("id"))!!.s("status"))
        val none = p.store.addTask("Odd", kind = "draft", status = "waiting", action = jsonOf("tool" to "gmail_send"))
        assertTrue(p.approveTask(none.l("id")).s("error").contains("turn on Write"))
    }

    @Test fun aHeldStepWaitsInTasks() {
        val (_, p) = engine()
        val t = p.heldToTask("h1", "delete_file", jsonOf("path" to "a.txt"), "Destructive steps ask first.", "Cleanup")!!
        assertEquals("waiting", t.s("status")); assertEquals("draft", t.s("kind")); assertEquals("delete_file", t.o("action").s("tool"))
        assertEquals("held:h1", p.store.nudges().first().s("dedupe"))
    }

    @Test fun theEngineSendsTheBriefOnceThenRunsTheDailyScans() = runBlocking {
        val fake = Fake()
        val (a, p) = engine(fake)
        now = ts("2026-12-14T07:00:00")
        assertEquals(ts("2026-12-14T08:00:00"), p.nextWake()!!, 0.1)
        now = ts("2026-12-14T08:05:00")
        val ran = p.tick()
        assertTrue(ran.toString(), ran.containsKey("morning"))
        val brief = p.store.nudges(source = "brief").single()
        assertEquals("explicit", brief.s("decision"))
        assertTrue(brief.s("body").contains("💳 Bills due\n- Airtel: Bill · ₹ 799 · due Tue 15 Dec"))
        val inbox = a.db.inbox().first()
        assertEquals(brief.s("id"), inbox.o("meta").s("nudge_id"))
        assertFalse(p.tick().containsKey("morning"))                               // once
        assertEquals(ts("2026-12-14T09:00:00"), p.nextWake()!!, 0.1)
        // After 09:00: follow-ups, commitments (one model call) and bill nudges, once a day.
        now = ts("2026-12-14T10:00:00")
        fake.threads = listOf(jsonOf("thread_id" to "t1", "to" to "a@b.c", "subject" to "Hi", "snippet" to "?"))
        fake.recent = listOf(jsonOf("id" to "m1", "from" to "Asha", "subject" to "Deck", "text" to "Can you send the deck by Friday?"))
        fake.answer = """[{"what":"Send the deck","direction":"mine","who":"Asha","due":"tomorrow","message_id":"m1"}]"""
        val scans = p.tick()
        assertEquals(1, scans["follow_ups"].toString().toInt())
        assertEquals(1, scans["commitments"].toString().toInt())
        assertEquals(1, scans["bill_nudges"].toString().toInt())
        assertEquals(1, fake.calls)
        val again = p.tick()
        assertFalse(again.containsKey("follow_ups")); assertEquals(1, fake.calls)
        assertEquals(ts("2026-12-14T19:00:00"), p.nextWake()!!, 0.1)
        // Confirming a commitment remembers it; dismissing it forgets it.
        val c = p.store.tasks(kind = "commitment").single()
        val confirmed = p.userUpdateTask(c.l("id"), mapOf("status" to "in_progress"))
        val fact = confirmed.o("action").l("memory_id")
        assertTrue(a.db.facts().any { it.s("content").startsWith("I promised Asha to Send the deck") })
        p.userUpdateTask(c.l("id"), mapOf("status" to "dismissed"))
        assertTrue(a.db.facts().none { it.l("id") == fact })
        // Turned off: no briefs, no scans, no wake-up.
        p.saveSettings(jsonOf("enabled" to false))
        assertNull(p.nextWake())
    }

    @Test fun settingsAreValidatedLikeTheServer() {
        val (_, p) = engine()
        val bad = p.saveSettings(jsonOf("quiet_hours" to jsonOf("start" to "25:00", "end" to "07:00"), "daily_budget" to "lots"))
        assertFalse(bad.b("ok"))
        assertEquals(2, bad["errors"].toString().split("\",\"").size)
        assertEquals(6, p.attention.settings().l("daily_budget").toInt())         // nothing saved
        val ok = p.saveSettings(jsonOf("daily_budget" to 99, "brief" to jsonOf("evening" to ""), "auto_categories" to listOf(" Bill ", "bill")))
        assertTrue(ok.b("ok"))
        val st = p.attention.settings()
        assertEquals(50, st.l("daily_budget").toInt())
        assertEquals("", st.o("brief").s("evening")); assertEquals("08:00", st.o("brief").s("morning"))
        assertEquals("[\"bill\"]", st["auto_categories"].toString())
    }

    @Test fun theRoutesSpeakTheServersShapes() = runBlocking {
        val a = DeviceAgent(ctx, dbName = null, sealer = ProSealer)
        a.automations.onReschedule = {}
        a.proactive.notifier = { _, _, _ -> true }
        val api = DeviceApi(a)
        val added = api.post("/api/tasks", jsonOf("title" to "Call the bank", "due" to "2026-12-20"))
        val id = added.o("task").l("id")
        assertEquals("in_progress", added.o("task").s("status"))
        assertEquals("Call the bank", api.get("/api/tasks").objs("tasks").single().s("title"))
        assertTrue(api.patch("/api/tasks/$id", jsonOf("status" to "done")).b("ok"))
        assertEquals("Call the bank", api.get("/api/tasks").objs("recently_done").single().s("title"))
        assertTrue(api.post("/api/proactivity/brief", jsonOf("slot" to "evening")).b("ok"))
        val brief = api.get("/api/proactivity/brief/latest").o("brief")
        assertTrue(brief.s("title").startsWith("Evening brief"))
        assertTrue(api.post("/api/proactivity/nudges/${brief.s("id")}/feedback", jsonOf("outcome" to "opened")).b("ok"))
        assertFalse(api.post("/api/proactivity/nudges/${brief.s("id")}/feedback", jsonOf("outcome" to "meh")).b("ok"))
        val overview = api.get("/api/proactivity")
        assertEquals(6, overview.l("budget").toInt()); assertTrue(overview.objs("nudges").isNotEmpty())
        assertTrue(api.delete("/api/tasks/$id").b("ok"))
        // A reminder is explicit, always sent, and its nudge is linked to its run.
        a.automations.addReminder("Stretch", System.currentTimeMillis() - 1000)
        a.automations.fireDueReminders()
        val n = a.proactive.store.nudges(source = "reminder").single()
        assertEquals("explicit", n.s("decision"))
        assertTrue(api.post("/api/proactivity/runs/${n.s("run_id")}/opened").b("ok"))
        assertEquals("opened", a.proactive.store.nudge(n.s("id"))!!.s("feedback"))
        assertTrue(a.db.inbox().first().o("meta").b("time_sensitive"))
    }
}
