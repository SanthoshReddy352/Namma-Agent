package com.namma.agent.device

import android.Manifest
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.namma.agent.MainActivity
import com.namma.agent.R
import com.namma.agent.data.ApiException
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.NudgeMeta
import com.namma.agent.data.Nudges
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import com.namma.agent.data.l
import com.namma.agent.data.nudgeMeta
import com.namma.agent.data.o
import com.namma.agent.data.obj
import com.namma.agent.data.s
import com.namma.agent.data.strings
import com.namma.agent.work.NudgeAlerts
import com.namma.agent.work.NudgeFeedbackReceiver
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.time.ZoneId
import java.time.ZonedDateTime

/**
 * Where the brief and the daily scans get their data (Phase 25.4). Each part may fail;
 * the engine leaves that part out. Tests pass fakes.
 */
interface ProactiveSources {
    /** Events for "today" or "tomorrow"; null when the calendar can't be read. */
    suspend fun events(span: String): List<BriefEvent>?
    /** Unread mail in Primary; null when Google isn't connected. */
    suspend fun unreadMail(): List<JsonObject>?
    suspend fun bills(): List<JsonObject>
    suspend fun quietThreads(minDays: Int): List<JsonObject>
    suspend fun recentMail(): List<JsonObject>
    /** One model call (the commitment extractor); null when no model is set up. */
    suspend fun generate(system: String, user: String): String?
    suspend fun weather(location: String): String = ""
}

/** The phone's own sources: its calendar, Gmail through the Google connector, the chosen model. */
class PhoneSources(private val agent: DeviceAgent, private val context: Context) : ProactiveSources {
    override suspend fun events(span: String): List<BriefEvent>? {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALENDAR) != PackageManager.PERMISSION_GRANTED) return null
        val zone = ZoneId.systemDefault()
        val day = java.time.LocalDate.now(zone).plusDays(if (span == "tomorrow") 1 else 0)
        val from = day.atStartOfDay(zone).toInstant().toEpochMilli()
        val to = day.plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli()
        return agent.calendar.queryEvents(from, to).map { BriefEvent(it.title, it.begin, it.end, it.allDay, it.location) }
    }

    override suspend fun unreadMail(): List<JsonObject>? =
        if (!agent.google.canReadInBackground) null else agent.google.unreadPrimary()

    override suspend fun bills(): List<JsonObject> = if (!agent.google.canReadInBackground) emptyList() else agent.google.billMail()
    override suspend fun quietThreads(minDays: Int): List<JsonObject> =
        if (!agent.google.canReadInBackground) emptyList() else agent.google.sentWithoutReply(minDays)
    override suspend fun recentMail(): List<JsonObject> = if (!agent.google.canReadInBackground) emptyList() else agent.google.recentMail()
    /** Phase 25.8: Open-Meteo for the brief's place ("" when it can't be read: the brief goes without). */
    override suspend fun weather(location: String): String = runCatching { agent.small.weather(location) }.getOrDefault("")

    override suspend fun generate(system: String, user: String): String? =
        try { agent.quickAnswer(system, user) } catch (e: LlmException) { null }
}

/**
 * Phase 25.4: the proactive engine on the phone (`proactive.ProactiveEngine` and the
 * service's Tasks/brief methods). The morning and evening brief at their times, the
 * daily scans after 09:00 (quiet threads, commitments, bills) and commitment nudges —
 * every message through the [attention] budget. Tasks are approved with one tap, and
 * that tap still goes through [PhoneGate]: a block stops it.
 *
 * It runs when the automation alarm wakes the phone: [nextWake] adds the brief times
 * and the scan time to that one alarm.
 */
