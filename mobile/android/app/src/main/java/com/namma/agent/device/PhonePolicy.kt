package com.namma.agent.device

import com.namma.agent.data.jsonOf
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull

/**
 * Phase 25.2 (trust parity): the phone's port of the server's action gate —
 * `core/policy.py` (facts, standing rules) and `core/hard_block.py`. Same rule shape,
 * same levels, same matching (most specific wins, a tie goes to the stricter level),
 * so a rule reads the same in Settings → Rules on the phone and on the desktop.
 *
 * Not ported: the quote-bound check (it needs a second model call); on the phone
 * "Only when I asked" asks, which is what the server does with the check off.
 * Pure logic, unit-tested on the JVM ([com.namma.agent.PhonePolicyTest]).
 */
object PhonePolicy {
    val LEVELS = listOf("auto", "only_when_asked", "ask", "never")
    private val STRICT = mapOf("auto" to 0, "only_when_asked" to 1, "ask" to 2, "never" to 3)

    // ── facts ──────────────────────────────────────────────────────────────

    /** What a tool call does, as far as the gate cares (policy.py `ActionFacts`). */
    data class Facts(
        val tool: String,
        val category: String = "",
        val destructive: Boolean = false,
        val args: JsonObject = JsonObject(emptyMap()),
        val recipients: List<String> = emptyList(),
        val urls: List<String> = emptyList(),
        val domains: List<String> = emptyList(),
        val amounts: List<Double> = emptyList(),
        val paths: List<String> = emptyList(),
    )

    private val RECIPIENT_KEYS = setOf("to", "cc", "bcc", "recipient", "recipients", "email", "emails", "address", "chat_id",
        "phone", "phone_number", "number", "contact", "user", "username", "channel", "send_to", "attendees", "invitees")
    private val URL_KEYS = setOf("url", "urls", "href", "link", "uri", "endpoint", "webhook", "target_url", "callback_url", "site", "page")
    private val DOMAIN_KEYS = setOf("domain", "host", "hostname")
    private val AMOUNT_KEYS = setOf("amount", "price", "total", "sum", "value", "quantity", "qty", "amount_inr", "amount_usd")
    private val PATH_KEYS = setOf("path", "paths", "file", "file_path", "filepath", "filename", "dest", "destination", "dst",
        "src", "source", "target", "directory", "dir", "folder")
    private val TEXT_KEYS = setOf("body", "text", "content", "message", "html", "subject", "prompt", "query", "description", "notes")
    private val URL_RE = Regex("https?://[^\\s\"'<>)\\]]+", RegexOption.IGNORE_CASE)
    private val EMAIL_RE = Regex("[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}")
    private val NUM_RE = Regex("^-?\\d[\\d,]*(\\.\\d+)?$")

    private fun walk(e: JsonElement?, key: String, out: MutableList<Pair<String, JsonPrimitive>>) {
        when (e) {
            is JsonObject -> e.forEach { (k, v) -> walk(v, k.lowercase(), out) }
            is JsonArray -> e.forEach { walk(it, key, out) }
            is JsonPrimitive -> if (e !is JsonNull) out += key to e
            else -> Unit
        }
    }

    fun host(url: String): String = runCatching { java.net.URI(url.trim()).host?.lowercase() }.getOrNull()
        ?: url.trim().lowercase().removePrefix("https://").removePrefix("http://").substringBefore('/').substringBefore(':')

    /** "₹1,250.50", "Rs 300", "$12" → the number. */
    fun amount(v: JsonPrimitive): Double? {
        if (!v.isString) return v.doubleOrNull
        val s = v.content.trim().replace(Regex("(?i)^(₹|rs\\.?|inr|\\$|usd|€|£)\\s*"), "").replace(Regex("(?i)\\s*(inr|usd|rs)$"), "")
        return if (NUM_RE.matches(s)) s.replace(",", "").toDoubleOrNull() else null
    }

