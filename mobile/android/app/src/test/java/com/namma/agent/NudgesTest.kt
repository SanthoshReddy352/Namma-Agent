package com.namma.agent

import com.namma.agent.data.Nudges
import com.namma.agent.data.groupTasks
import com.namma.agent.data.nudgeMeta
import com.namma.agent.ui.screens.briefIsFresh
import com.namma.agent.ui.screens.dueLabel
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Phase 20 on the phone: nudge meta, channels, speaking, DND and task groups. */
class NudgesTest {
    private fun j(s: String): JsonObject = Json.parseToJsonElement(s).jsonObject

    @Test fun readsANudgesMetaAndIgnoresPlainMessages() {
        val m = nudgeMeta(j("""{"id":3,"kind":"nudge","meta":{"nudge_id":"n1","source":"watcher","category":"watcher",
            "why":"score 0.5","time_sensitive":true,"task_id":null}}"""))!!
        assertEquals("n1", m.nudgeId)
        assertTrue(m.timeSensitive)
        assertNull(m.taskId)
        assertNull(nudgeMeta(j("""{"id":4,"kind":"message"}""")))
        assertNull(nudgeMeta(j("""{"id":5,"meta":{"nudge_id":""}}""")))
        assertEquals(7L, nudgeMeta(j("""{"meta":{"nudge_id":"x","task_id":7}}"""))!!.taskId)
    }

    @Test fun timeSensitiveNudgesGetTheLockScreenChannel() {
        val urgent = nudgeMeta(j("""{"meta":{"nudge_id":"a","time_sensitive":true}}"""))
        val calm = nudgeMeta(j("""{"meta":{"nudge_id":"b","time_sensitive":false,"category":"follow_up"}}"""))
        assertEquals(Nudges.CHANNEL_TIME_SENSITIVE, Nudges.channelFor(urgent))
        assertEquals(Nudges.CHANNEL_MESSAGES, Nudges.channelFor(calm))
        assertEquals(Nudges.CHANNEL_MESSAGES, Nudges.channelFor(null))
        assertEquals("tasks", Nudges.routeFor(calm))
        assertEquals("inbox", Nudges.routeFor(urgent))
    }

    @Test fun speaksOnlyUrgentNudgesAndOnlyInPrivate() {
        val urgent = nudgeMeta(j("""{"meta":{"nudge_id":"a","time_sensitive":true}}"""))
        val calm = nudgeMeta(j("""{"meta":{"nudge_id":"b"}}"""))
        assertTrue(Nudges.shouldSpeak(urgent, enabled = true, privateAudio = true, car = false))
        assertTrue(Nudges.shouldSpeak(urgent, enabled = true, privateAudio = false, car = true))
        assertFalse(Nudges.shouldSpeak(urgent, enabled = true, privateAudio = false, car = false))   // the speaker
        assertFalse(Nudges.shouldSpeak(urgent, enabled = false, privateAudio = true, car = false))
        assertFalse(Nudges.shouldSpeak(calm, enabled = true, privateAudio = true, car = true))
        assertTrue(Nudges.isPrivateAudio(listOf(2, 8)))             // speaker + A2DP earbuds
        assertTrue(Nudges.isPrivateAudio(listOf(26)))               // BLE headset
        assertFalse(Nudges.isPrivateAudio(listOf(2, 27)))           // speaker + BLE speaker
        assertEquals("Leave by 9:20. Standup at 10", Nudges.spokenText("Leave by 9:20", "\n  Standup at 10\nmore"))
    }

    @Test fun dndIsAnyFilterButAll() {
        assertFalse(Nudges.isDnd(1))     // INTERRUPTION_FILTER_ALL
        assertFalse(Nudges.isDnd(0))     // unknown
        assertTrue(Nudges.isDnd(2))      // priority only
        assertTrue(Nudges.isDnd(3))      // none
        assertTrue(Nudges.isDnd(4))      // alarms
    }

    @Test fun groupsTasksLikeTheDesktop() {
        val g = groupTasks(listOf(
            j("""{"id":1,"kind":"draft","status":"waiting","action":{"tool":"gmail_send"}}"""),
            j("""{"id":2,"kind":"task","status":"proposed"}"""),
            j("""{"id":3,"kind":"commitment","status":"proposed"}"""),
            j("""{"id":4,"kind":"task","status":"in_progress"}"""),
            j("""{"id":5,"kind":"follow_up","status":"proposed","action":{"tool":"gmail_send"}}"""),
        ))
        assertEquals(listOf(1, 5), g.waiting.map { it["id"].toString().toInt() })
        assertEquals(1, g.proposed.size)
        assertEquals(1, g.commitments.size)
        assertEquals(1, g.inProgress.size)
    }

    @Test fun dueLabelsAndBriefFreshness() {
        val now = 1_800_000_000L
        assertEquals("", dueLabel(0, now))
        assertTrue(dueLabel(now - 3600, now).startsWith("overdue · "))
        assertTrue(dueLabel(now + 86400, now).startsWith("due "))
        assertTrue(briefIsFresh(j("""{"created_at":${now - 600}}"""), now))
        assertFalse(briefIsFresh(j("""{"created_at":${now - 15 * 3600}}"""), now))
        assertFalse(briefIsFresh(null, now))
    }
}