class DeviceProactive(
    private val agent: DeviceAgent,
    private val context: Context,
    sources: ProactiveSources? = null,
    private val clock: () -> Double = { System.currentTimeMillis() / 1000.0 },
    private val zone: () -> ZoneId = { ZoneId.systemDefault() },
) {
    private val db get() = agent.db
    val store = ProactiveStore(agent.db, clock)
    val sources: ProactiveSources = sources ?: PhoneSources(agent, context)
    /** Shows a nudge as a notification; tests replace it. */
    var notifier: (title: String, body: String, meta: JsonObject) -> Boolean = { t, b, m -> DeviceNudges.show(context, t, b, m) }
    val attention = Attention(store, agent.db, ::deliver, ::phoneContext, clock, zone)

    private fun now(): ZonedDateTime = attention.now()
    fun enabled(): Boolean = attention.settings().b("enabled", true)

    // ── delivery (the service's `nudge_meta` + inbox + notification) ────────

    private fun deliver(c: Candidate, extra: JsonObject): List<JsonObject> {
        val sensitive = c.source !in setOf("brief", "routine") && (c.source == "reminder" || c.urgency >= 0.7)
        val meta = jsonOf("nudge_id" to extra.s("nudge_id"), "source" to c.source, "category" to c.category, "why" to extra.s("why"),
            "decision" to extra.s("decision"), "task_id" to c.taskId, "time_sensitive" to sensitive)
        db.addInbox(c.title, c.body, c.source, "", meta)
        val shown = runCatching { notifier(c.title, c.body, meta) }.getOrDefault(false)
        return listOf(jsonOf("channel" to "inbox", "ok" to true),
            jsonOf("channel" to "notification", "ok" to shown, "error" to if (shown) null else "notifications are off for this app"))
    }

    /** In a meeting (an event on the phone's calendar now) and Do Not Disturb; unknown reads as free. */
    private fun phoneContext(): Attention.Context {
        val dnd = runCatching {
            Nudges.isDnd(context.getSystemService(NotificationManager::class.java)?.currentInterruptionFilter ?: 0)
        }.getOrDefault(false)
        val meeting = runCatching {
            if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALENDAR) != PackageManager.PERMISSION_GRANTED) false
            else {
                val t = System.currentTimeMillis()
                agent.calendar.queryEvents(t - 60_000, t + 60_000).any { !it.allDay && it.begin <= t && it.end > t }
            }
        }.getOrDefault(false)
        // 24.3 (Lab): the situation summary adds driving (car mode, a car on Bluetooth).
        val driving = runCatching {
            Situation.enabled(context) && Situation.sample(context).driving
        }.getOrDefault(false)
        return Attention.Context(inMeeting = meeting, focus = dnd, driving = driving)
    }

    /** What every other source submits (routines, watchers, reminders, drafts…). */
    fun submit(c: Candidate): JsonObject = attention.submit(c)

    // ── the brief ───────────────────────────────────────────────────────────

    private fun tried(slot: String): Double? = db.get("brief_tried_$slot")?.toDoubleOrNull()

    fun lastBrief(slot: String): Double? {
        val made = store.nudges(limit = 5, source = "brief").firstOrNull { it.s("title").startsWith(ProactiveText.SLOTS[slot] ?: "?") }?.d("created_at")
        return listOfNotNull(made, tried(slot)).maxOrNull()
    }

    private suspend fun <T> src(default: T, block: suspend () -> T): T = try { block() } catch (e: CancellationException) { throw e } catch (e: Exception) { default }

    suspend fun runBrief(slot: String = "morning"): JsonObject {
        db.put("brief_tried_$slot", clock().toString())
        val st = attention.settings()
        val now = now()
        val events = src(null) { sources.events(if (slot == "morning") "today" else "tomorrow") }
        val mail = if (slot == "morning") src(null) { sources.unreadMail() } else null
        val tasks = store.tasks(openOnly = true)
        val loc = st.o("brief").s("location").trim()
        val weather = if (loc.isNotEmpty()) src("") { sources.weather(loc) } else ""
        val bills = if (st.b("bills", true)) ProactiveText.billsDue(src(emptyList()) { sources.bills() }, now) else emptyList()
        val held = attention.foldBatch()
        val (title, body) = ProactiveText.buildBrief(slot, now, events, mail, tasks, weather, held, bills)
        val out = attention.submit(Candidate("brief", "brief", title, body, explicit = true, icon = if (slot == "morning") "☀️" else "🌙",
            why = "Your $slot brief (${st.o("brief").s(slot)}, Settings → Proactivity)"))
        return JsonObject(out + mapOf<String, JsonElement>("title" to JsonPrimitive(title), "body" to JsonPrimitive(body), "folded" to JsonPrimitive(held.size)))
    }

    // ── daily scans ─────────────────────────────────────────────────────────

    private fun daily(): JsonObject = db.get(K_DAILY)?.let { runCatching { JsonCodec.parseToJsonElement(it).obj() }.getOrNull() } ?: JsonObject(emptyMap())
    private fun markDaily(key: String, day: String) = db.put(K_DAILY, JsonObject(daily() + (key to JsonPrimitive(day))).toString())

    /** The scans still to run today (each runs once a day, after 09:00). */
    private fun scansDue(st: JsonObject, today: String): List<String> {
        val d = daily()
        return listOfNotNull("follow_ups".takeIf { st.b("follow_ups", true) }, "commitments".takeIf { st.b("commitments", true) },
            "bills".takeIf { st.b("bills", true) }).filter { d.s(it) != today }
    }

    /** Proposes follow-up tasks (with a ready draft) for up to [maxNew] quiet threads, question threads first. */
    fun scanFollowUps(threads: List<JsonObject>, maxNew: Int = 3): Int {
        var made = 0
        for (th in threads.sortedBy { "?" !in it.s("snippet") }) {
            if (made >= maxNew) break
            val tid = th.s("thread_id")
            if (tid.isBlank() || store.findTask("follow_up", tid) != null) continue
            val to = th.s("to"); val subject = th.s("subject").trim()
            val shown = ProactiveText.clip(subject, 80).ifBlank { "(no subject)" }
            val since = ProactiveText.mailDay(th.s("date"))
            val who = ProactiveText.sender(to).takeIf { it != "?" } ?: ProactiveText.address(to)
            val draft = ProactiveText.followUpDraft(th)
            val task = store.addTask("${ProactiveText.clip(who, 60)}: $shown", detail = "No reply since $since.", kind = "follow_up",
                source = "follow_up", sourceRef = tid, who = to.take(120), draft = draft, category = "follow_up",
                action = jsonOf("tool" to "gmail_send", "args" to jsonOf("to" to ProactiveText.address(to),
                    "subject" to if (subject.lowercase().startsWith("re:")) subject else "Re: $subject", "body" to draft)))
            submit(Candidate("follow_up", "follow_up", "No reply: ${ProactiveText.clip(shown, 60)}",
                "$who hasn't replied since $since. A nudge is drafted in Tasks.", urgency = 0.4, relevance = 0.7, confidence = 0.8,
                icon = "↩️", why = "A thread you started has had no reply", dedupe = "follow_up:$tid", taskId = task.l("id")))
            made++
        }
        return made
    }

    /** New commitments become proposed tasks the user confirms, edits or dismisses. */
    fun storeCommitments(items: List<JsonObject>): List<JsonObject> = items.mapNotNull { c ->
        val ref = "${c.s("message_id")}:${c.s("what").lowercase().replace(Regex("[^a-z0-9]+"), "-").take(60)}"
        if (store.findTask("commitment", ref) != null) null
        else store.addTask(c.s("what"), kind = "commitment", source = "commitment", sourceRef = ref, direction = c.s("direction"),
            who = c.s("who"), dueAt = c.d("due_at"), category = "commitment",
            detail = "From ${if (c.s("message_id").startsWith("turn:")) "a chat message" else "mail ${c.s("message_id")}"}" +
                if (c.s("due_text").isNotBlank()) " · “${c.s("due_text")}”" else "")
    }

    /** Nudges for your promises due within a day and overdue ones owed to you (each with a draft). */
    fun commitmentFollowUps(now: ZonedDateTime): Int {
        var sent = 0
        val t = now.toEpochSecond().toDouble()
        val day = now.toLocalDate().toString()
        for (c in store.tasks(kind = "commitment", openOnly = true)) {
            val due = c.d("due_at") ?: continue
            val who = c.s("who")
            val cand = if (c.s("direction") == "mine" && due >= t && due <= t + 86400) {
                Candidate("commitment", "commitment", "Due soon: ${c.s("title").take(60)}",
                    "You told ${who.ifBlank { "someone" }} you'd ${c.s("title")} — due ${ProactiveText.dayTime(due, now.zone)}.",
                    urgency = 0.7, relevance = 0.9, confidence = 0.7, icon = "🤝", why = "A promise you made is coming due",
                    dedupe = "commitment:${c.l("id")}:$day", taskId = c.l("id"))
            } else if (c.s("direction") == "owed" && due < t && t <= due + 7 * 86400) {
                if (c.s("draft").isBlank()) store.updateTask(c.l("id"), false, mapOf("draft" to
                    "Hi ${who.ifBlank { "there" }.split(" ").first()},\n\nA quick nudge on “${c.s("title")}” — any update?\n\nThanks"))
                Candidate("commitment", "commitment", "Still waiting: ${c.s("title").take(60)}",
                    "${who.ifBlank { "Someone" }} owed you “${c.s("title")}” by ${ProactiveText.day(due, now.zone)}. A nudge is drafted in Tasks.",
                    urgency = 0.5, relevance = 0.8, confidence = 0.7, icon = "🤝", why = "Something promised to you is overdue",
                    dedupe = "commitment:${c.l("id")}:$day", taskId = c.l("id"))
            } else continue
            submit(cand)
            sent++
        }
        return sent
    }

    /** One wake-up: briefs at their times, the daily scans after 09:00, commitment nudges. */
    suspend fun tick(): JsonObject {
        val st = attention.settings()
        if (!st.b("enabled", true)) return JsonObject(emptyMap())
        val now = now()
        val ran = LinkedHashMap<String, JsonElement>()
        val brief = st.o("brief")
        if (brief.b("enabled", true)) for (slot in listOf("morning", "evening")) {
            if (AttentionRules.nextSlotDue(now, brief.s(slot), lastBrief(slot))) ran[slot] = runBrief(slot)
        }
        val today = now.toLocalDate().toString()
        if (now.hour >= 9) {
            val due = scansDue(st, today)
            if ("follow_ups" in due) {
                markDaily("follow_ups", today)
                val threads = src(emptyList()) { sources.quietThreads(st.i("follow_up_days", 3)) }
                ran["follow_ups"] = JsonPrimitive(scanFollowUps(threads))
            }
            if ("commitments" in due) {
                markDaily("commitments", today)
                val msgs = src(emptyList()) { sources.recentMail() } + store.recentOwnText(clock() - 86400)
                val found = if (msgs.isEmpty()) emptyList() else {
                    val raw = src(null) { sources.generate(ProactiveText.EXTRACT_PROMPT, ProactiveText.commitmentInput(msgs)) }
                    if (raw == null) emptyList() else ProactiveText.parseCommitments(raw, msgs.take(20), now)
                }
                ran["commitments"] = JsonPrimitive(storeCommitments(found).size)
            }
            if ("bills" in due) {
                markDaily("bills", today)
                val bills = ProactiveText.billsDue(src(emptyList()) { sources.bills() }, now, aheadDays = 2)
                ran["bill_nudges"] = JsonPrimitive(ProactiveText.billNudges(::submit, bills, now))
            }
        }
        if (st.b("commitments", true)) ran["commitment_nudges"] = JsonPrimitive(commitmentFollowUps(now))
        return JsonObject(ran)
    }

    /** The next time the engine needs the phone awake: a brief slot or the 09:00 scans. Null when off. */
    fun nextWake(): Double? {
        val st = attention.settings()
        if (!st.b("enabled", true)) return null
        val now = now()
        val times = mutableListOf<Double>()
        val brief = st.o("brief")
        if (brief.b("enabled", true)) for (slot in listOf("morning", "evening")) {
            AttentionRules.nextSlotAt(now, brief.s(slot), lastBrief(slot))?.let { times += it }
        }
        val nine = now.withHour(9).withMinute(0).withSecond(0).withNano(0)
        val pending = scansDue(st, now.toLocalDate().toString())
        val plan = listOf("follow_ups", "commitments", "bills").any { st.b(it, true) }
        if (plan) times += when {
            now.isBefore(nine) -> nine.toEpochSecond().toDouble()
            pending.isNotEmpty() -> now.toEpochSecond().toDouble()
            else -> nine.plusDays(1).toEpochSecond().toDouble()
        }
        return times.minOrNull()
    }

    // ── Tasks: approve, drafts, held steps ──────────────────────────────────

    /**
     * Runs a draft's action — the user's one-tap approve (or a category set to run on its
     * own). The gate still decides: a block (hard block, the user's rule) stops it; an "ask"
     * is satisfied by the tap itself.
     */
    suspend fun approveTask(id: Long, auto: Boolean = false): JsonObject {
        val task = store.task(id) ?: return jsonOf("ok" to false, "error" to "no task $id")
        val action = task.o("action")
        val name = action.s("tool")
        val args = action.o("args")
        val tool = agent.toolCatalog().firstOrNull { it.name == name }
            ?: return jsonOf("ok" to false, "error" to if (name.startsWith("gmail_") || name == "tasks_add")
                "$name isn't available: turn on Write in Settings → Connectors → Google." else "this draft has no runnable action (${name.ifBlank { "none" }})")
        val verdict = PhoneGate.decide(name, tool.destructive, args, emptyList(), emptyList(), "", tool.group, agent.policy())
        val decision = JsonObject(verdict.toJson(asked = !auto, approved = true).mapValues { com.namma.agent.data.toJson(it.value) })
        if (verdict.outcome == "block") {
            db.audit("tasks", name, args, verdict.reason, false, decision)
            store.updateTask(id, false, mapOf("result" to "Blocked: ${verdict.reason}"))
            return jsonOf("ok" to false, "error" to "Blocked: ${verdict.reason}", "decision" to decision)
        }
        var ok = true
        val content = try {
            tool.handler(args).ifBlank { "(done)" }
        } catch (e: CancellationException) { throw e } catch (e: ToolError) {
            ok = false; e.message ?: "failed"
        } catch (e: Exception) {
            ok = false; "$name failed: ${e.message ?: e.javaClass.simpleName}"
        }
        db.audit("tasks", name, args, content, ok, decision)
        if (ok && !auto) store.updateTask(id, true, mapOf("status" to "done", "result" to content.take(2000)))
        else store.updateTask(id, false, mapOf("result" to content.take(2000), "status" to if (ok) "in_progress" else "waiting"))
        return jsonOf("ok" to ok, "result" to content.take(2000), "error" to if (ok) "" else content, "task" to store.task(id), "decision" to decision)
    }

    /** A drafted action: a category set to run on its own runs now; otherwise it waits, and a draft nobody watched is announced. */
    suspend fun onDraft(task: JsonObject, watched: Boolean): JsonObject {
        val auto = attention.settings().a("auto_categories").strings().map { it.lowercase() }
        val cat = task.s("category").lowercase()
        if (cat.isNotBlank() && cat in auto) {
            val out = approveTask(task.l("id"), auto = true)
            return jsonOf("ran" to out.b("ok"), "result" to out.s("result").ifBlank { out.s("error") })
        }
        if (!watched) submit(Candidate("task", task.s("category").ifBlank { "draft" }, "Draft ready: ${task.s("title")}",
            task.s("draft").ifBlank { task.s("detail") }.take(1500) + "\n\nApprove or dismiss it in Tasks.", urgency = 0.5, relevance = 0.8,
            confidence = 0.8, icon = "✍️", why = "A drafted action is waiting for your approval", dedupe = "draft:${task.l("id")}", taskId = task.l("id")))
        return JsonObject(emptyMap())
    }

    /** D-13: a step an unattended run held becomes a Tasks draft the user approves with one tap (still through the gate). */
    fun heldToTask(heldId: String, tool: String, args: JsonObject, reason: String, runTitle: String): JsonObject? = runCatching {
        val t = store.addTask("Waiting for your OK: $tool${if (runTitle.isNotBlank()) " ($runTitle)" else ""}", detail = reason,
            kind = "draft", status = "waiting", source = "held", sourceRef = heldId, category = "held",
            action = jsonOf("tool" to tool, "args" to args))
        submit(Candidate("task", "held", "Waiting for your OK: $tool", reason.take(500) + "\n\nApprove or dismiss it in Tasks.",
            urgency = 0.6, relevance = 0.9, confidence = 0.9, icon = "✋", why = "An unattended run held a step for your OK (D-13)",
            dedupe = "held:$heldId", taskId = t.l("id")))
        t
    }.getOrNull()

    // ── the user's own changes (the Tasks screen) ───────────────────────────

    fun userUpdateTask(id: Long, fields: Map<String, Any?>): JsonObject {
        val before = store.task(id) ?: throw NoSuchElementException("no task $id")
        var task = store.updateTask(id, true, fields)
        if (task.s("kind") == "commitment") {
            val action = task.o("action")
            val memId = action.l("memory_id", 0)
            if (before.s("status") == "proposed" && task.s("status") in setOf("in_progress", "waiting") && memId == 0L) {
                val due = task.d("due_at")?.let { " by " + ProactiveText.day(it, zone()) }.orEmpty()
                val who = task.s("who").ifBlank { "someone" }
                val text = if (task.s("direction") == "mine") "I promised $who to ${task.s("title")}$due" else "$who promised me: ${task.s("title")}$due"
                val fid = db.addFact(text)
                task = store.updateTask(id, true, mapOf("action" to JsonObject(action + ("memory_id" to JsonPrimitive(fid)))))
            } else if (task.s("status") == "dismissed" && memId > 0) db.deleteFact(memId)
        }
        return task
    }

    fun overview(status: String, kind: String): JsonObject {
        val k = kind.ifBlank { null }
        val tasks = when (status) {
            "all" -> store.tasks(kind = k, limit = 500)
            "" -> store.tasks(kind = k, openOnly = true)
            else -> store.tasks(status = status, kind = k)
        }
        return jsonOf("tasks" to tasks, "recently_done" to if (status.isBlank()) store.tasks(status = "done", limit = 20) else emptyList<JsonObject>())
    }

    /** Settings → Proactivity, validated like the server (nothing is saved when a value is wrong). */
    fun saveSettings(body: JsonObject): JsonObject {
        val cur = attention.settings()
        val out = LinkedHashMap<String, JsonElement>(attention.rawSettings())
        val errors = mutableListOf<String>()
        val hhmm = Regex("^([01]?\\d|2[0-3]):[0-5]\\d$")
        for (k in listOf("enabled", "follow_ups", "commitments", "bills")) if (k in body) out[k] = JsonPrimitive(body.b(k))
        fun whole(k: String, lo: Int, hi: Int) {
            if (k !in body) return
            val v = (body[k] as? JsonPrimitive)?.content?.toDoubleOrNull()
            if (v == null) errors += "$k must be a whole number" else out[k] = JsonPrimitive(v.toInt().coerceIn(lo, hi))
        }
        whole("daily_budget", 0, 50); whole("follow_up_days", 1, 30)
        if ("quiet_hours" in body) {
            val q = body.o("quiet_hours")
            if (!hhmm.matches(q.s("start")) || !hhmm.matches(q.s("end"))) errors += "quiet hours need start and end as HH:MM"
            else out["quiet_hours"] = jsonOf("start" to q.s("start"), "end" to q.s("end"))
        }
        if ("brief" in body) {
            val b = JsonObject(cur.o("brief") + body.o("brief"))
            for (slot in listOf("morning", "evening")) if (b.s(slot).isNotBlank() && !hhmm.matches(b.s(slot)))
                errors += "brief $slot time must be HH:MM (or empty for off)"
            out["brief"] = jsonOf("enabled" to b.b("enabled", true), "morning" to b.s("morning"), "evening" to b.s("evening"),
                "location" to b.s("location").trim().take(80), "home" to b.s("home").trim().take(160))
        }
        if ("weights" in body) {
            val w = LinkedHashMap<String, JsonElement>()
            for ((k, v) in body.o("weights")) {
                val x = (v as? JsonPrimitive)?.content?.toDoubleOrNull()
                if (x == null) errors += "weight for $k must be a number" else w[k.take(40)] = JsonPrimitive(x.coerceIn(0.0, 3.0))
            }
            out["weights"] = JsonObject(w)
        }
        if ("auto_categories" in body) {
            val cats = body["auto_categories"] as? JsonArray
            if (cats == null) errors += "auto_categories must be a list"
            else out["auto_categories"] = JsonArray(cats.strings().map { it.trim().lowercase().take(40) }.filter { it.isNotEmpty() }
                .toSortedSet().map { JsonPrimitive(it) })
        }
        if (errors.isNotEmpty()) return jsonOf("ok" to false, "errors" to errors)
        attention.saveSettings(JsonObject(out))
        agent.automations.onReschedule()
        return JsonObject(mapOf<String, JsonElement>("ok" to JsonPrimitive(true)) + overviewStatus())
    }

    fun overviewStatus(): JsonObject = JsonObject(attention.status() + mapOf<String, JsonElement>("nudges" to com.namma.agent.data.toJson(store.nudges(limit = 60)),
        "engine_running" to JsonPrimitive(enabled())))

    fun feedback(nudgeId: String, outcome: String): JsonObject {
        if (outcome !in ProactiveStore.FEEDBACK) return jsonOf("ok" to false, "error" to "outcome must be one of ${ProactiveStore.FEEDBACK.joinToString(", ")}")
        return try { JsonObject(mapOf<String, JsonElement>("ok" to JsonPrimitive(true)) + attention.feedback(nudgeId, outcome)) }
        catch (e: NoSuchElementException) { jsonOf("ok" to false, "error" to e.message) }
    }

    /** You opened an automation run's result: the nudge that carried it counts as opened. */
    fun runOpened(runId: String): JsonObject {
        val row = store.nudgeForRun(runId) ?: return jsonOf("ok" to false, "error" to "no nudge for that run")
        if (row.s("feedback").isNotBlank()) return jsonOf("ok" to true, "nudge" to row)
        return feedback(row.s("id"), "opened")
    }

    // ── the model's tools (`tools/tasks.py`) ────────────────────────────────

    private fun fmt(t: JsonObject): String {
        val mark = mapOf("done" to "x", "dismissed" to "-")[t.s("status")] ?: " "
        val due = t.d("due_at")?.let { " · due " + ProactiveText.dayTime(it, zone()) }.orEmpty()
        val kind = if (t.s("kind") == "task") "" else " [${t.s("kind").replace('_', ' ')}]"
        val detail = if (t.s("detail").isNotBlank()) " — ${t.s("detail").take(160)}" else ""
        return "[$mark] #${t.l("id")} (${t.s("status").replace('_', ' ')})$kind: ${t.s("title")}$due$detail"
    }

    private fun idOf(a: JsonObject): Long = a.l("id", -1).takeIf { it > 0 } ?: throw ToolError("a numeric task id is required")

    fun tools(): List<PhoneTool> {
        fun obj(vararg p: Pair<String, JsonObject>, required: List<String> = emptyList()) =
            jsonOf("type" to "object", "properties" to JsonObject(p.toMap()), "required" to required)
        fun t(type: String, d: String = "") = if (d.isEmpty()) jsonOf("type" to type) else jsonOf("type" to type, "description" to d)
        val idOnly = obj("id" to t("integer"), required = listOf("id"))
        return listOf(
            PhoneTool("add_task", "Add a task to the user's Tasks inbox. Set proposed=true when you are suggesting it yourself " +
                "(the user accepts or dismisses it); leave it false when the user asked for the task.",
                obj("title" to t("string"), "notes" to t("string"), "due" to t("string", "ISO date or date-time"), "proposed" to t("boolean"),
                    "draft" to t("string", "a ready-to-send draft"), required = listOf("title")), group = "tasks") { a ->
                val proposed = a.b("proposed")
                val task = try {
                    store.addTask(a.s("title"), detail = a.s("notes").trim(), status = if (proposed) "proposed" else "in_progress",
                        source = if (proposed) "agent" else "user", dueAt = ProactiveText.parseIsoDue(a.s("due"), zone()), draft = a.s("draft"))
                } catch (e: IllegalArgumentException) { throw ToolError(e.message ?: "invalid task") }
                "${if (proposed) "Proposed" else "Added"} task #${task.l("id")}: ${task.s("title")}"
            },
            PhoneTool("list_tasks", "List tasks (default: open ones). status: open | proposed | in_progress | waiting | done | dismissed; " +
                "kind: task | follow_up | commitment | draft.", obj("status" to t("string"), "kind" to t("string")), readOnly = true, group = "tasks") { a ->
                val st = a.s("status").trim().lowercase()
                val kind = a.s("kind").trim().lowercase().ifBlank { null }
                val items = if (st.isEmpty() || st == "open") store.tasks(kind = kind, openOnly = true) else store.tasks(status = st, kind = kind)
                if (items.isEmpty()) "No tasks." else "Tasks:\n" + items.joinToString("\n") { fmt(it) }
            },
            PhoneTool("update_task", "Progress a task: status proposed | in_progress | waiting | dismissed, notes, draft, due. You can't mark " +
                "a task done — only the user can (complete_task asks them).",
                obj("id" to t("integer"), "status" to t("string"), "notes" to t("string"), "draft" to t("string"), "due" to t("string"),
                    required = listOf("id")), group = "tasks") { a ->
                val f = LinkedHashMap<String, Any?>()
                if (a.s("status").isNotBlank()) f["status"] = a.s("status").trim().lowercase()
                if ("notes" in a) f["detail"] = a.s("notes")
                if ("draft" in a) f["draft"] = a.s("draft")
                if ("due" in a) f["due_at"] = ProactiveText.parseIsoDue(a.s("due"), zone())
                try { "Updated " + fmt(store.updateTask(idOf(a), false, f)) }
                catch (e: TaskDoneByAgent) { throw ToolError("Only the user marks a task done. Ask them, or use complete_task — it asks them to approve.") }
                catch (e: NoSuchElementException) { throw ToolError(e.message ?: "no such task") }
                catch (e: IllegalArgumentException) { throw ToolError(e.message ?: "invalid") }
            },
            PhoneTool("complete_task", "Mark a task done. Asks the user to approve — only they mark tasks done.", idOnly,
                destructive = true, group = "tasks") { a ->
                // Destructive: this only runs once the user approved it — their say-so.
                val task = try { store.updateTask(idOf(a), true, mapOf("status" to "done")) } catch (e: NoSuchElementException) { throw ToolError(e.message ?: "no such task") }
                "Completed task #${task.l("id")}: ${task.s("title")}"
            },
            PhoneTool("remove_task", "Delete a task by id (asks the user first).", idOnly, destructive = true, group = "tasks") { a ->
                val id = idOf(a)
                if (!store.deleteTask(id)) throw ToolError("no task with id $id")
                "Removed task #$id."
            },
            PhoneTool("propose_action", "Draft an action for the user to approve with one tap instead of doing it: e.g. a reply email " +
                "(tool gmail_send with its args). It waits in Tasks; nothing runs until the user approves, unless they set its category to run on its own.",
                obj("title" to t("string"), "tool" to t("string", "the tool to run on approve"), "args" to t("object"),
                    "why" to t("string"), "draft" to t("string", "the text to show (e.g. the email body)"), "category" to t("string"),
                    required = listOf("title", "tool")), group = "tasks") { a ->
                val title = a.s("title").trim(); val tool = a.s("tool").trim()
                if (title.isEmpty() || tool.isEmpty()) throw ToolError("title and tool are required")
                val task = store.addTask(title, detail = a.s("why").trim(), kind = "draft", status = "waiting", source = "agent",
                    category = a.s("category").trim().lowercase(), draft = a.s("draft"), action = jsonOf("tool" to tool, "args" to a.o("args")))
                var note = "It waits in Tasks for the user's one-tap approve."
                try {
                    val out = onDraft(task, watched = !agent.anyUnattended())
                    if (out.b("ran")) note = "Its category is set to run on its own: ${out.s("result").ifBlank { "done" }}"
                } catch (e: CancellationException) { throw e } catch (e: Exception) { note += " (auto-run failed: ${e.message})" }
                "Drafted #${task.l("id")}: $title. $note"
            },
        )
    }

    companion object {
        private const val K_DAILY = "proactive_daily"
    }
}

