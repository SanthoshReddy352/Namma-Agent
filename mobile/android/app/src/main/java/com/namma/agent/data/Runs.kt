package com.namma.agent.data

import kotlinx.serialization.json.JsonObject

/** One step of a sub-agent's live trail (delegation.py `_child_event`). */
data class TrailStep(val tool: String, val args: String, val status: String, val result: String)

/**
 * A sub-agent run (delegate_task child, nested child or background task), as the
 * server sends it in `subagent` events and `/api/runs` (DelegationManager.public).
 */
data class SubRun(
    val id: String,
    val parentId: String?,
    val kind: String,
    val name: String,
    val role: String,
    val goal: String,
    val status: String,
    val depth: Int,
    val currentTool: String,
    val steps: Int,
    val summary: String,
    val error: String,
    val persona: String,
    val trail: List<TrailStep>,
    val createdAt: String,
    val tokens: Int,
    val seconds: Double?,
    /** The budget it ran under: a token cap (0 = none) and a step limit (0 = unknown). */
    val maxTokens: Int = 0,
    val stepLimit: Int = 0,
    /** The saved id of the prompt that started it (groups it under that prompt). */
    val promptTurnId: String? = null,
    /** Phase 15.2: model rounds used (the limit counts these), why it stopped, its cost. */
    val rounds: Int = 0,
    val exitReason: String = "",
    val cost: Double? = null,
    val resumedFrom: String? = null,
) {
    val active: Boolean get() = status == "queued" || status == "running"
}

fun parseRun(o: JsonObject): SubRun? {
    val id = o.s("id")
    if (id.isBlank()) return null
    val meta = o.o("meta")
    val stats = meta.o("stats")
    return SubRun(
        id = id,
        parentId = o.sOrNull("parent_id")?.ifBlank { null },
        kind = o.s("kind"),
        name = o.s("name").ifBlank { o.s("role").ifBlank { "Sub-agent" } },
        role = o.s("role"),
        goal = o.s("goal"),
        status = o.s("status").ifBlank { "queued" },
        depth = o.i("depth"),
        currentTool = o.s("current_tool"),
        steps = o.i("steps"),
        summary = o.s("summary"),
        error = o.s("error"),
        persona = meta.o("persona").s("name"),
        trail = meta.objs("trail").map { TrailStep(it.s("tool"), it.s("args"), it.s("status"), it.s("result")) },
        createdAt = o.s("created_at"),
        tokens = stats.i("tokens"),
        seconds = stats.d("seconds"),
        maxTokens = stats.i("max_tokens"),
        stepLimit = meta.i("step_limit"),
        promptTurnId = meta.s("prompt_turn_id").ifBlank { o.s("prompt_turn_id") }.ifBlank { null },
        rounds = stats.i("rounds"),
        exitReason = o.s("exit_reason"),
        cost = stats.d("cost"),
        resumedFrom = meta.s("resumed_from").ifBlank { null },
    )
}

/** 1234 → "1.2K", like RunsPanel.jsx fmtTok. */
fun fmtTok(n: Int): String = when {
    n >= 1_000_000 -> "%.1fM".format(n / 1e6)
    n >= 1_000 -> "%.1fK".format(n / 1e3)
    else -> n.toString()
}

/** "15 / 15 rounds · 1.2K tokens · $0.021 · budget 8K tokens · 15 rounds" — the run footer. */
fun runBudgetLine(r: SubRun): String {
    val bits = mutableListOf<String>()
    if (r.rounds > 0) bits += if (r.stepLimit > 0) "${r.rounds} / ${r.stepLimit} rounds" else "${r.rounds} rounds"
    if (r.tokens > 0) bits += "${fmtTok(r.tokens)} tokens"
    r.cost?.let { bits += if (it < 0.01) "$%.4f".format(it) else "$%.3f".format(it) }
    if (r.resumedFrom != null) bits += "resumed"
    val budget = listOfNotNull(r.maxTokens.takeIf { it > 0 }?.let { "${fmtTok(it)} tokens" }, r.stepLimit.takeIf { it > 0 }?.let { "$it rounds" })
    if (budget.isNotEmpty()) bits += "budget " + budget.joinToString(" · ")
    return bits.joinToString(" · ")
}

/** Parents first, each followed by its children (RunsPanel.jsx orderRuns). */
fun orderRuns(runs: List<SubRun>): List<SubRun> {
    val byParent = runs.groupBy { it.parentId ?: "" }
    val out = mutableListOf<SubRun>()
    val seen = HashSet<String>()
    fun walk(pid: String) {
        for (r in byParent[pid].orEmpty().sortedBy { it.createdAt }) {
            if (!seen.add(r.id)) continue
            out += r
            walk(r.id)
        }
    }
    walk("")
    runs.filter { it.id !in seen }.forEach { out += it }   // orphans (parent not in this chat) still show
    return out
}