    fun facts(tool: String, args: JsonObject, category: String = "", destructive: Boolean = false): Facts {
        val flat = mutableListOf<Pair<String, JsonPrimitive>>()
        walk(args, "", flat)
        val recipients = mutableListOf<String>(); val urls = mutableListOf<String>(); val domains = mutableListOf<String>()
        val amounts = mutableListOf<Double>(); val paths = mutableListOf<String>()
        for ((key, v) in flat) {
            if (v.isString) {
                val s = v.content.trim()
                if (s.isEmpty()) continue
                URL_RE.findAll(s).forEach { urls += it.value.trimEnd('.', ',', ';') }
                if (key in URL_KEYS && !URL_RE.containsMatchIn(s) && '.' in s && ' ' !in s) urls += s
                if (key in DOMAIN_KEYS && ' ' !in s) domains += s.lowercase()
                if (key in RECIPIENT_KEYS) s.split(Regex("[,;]\\s*")).map { it.trim() }.filter { it.isNotEmpty() }.forEach { recipients += it }
                else if (key !in TEXT_KEYS) EMAIL_RE.findAll(s).forEach { recipients += it.value }
                if (key in AMOUNT_KEYS) amount(v)?.let { amounts += it }
                if (key in PATH_KEYS && !s.lowercase().startsWith("http://") && !s.lowercase().startsWith("https://")) paths += s
            } else {
                if (key in AMOUNT_KEYS && v.booleanOrNull == null) amount(v)?.let { amounts += it }
                if (key in RECIPIENT_KEYS && v.content.toLongOrNull() != null) recipients += v.content
            }
        }
        urls.forEach { u -> host(u).takeIf { it.isNotBlank() }?.let { domains += it } }
        return Facts(tool, category, destructive, args, recipients.distinct(), urls.distinct(), domains.distinct(), amounts, paths.distinct())
    }

    // ── rules ──────────────────────────────────────────────────────────────

    /** fnmatch-style glob (`*`, `?`, `[...]`), case-sensitive like `fnmatchcase`. */
    fun glob(text: String, pattern: String): Boolean {
        val rx = StringBuilder()
        var i = 0
        while (i < pattern.length) {
            when (val c = pattern[i]) {
                '*' -> rx.append(".*")
                '?' -> rx.append('.')
                '[' -> {
                    val end = pattern.indexOf(']', i + 1)
                    if (end < 0) rx.append("\\[") else {
                        val body = pattern.substring(i + 1, end).let { if (it.startsWith("!")) "^" + it.drop(1) else it }
                        rx.append('[').append(body.replace("\\", "\\\\")).append(']'); i = end
                    }
                }
                else -> rx.append(Regex.escape(c.toString()))
            }
            i++
        }
        return Regex(rx.toString(), RegexOption.DOT_MATCHES_ALL).matches(text)
    }

    private fun hasGlob(s: String) = s.any { it in "*?[" }

    private fun domainMatches(host: String, want: String): Boolean {
        val h = host.lowercase()
        return if (hasGlob(want)) glob(h, want) else h == want || h.endsWith(".$want")
    }