/** The `/api/proactivity` and `/api/tasks` routes on the phone (Phase 25.4), the server's paths and shapes. */
class ProactiveRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    override suspend fun handle(r: DeviceRequest): JsonObject? {
        val s = r.seg
        val p = agent.proactive
        if (s.firstOrNull() == "proactivity") return when {
            s.size == 1 && r.method == "GET" -> p.overviewStatus()
            s.size == 1 && r.method in setOf("PUT", "POST") -> p.saveSettings(r.body)
            s.size == 4 && s[1] == "nudges" && s[3] == "feedback" && r.method == "POST" -> p.feedback(s[2], r.body.s("outcome"))
            s.size == 2 && s[1] == "focus" && r.method == "POST" -> {
                val minutes = r.body.d("minutes") ?: 0.0
                p.attention.setFocus(r.body.b("on"), if (r.body.b("on") && minutes > 0) System.currentTimeMillis() / 1000.0 + minutes * 60 else null)
                jsonOf("ok" to true, "focus" to p.attention.focusActive())
            }
            // The phone reads its own Do Not Disturb; this only reports it back.
            s.size == 2 && s[1] == "device" && r.method == "POST" ->
                jsonOf("ok" to true, "focus" to p.attention.focusActive(), "focus_source" to p.attention.focusSource())
            s.size == 4 && s[1] == "runs" && s[3] == "opened" && r.method == "POST" -> p.runOpened(s[2])
            s.size == 3 && s[1] == "brief" && s[2] == "latest" && r.method == "GET" ->
                jsonOf("brief" to p.store.nudges(limit = 1, source = "brief").firstOrNull())
            s.size == 3 && s[1] == "weights" && s[2] == "reset" && r.method == "POST" -> {
                p.store.resetWeights(r.body.s("category").ifBlank { null })
                jsonOf("ok" to true, "weights" to p.attention.weights())
            }
            s.size == 2 && s[1] == "brief" && r.method == "POST" -> {
                val slot = r.body.s("slot").ifBlank { "morning" }
                if (slot !in setOf("morning", "evening")) jsonOf("ok" to false, "error" to "slot must be morning or evening")
                else JsonObject(mapOf<String, JsonElement>("ok" to JsonPrimitive(true)) + p.runBrief(slot))
            }
            else -> null
        }
        if (s.firstOrNull() != "tasks") return null
        val id = s.getOrNull(1)?.toLongOrNull()
        return when {
            s.size == 1 && r.method == "GET" -> p.overview(r.q("status"), r.q("kind"))
            s.size == 1 && r.method == "POST" -> try {
                jsonOf("ok" to true, "task" to p.store.addTask(r.body.s("title"), detail = r.body.s("detail"), status = "in_progress",
                    source = "user", dueAt = ProactiveText.parseIsoDue(r.body.s("due"), ZoneId.systemDefault())))
            } catch (e: IllegalArgumentException) { jsonOf("ok" to false, "error" to e.message) }
            s.size == 2 && id != null && r.method in setOf("PATCH", "POST") -> {
                val f = LinkedHashMap<String, Any?>()
                for ((k, v) in r.body) {
                    if (k == "due") f["due_at"] = ProactiveText.parseIsoDue((v as? JsonPrimitive)?.content, ZoneId.systemDefault())
                    else f[k] = if (v is JsonPrimitive && v.isString) v.content else v
                }
                try { jsonOf("ok" to true, "task" to p.userUpdateTask(id, f)) }
                catch (e: NoSuchElementException) { throw ApiException(404, "no such task") }
                catch (e: IllegalArgumentException) { jsonOf("ok" to false, "error" to e.message) }
            }
            s.size == 3 && id != null && s[2] == "approve" && r.method == "POST" -> p.approveTask(id)
            s.size == 2 && id != null && r.method == "DELETE" -> jsonOf("ok" to p.store.deleteTask(id))
            else -> null
        }
    }
}

