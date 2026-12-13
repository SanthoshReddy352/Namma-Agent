package com.namma.agent.data

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * Phase 17.7 — "Why was this allowed?": the action gate's record for one tool call
 * (agent.py `Decision.to_dict()`), turned into a headline and a few plain lines for
 * the chat's tool step and the automation run screen. Same wording as the web UI's
 * DecisionWhy.jsx.
 */
data class Why(val headline: String, val body: String, val outcome: String, val notable: Boolean)

private val LEVEL = mapOf(
    "auto" to "runs without asking",
    "only_when_asked" to "only when you asked",
    "ask" to "asks first",
    "never" to "never — hand to you",
)

fun decisionWhy(d: JsonObject?): Why? {
    if (d == null || d.isEmpty()) return null
    val outcome = d.s("outcome")
    val asked = d.b("asked")
    val approved = (d["approved"] as? JsonPrimitive)?.content?.toBooleanStrictOrNull()
    val headline = when {
        d.b("canary") -> "Blocked: security marker in the call"
        d.s("hard_block").isNotBlank() -> "Blocked: always handed to you"
        outcome == "ask" && asked && approved == true -> "You approved it"
        outcome == "ask" && asked && approved == false -> "You declined it"
        outcome == "ask" -> "Not run: needed your OK"
        outcome == "block" -> "Blocked"
        else -> "Allowed"
    }
    val rule = d.o("rule")
    val taint = d.objs("taint")
    val lines = buildList {
        d.s("level").takeIf { it.isNotBlank() }?.let { add("Level: ${LEVEL[it] ?: it}") }
        d.s("reason").takeIf { it.isNotBlank() }?.let { add(it) }
        d.s("quote").takeIf { it.isNotBlank() }?.let { add("Your words: “$it”") }
        if (taint.isNotEmpty()) add("From untrusted content: " + taint.joinToString(", ") {
            "${it.s("value")} (${it.s("kind")}, from ${it.s("source")})"
        })
        rule.s("id").takeIf { it.isNotBlank() }?.let { add("Rule: $it" + if (rule.b("builtin")) " (built-in)" else "") }
    }
    val notable = outcome != "allow" || d.s("quote").isNotBlank() || taint.isNotEmpty() ||
        (rule.s("id").isNotBlank() && !rule.b("builtin"))
    return Why(headline, lines.joinToString("\n"), outcome, notable)
}

/** The Rules screen's level names (Settings → Rules on the web). */
val LEVEL_LABEL = mapOf(
    "auto" to "Run without asking",
    "only_when_asked" to "Only when I asked",
    "ask" to "Ask me",
    "never" to "Never — hand to me",
)

/** One rule's match, in a line: "gmail_send · to *@family.example · up to 500". */
fun ruleSummary(r: JsonObject): String = buildList {
    r.s("tool").takeIf { it.isNotBlank() }?.let { add(it) }
    r.s("connector").takeIf { it.isNotBlank() }?.let { add("connector $it") }
    r.s("domain").takeIf { it.isNotBlank() }?.let { add("on $it") }
    r.s("recipient").takeIf { it.isNotBlank() }?.let { add("to $it") }
    r.d("amount_max")?.let { add("up to ${fmtAmount(it)}") }
    r.d("amount_min")?.let { add("from ${fmtAmount(it)}") }
}.joinToString(" · ").ifBlank { "everything" }

private fun fmtAmount(v: Double) = if (v % 1.0 == 0.0) v.toLong().toString() else v.toString()