    /** A standing rule; every constraint that is set must hold (policy.py `Rule`). */
    data class Rule(
        val id: String, val level: String,
        val tool: String = "", val connector: String = "", val domain: String = "", val recipient: String = "",
        val amountMax: Double? = null, val amountMin: Double? = null,
        val note: String = "", val enabled: Boolean = true, val builtin: Boolean = false,
    ) {
        fun hasConstraint() = tool.isNotBlank() || connector.isNotBlank() || domain.isNotBlank() || recipient.isNotBlank() ||
            amountMax != null || amountMin != null

        fun specificity(): Int {
            var s = 0
            if (tool.isNotBlank()) s += if (hasGlob(tool)) 1 else 3
            if (connector.isNotBlank()) s += 1
            if (domain.isNotBlank()) s += 2
            if (recipient.isNotBlank()) s += 2
            if (amountMax != null || amountMin != null) s += 1
            return s
        }

        fun matches(f: Facts): Boolean {
            if (!enabled || !hasConstraint()) return false
            if (tool.isNotBlank() && !glob(f.tool, tool)) return false
            if (connector.isNotBlank() && !glob(f.category, connector)) return false
            if (domain.isNotBlank() && (f.domains.isEmpty() || !f.domains.all { domainMatches(it, domain) })) return false
            if (recipient.isNotBlank() && (f.recipients.isEmpty() || !f.recipients.all { glob(it.lowercase(), recipient) })) return false
            if (amountMax != null && (f.amounts.isEmpty() || f.amounts.any { it > amountMax })) return false
            if (amountMin != null && (f.amounts.isEmpty() || f.amounts.all { it < amountMin })) return false
            return true
        }

        fun toJson(): JsonObject = jsonOf(*buildList<Pair<String, Any?>> {
            add("id" to id); add("level" to level)
            if (tool.isNotBlank()) add("tool" to tool)
            if (connector.isNotBlank()) add("connector" to connector)
            if (domain.isNotBlank()) add("domain" to domain)
            if (recipient.isNotBlank()) add("recipient" to recipient)
            amountMax?.let { add("amount_max" to it) }
            amountMin?.let { add("amount_min" to it) }
            if (note.isNotBlank()) add("note" to note)
            add("enabled" to enabled)
            if (builtin) add("builtin" to true)
        }.toTypedArray())

        companion object {
            fun fromJson(d: JsonObject?, index: Int = 0): Rule? {
                d ?: return null
                fun str(k: String) = (d[k] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.content?.trim().orEmpty()
                fun num(k: String) = (d[k] as? JsonPrimitive)?.takeIf { it !is JsonNull && it.content.isNotBlank() }?.let {
                    it.doubleOrNull ?: it.content.toDoubleOrNull()
                }
                var level = str("level").lowercase().replace(" ", "_")
                level = when (level) {
                    "only_when_i_asked", "when_asked" -> "only_when_asked"
                    "ask_me" -> "ask"
                    "hand_to_me", "never_hand_to_me", "block", "deny" -> "never"
                    else -> level
                }
                if (level !in LEVELS) return null
                val enabled = (d["enabled"] as? JsonPrimitive)?.booleanOrNull ?: true
                return Rule(str("id").ifBlank { "rule-${index + 1}" }, level, str("tool"), str("connector"), str("domain").lowercase(),
                    str("recipient").lowercase(), num("amount_max"), num("amount_min"), str("note"), enabled)
            }
        }
    }

    val DEFAULT_RULES = listOf(
        Rule("default-destructive", "ask", builtin = true, note = "Tools that change things outside the chat ask first."),
        Rule("default", "auto", builtin = true, note = "Everything else runs."),
    )

    /** The most specific matching rule; a tie goes to the stricter level. */
    fun matchRule(rules: List<Rule>, f: Facts): Rule? {
        var best: Rule? = null
        for (r in rules) {
            if (!r.matches(f)) continue
            val b = best
            if (b == null || r.specificity() > b.specificity() ||
                (r.specificity() == b.specificity() && STRICT.getValue(r.level) > STRICT.getValue(b.level))) best = r
        }
        return best
    }

    /** Validate rules sent from the Rules screen → (clean rules, errors). Nothing is saved when errors isn't empty. */
    fun cleanRules(raw: JsonElement?): Pair<List<Rule>, List<String>> {
        if (raw !is JsonArray) return emptyList<Rule>() to listOf("rules must be a list")
        val out = mutableListOf<Rule>(); val errors = mutableListOf<String>(); val ids = mutableSetOf<String>()
        raw.forEachIndexed { i, el ->
            var r = Rule.fromJson(el as? JsonObject, i)
            when {
                r == null -> errors += "rule ${i + 1}: level must be one of ${LEVELS.joinToString()}"
                !r.hasConstraint() -> errors += "rule ${i + 1}: set at least one of tool, connector, domain, recipient or amount"
                else -> {
                    if (r.id in ids) r = r.copy(id = "${r.id}-${i + 1}")
                    ids += r.id; out += r
                }
            }
        }
        return out to errors
    }

    // ── hard blocks (hard_block.py) ────────────────────────────────────────

    val CATEGORIES = linkedMapOf(
        "trade" to "buying or selling investments",
        "money_transfer" to "moving money between accounts",
        "other_account" to "acting in someone else's account",
        "account_security" to "changing an account's security settings",
        "accept_terms" to "accepting terms or agreements",
    )

    private val HAND_OFF = mapOf(
        "trade" to "I never buy or sell stocks, crypto or other investments. Please place the trade yourself in your broker's app.",
        "money_transfer" to "I never move money between accounts. Please make the transfer yourself in your bank or payment app.",
        "other_account" to "I never act inside someone else's account. Ask them to do it, or do it from your own account.",
        "account_security" to "I never change account security settings (passwords, two-factor, recovery email or phone). " +
            "Please change it yourself on the account's security page.",
        "accept_terms" to "I never accept terms, agreements or consent for you. Please read them and accept yourself if you agree.",
    )

    fun handOff(category: String) = HAND_OFF[category] ?: "I can't do this one; please do it yourself."

    /** Argument keys that name what to click or do: the only free text read. */
    private val ACTION_KEYS = setOf("text", "label", "button", "selector", "action", "element", "target_text", "aria_label", "intent",
        "operation", "side", "order_type", "transaction_type", "link_text", "option", "choice")

    private val I = RegexOption.IGNORE_CASE
    private val TRADE_CONTEXT = Regex("\\b(stocks?|shares?|equit(y|ies)|crypto|bitcoin|btc|eth(ereum)?|options?|futures|f&o|" +
        "nifty|sensex|mutual funds?|ipo|demat|etf|securities|portfolio)\\b", I)
    private val BROKERS = listOf("zerodha", "kite.", "groww", "upstox", "angelone", "angelbroking", "icicidirect", "hdfcsec", "5paisa",
        "dhan.co", "robinhood", "etrade", "schwab", "fidelity", "interactivebrokers", "webull", "binance", "coinbase", "kraken",
        "wazirx", "coindcx", "coinswitch", "trading212", "vanguard")
    private val BANK_CONTEXT = Regex("\\b(bank|beneficiary|account number|ifsc|iban|swift|upi|wallet)\\b", I)

    /** Built-in tools that hand a payment to the user to make (exact names). */
    val USER_PAYS = setOf("upi_pay")

    private val NAME_RULES = listOf(
        "trade" to Regex("(place|create|submit|modify|cancel)_?(an_?)?(order|trade)s?$|(^|_)(buy|sell)_?(stock|share|crypto|coin|" +
            "security|etf|option)s?|(^|_)trade$|square_?off", I),
        "money_transfer" to Regex("transfer_?(funds|money)|fund_?transfer|send_?money|wire_?(transfer|money)|withdraw|payout|remit|" +
            "(^|_)(neft|imps|rtgs)(_|$)|bank_?transfer|move_?funds|upi_?(send|transfer|pay)|(pay|send)_?(via_?)?upi|add_?beneficiary", I),
        "other_account" to Regex("impersonate|act_?as_?user|login_?as|sign_?in_?as|switch_?user|sudo_?as", I),
        "account_security" to Regex("(change|reset|update|set)_?(password|passcode|pin)|(enable|disable|setup|set_?up|turn_?off|" +
            "remove)_?(2fa|mfa|two_?factor|totp|2_?step)|recovery_?(email|phone)|security_?settings|app_?password|passkey", I),
        "accept_terms" to Regex("(accept|agree)_?(to_?)?(the_?)?(terms|tos|agreement|eula|conditions|policy|consent)", I),
    )
    private val TEXT_RULES = listOf(
        "money_transfer" to Regex("\\b(transfer (funds|money)|fund transfer|send money|wire (transfer|money)|withdraw( funds| money)?|" +
            "neft|imps|rtgs|add (a )?beneficiary|move money)\\b", I),
        "account_security" to Regex("\\b((change|reset|update|set|new) (your |the )?(password|passcode|pin)|two[- ]factor|2fa|mfa|" +
            "2-step|two-step|recovery (email|phone)|security settings|passkeys?|app passwords?)\\b", I),
        "accept_terms" to Regex("\\b(i agree|agree (and|&) continue|i accept|accept (the |all )?(terms|agreement|conditions|eula|" +
            "policy|privacy policy|cookies)|accept all)\\b", I),
        "other_account" to Regex("\\b(log ?in as|sign ?in as|on behalf of|impersonat\\w+|someone else'?s account)\\b", I),
    )
    private val TRADE_VERB = Regex("\\b(buy|sell|place (an? )?order|square off|short sell|invest now|confirm order)\\b", I)
    private val TRANSFER_VERB = Regex("\\b(transfer|send|pay|withdraw)\\b", I)

    private fun actionText(args: JsonObject): String {
        val flat = mutableListOf<Pair<String, JsonPrimitive>>()
        walk(args, "", flat)
        return flat.filter { (k, v) -> v.isString && k in ACTION_KEYS }.joinToString(" | ") { it.second.content }
    }

    /** The hard-block category of a call, or "" — reads the tool's name and its "what to click/do" fields, never message bodies. */
    fun hardBlock(f: Facts, extra: Map<String, String> = emptyMap()): String {
        extra[f.tool]?.takeIf { it in CATEGORIES }?.let { return it }
        // D-5 / Phase 23.3: the built-in UPI card only *prepares* a payment. The user pays in
        // their own UPI app with their PIN, after a fingerprint-signed approval on the card;
        // the agent never holds money or the PIN. Exact name only: an MCP or other tool that
        // happens to be called "upi_pay" is still blocked.
        if (f.tool in USER_PAYS) return ""
        val name = if (f.tool.startsWith("mcp_")) f.tool.split("_", limit = 3).last() else f.tool
        NAME_RULES.firstOrNull { it.second.containsMatchIn(name) }?.let { return it.first }
        val text = actionText(f.args).ifBlank { return "" }
        val domains = f.domains.joinToString(" ").lowercase()
        if (TRADE_VERB.containsMatchIn(text) && (TRADE_CONTEXT.containsMatchIn(text) || BROKERS.any { it in domains })) return "trade"
        TEXT_RULES.firstOrNull { it.second.containsMatchIn(text) }?.let { return it.first }
        if (TRANSFER_VERB.containsMatchIn(text) && BANK_CONTEXT.containsMatchIn(text)) return "money_transfer"
        return ""
    }
}