/** A nudge from the on-device agent as a notification: Useful / Not useful buttons, urgent ones heads-up (Phase 25.4). */
object DeviceNudges {
    /** The server id the feedback receiver and MainActivity read as "this phone's own agent". */
    const val SERVER_ID = "device"

    fun show(context: Context, title: String, body: String, metaJson: JsonObject): Boolean {
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return false
        val meta: NudgeMeta? = nudgeMeta(jsonOf("meta" to metaJson))
        val id = (System.currentTimeMillis() % 1_000_000).toInt()
        val open = Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
            .putExtra(MainActivity.EXTRA_ROUTE, Nudges.routeFor(meta))
        if (meta != null) open.putExtra(MainActivity.EXTRA_NUDGE, meta.nudgeId).putExtra(MainActivity.EXTRA_SERVER, SERVER_ID)
        val b = com.namma.agent.work.NudgeAlerts.builder(context, Nudges.channelFor(meta))
            .setContentTitle(title).setContentText(body.take(200)).setStyle(NotificationCompat.BigTextStyle().bigText(body.take(1500)))
            .setContentIntent(PendingIntent.getActivity(context, id, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            .setAutoCancel(true)
        if (meta != null) {
            b.addAction(0, "Useful", feedback(context, meta.nudgeId, "acted", id))
            b.addAction(0, "Not useful", feedback(context, meta.nudgeId, "not_useful", id))
            if (meta.timeSensitive) b.setPriority(NotificationCompat.PRIORITY_HIGH)
                .setCategory(if (meta.source == "reminder") NotificationCompat.CATEGORY_REMINDER else NotificationCompat.CATEGORY_EVENT)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
        }
        NotificationManagerCompat.from(context).notify(id, b.build())
        return true
    }

    private fun feedback(context: Context, nudgeId: String, outcome: String, notification: Int): PendingIntent {
        val i = Intent(context, NudgeFeedbackReceiver::class.java).setAction(NudgeAlerts.ACTION_FEEDBACK)
            .putExtra(NudgeAlerts.EXTRA_SERVER, SERVER_ID).putExtra(NudgeAlerts.EXTRA_NUDGE, nudgeId)
            .putExtra(NudgeAlerts.EXTRA_OUTCOME, outcome).putExtra(NudgeAlerts.EXTRA_NOTIFICATION, notification)
        return PendingIntent.getBroadcast(context, (nudgeId + outcome).hashCode(), i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }
}
