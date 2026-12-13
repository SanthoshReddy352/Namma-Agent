package com.namma.agent.data

import kotlinx.serialization.json.JsonObject

/**
 * Phase 20 on the phone: what a scored nudge from the server carries, and the
 * small decisions made on it here (which channel, whether to speak it, whether
 * the phone is on Do Not Disturb). Pure, so it's unit-tested.
 */
data class NudgeMeta(
    val nudgeId: String,
    val source: String,
    val category: String,
    val why: String,
    val timeSensitive: Boolean,
    val taskId: Long?,
)

/** The `meta` of an inbox item, or null for a plain message. */
fun nudgeMeta(item: JsonObject): NudgeMeta? {
    val m = item["meta"] as? JsonObject ?: return null
    val id = m.s("nudge_id")
    if (id.isBlank()) return null
    val task = m.l("task_id", -1).takeIf { it > 0 }
    return NudgeMeta(id, m.s("source"), m.s("category"), m.s("why"), m.b("time_sensitive"), task)
}

object Nudges {
    /** Ordinary messages, routines and briefs. */
    const val CHANNEL_MESSAGES = "agent_messages"
    /** Reminders and urgent nudges: heads-up and shown in full on the lock screen. */
    const val CHANNEL_TIME_SENSITIVE = "agent_time_sensitive"

    fun channelFor(meta: NudgeMeta?): String =
        if (meta?.timeSensitive == true) CHANNEL_TIME_SENSITIVE else CHANNEL_MESSAGES

    /** Where tapping the notification goes in the app. */
    fun routeFor(meta: NudgeMeta?): String = when {
        meta == null -> "inbox"
        meta.taskId != null || meta.category in setOf("follow_up", "commitment", "draft", "task", "bill") -> "tasks"
        else -> "inbox"
    }

    /** NotificationManager.INTERRUPTION_FILTER_*: 1 = all; 0 = unknown; 2..4 = some form of DND. */
    fun isDnd(interruptionFilter: Int): Boolean = interruptionFilter in 2..4

    /**
     * Speak a nudge only when it's time-sensitive, you allow it, and the sound
     * stays private: earbuds / a headset, or the car.
     */
    fun shouldSpeak(meta: NudgeMeta?, enabled: Boolean, privateAudio: Boolean, car: Boolean): Boolean =
        meta?.timeSensitive == true && enabled && (privateAudio || car)

    // AudioDeviceInfo.TYPE_*: wired headset 3, wired headphones 4, BT SCO 7,
    // BT A2DP 8, USB headset 22, hearing aid 23, BLE headset 26, BLE speaker 27 (not private).
    private val PRIVATE_OUTPUTS = setOf(3, 4, 7, 8, 22, 23, 26)

    fun isPrivateAudio(outputTypes: Collection<Int>): Boolean = outputTypes.any { it in PRIVATE_OUTPUTS }

    /** Text to speak: the title, then the body's first line. */
    fun spokenText(title: String, body: String): String {
        val first = body.lineSequence().map { it.trim() }.firstOrNull { it.isNotEmpty() }.orEmpty()
        return listOf(title.trim(), first.take(200)).filter { it.isNotEmpty() }.distinct().joinToString(". ")
    }
}

/** The Tasks screen's groups, like the web: what needs you first. */
data class TaskGroups(
    val waiting: List<JsonObject>,
    val proposed: List<JsonObject>,
    val commitments: List<JsonObject>,
    val inProgress: List<JsonObject>,
)

fun groupTasks(tasks: List<JsonObject>): TaskGroups {
    val waiting = mutableListOf<JsonObject>()
    val proposed = mutableListOf<JsonObject>()
    val commitments = mutableListOf<JsonObject>()
    val inProgress = mutableListOf<JsonObject>()
    for (t in tasks) {
        val status = t.s("status")
        when {
            t.s("kind") == "commitment" -> commitments += t
            status == "waiting" || (t["action"] is JsonObject && status != "in_progress") -> waiting += t
            status == "proposed" -> proposed += t
            else -> inProgress += t
        }
    }
    return TaskGroups(waiting, proposed, commitments, inProgress)
}
