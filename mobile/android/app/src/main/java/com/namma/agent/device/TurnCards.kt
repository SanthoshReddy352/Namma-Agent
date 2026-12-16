package com.namma.agent.device

import kotlinx.coroutines.currentCoroutineContext
import kotlinx.serialization.json.JsonObject
import kotlin.coroutines.AbstractCoroutineContextElement
import kotlin.coroutines.CoroutineContext

/**
 * Embedded windows in a reply (owner request 2026-12-15): a tool on the phone can
 * attach a card — a route on a map, a place, a UPI payment, a lesson question — that
 * the chat shows at the end of the reply as a fenced block (```route {json}```), the
 * same way the server's `question` and `secret` cards arrive. The model never writes
 * the card; it only reads the tool's one-line summary.
 *
 * A turn installs one [TurnCards] in its coroutine context; tool handlers call
 * [attachCard] from inside it. Outside a turn (a test, a sub-agent) the card is
 * dropped and the tool's text still says what it found.
 */
class TurnCards : AbstractCoroutineContextElement(Key) {
    companion object Key : CoroutineContext.Key<TurnCards> {
        /** The fence languages the chat renders as cards. */
        val LANGS = setOf("route", "place", "payment", "checkout", "question")

        private val FENCE = Regex("```(" + LANGS.joinToString("|") + ")\\n(.*?)\\n```", RegexOption.DOT_MATCHES_ALL)

        fun fence(lang: String, json: JsonObject): String = "```$lang\n$json\n```"

        /**
         * A saved reply as the model should read it next turn: each card becomes one
         * short line, so a map's polyline or a question's answer key never goes back in.
         */
        fun forModel(content: String): String = FENCE.replace(content) { m ->
            val body = m.groupValues[2]
            val label = Regex("\"(?:title|label|prompt)\"\\s*:\\s*\"([^\"]{0,80})").find(body)?.groupValues?.get(1).orEmpty()
            "[${m.groupValues[1]} card shown${if (label.isNotBlank()) ": $label" else ""}]"
        }
    }

    private val cards = mutableListOf<Pair<String, JsonObject>>()

    @Synchronized fun add(lang: String, json: JsonObject) {
        require(lang in LANGS) { "unknown card $lang" }
        // The same card twice in one reply (a retried call) shows once.
        if (cards.none { it.first == lang && it.second == json }) cards += lang to json
    }

    @Synchronized fun isEmpty() = cards.isEmpty()

    /** Every card of this turn, as fences to append after the reply's text. */
    @Synchronized fun fences(): String = cards.joinToString("\n\n") { (lang, json) -> fence(lang, json) }
}

/** Attach a card to the reply this tool call belongs to. False outside a turn. */
suspend fun attachCard(lang: String, json: JsonObject): Boolean {
    val sink = currentCoroutineContext()[TurnCards] ?: return false
    sink.add(lang, json)
    return true
}

/** The reply text plus this turn's cards (blank line between). */
internal fun withCards(content: String, cards: TurnCards): String =
    if (cards.isEmpty()) content else content.trimEnd() + "\n\n" + cards.fences()
