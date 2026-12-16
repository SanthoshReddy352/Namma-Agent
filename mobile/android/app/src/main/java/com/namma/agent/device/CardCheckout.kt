package com.namma.agent.device

import com.namma.agent.data.ApiException
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.jsonOf
import com.namma.agent.data.s
import com.namma.agent.data.strings
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonObject
import java.net.URI
import java.security.SecureRandom
import java.util.Locale
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

/**
 * Phase 23.4 on the phone-only agent: guarded card checkout, Nod-style (D-5), the same
 * rules as the server's `core/checkout.py`. The agent only prepares a `checkout` card
 * with the shop's checkout link, the card's vault handle and the amount. From there it
 * is all code, on the user's screen:
 *
 * 1. **Preconditions** ([CardCheckouts.refuse]): card checkout switched on, this card and
 *    this shop turned on in Settings → Spending, the card allowed on the site, not a
 *    banking / wallet / crypto / trading site, HTTPS (a page on this phone may be http),
 *    inside the spending caps.
 * 2. The page opens in a WebView on the card; the payable amount and currency are **read
 *    from the page in code** and must equal the card's; a subscription stops it.
 * 3. **Fingerprint** over that exact payment (merchant, amount, currency, card) mints a
 *    single-use token ([CardCheckouts.authorize]); no tap fallback.
 * 4. The token opens the card once ([CardCheckouts.openCard]); number, expiry and name
 *    are filled, "save card" unticked; the **CVC** is typed by the user in a secure
 *    field, used once, never stored.
 * 5. The amount is read again just before Pay.
 * 6. **OTP**: the sealed reader ([SealedOtp]) picks the bank's code from this payment's
 *    window of bank messages on this phone; or the user types it themselves.
 * 7. The order page's result and order id land in the ledger.
 */
object CheckoutRules {
    /** Payment providers whose card fields live in their own frame. */
    val PROVIDERS = listOf("stripe.com", "razorpay.com", "braintreegateway.com", "adyen.com", "checkout.com", "juspay.in",
        "cashfree.com", "payu.in", "ccavenue.com", "billdesk.com", "paypal.com")
    private val BLOCKED = Regex("(bank|netbanking|wallet|crypto|coin|bitcoin|forex|trading|broker|demat|invest|mutualfund|zerodha|" +
        "groww|upstox|binance|wazirx|paytm|phonepe|mobikwik|freecharge|paypal|skrill|remitly|westernunion|wise\\.com|moneygram)",
        RegexOption.IGNORE_CASE)
    val RECURRING = Regex("\\b(subscri(be|ption)|auto[- ]?renew(al|s)?|recurring|billed (monthly|yearly|annually|every)|per month|" +
        "/\\s?mo(nth)?\\b|every month|standing instruction|e-?mandate|autopay)\\b", RegexOption.IGNORE_CASE)
    /** A shop on this phone itself (a test shop through `adb reverse`): the only pages that may be plain http. */
    val TEST_HOSTS = setOf("localhost", "127.0.0.1")
    private val TWO_PART_SUFFIX = setOf("co.in", "org.in", "net.in", "ac.in", "gov.in", "firm.in", "gen.in", "ind.in",
        "co.uk", "org.uk", "ac.uk", "com.au", "net.au", "co.jp", "co.nz", "com.sg", "com.br", "co.za")

    fun host(url: String): String = runCatching { URI(url.trim()).host?.lowercase(Locale.US) }.getOrNull().orEmpty()
    fun isTestHost(url: String): Boolean = host(url) in TEST_HOSTS

    /** The site a page belongs to (its registrable domain): `www.shop.amazon.in` → `amazon.in`. */
    fun merchantOf(urlOrHost: String): String {
        val raw = urlOrHost.trim().lowercase(Locale.US)
        val h = (if ("://" in raw) host(raw) else raw.substringBefore('/').substringBefore(':')).removePrefix("www.")
        if (h.isBlank() || h in TEST_HOSTS || h.all { it.isDigit() || it == '.' }) return h
        val parts = h.split('.').filter { it.isNotBlank() }
        if (parts.size <= 2) return parts.joinToString(".")
        val keep = if (parts.takeLast(2).joinToString(".") in TWO_PART_SUFFIX) 3 else 2
        return parts.takeLast(keep).joinToString(".")
    }

    fun blocked(merchant: String): Boolean = BLOCKED.containsMatchIn(merchant)
    fun isProvider(host: String): Boolean = PROVIDERS.any { host == it || host.endsWith(".$it") }

    /** WebView origin rules for the in-page helper: the shop's own origin and the providers' frames only. */
    fun originRules(url: String): Set<String> {
        val u = URI(url.trim())
        val port = if (u.port > 0) ":${u.port}" else ""
        return setOf("${u.scheme.lowercase(Locale.US)}://${u.host.lowercase(Locale.US)}$port") +
            PROVIDERS.flatMap { listOf("https://$it", "https://*.$it") }
    }
}

/**
 * The sealed OTP reader (port of `core/sealed_otp.py`): pure code, no network, no tools.
 * Given the recent bank messages it returns only the digits, or throws [Error] saying
 * why (never with the code in it).
 */
object SealedOtp {
    class Error(message: String) : Exception(message)
    data class Msg(val from: String, val text: String, val ts: Double)
    data class Payment(val merchant: String, val amount: Double, val last4: String, val openedAt: Double,
                       val windowS: Double = 300.0, val senders: List<String> = emptyList())

    private val KEYWORD = Regex("(otp|one[\\s-]*time\\s*(password|pass\\s*code|code|pin)|verification code|secure code|passcode|" +
        "3d\\s*secure|authentication code)", RegexOption.IGNORE_CASE)
    private val DIGITS = Regex("(?<![\\d.,])(\\d{4,8})(?![\\d,]|\\.\\d)")
    private val AMOUNT = Regex("(?:rs\\.?|inr|₹|usd|\\$|eur|€)\\s*([0-9][0-9,]*(?:\\.\\d{1,2})?)", RegexOption.IGNORE_CASE)
    private val MERCHANT = Regex("\\b(?:at|to|for|on)\\s+([A-Za-z][A-Za-z0-9 .&'*-]{1,40}?)" +
        "(?=\\s+(?:on|is|of|for|with|using|valid|via|from|card)\\b|[.,;]|$)", RegexOption.IGNORE_CASE)
    private val MASK_LEAD = Regex("(x|\\*|ending( in)?\\s*|no\\.?\\s*)$")
    private val NOT_SHOP = Regex("\\b(card|account|a/c|xx|ending)\\b")
    private val FILLER = Regex("(txn|transaction|payment|purchase|online|your\\b.*|the\\b.*|a|an|use|login)")
    private val NUMBERISH = Regex("[\\d\\s/:-]+")

    /** Digits in text[from, to): a match may not run past [to] (like Python's endpos). */
    private fun digits(text: String, from: Int, to: Int) = DIGITS.findAll(text.substring(0, to.coerceAtMost(text.length)), from.coerceAtLeast(0)).toList()

    private fun code(text: String, last4: String): String? {
        fun ok(m: MatchResult): Boolean {
            val start = m.groups[1]!!.range.first
            val lead = text.substring((start - 8).coerceAtLeast(0), start).lowercase(Locale.US)
            return m.groupValues[1] != last4 && !MASK_LEAD.containsMatchIn(lead)
        }
        for (kw in KEYWORD.findAll(text)) {
            val end = kw.range.last + 1
            digits(text, end, end + 60).firstOrNull(::ok)?.let { return it.groupValues[1] }
            if (kw.range.first > 0) digits(text, kw.range.first - 40, kw.range.first).lastOrNull(::ok)?.let { return it.groupValues[1] }
        }
        return null
    }

    private fun amounts(text: String) = AMOUNT.findAll(text).mapNotNull { it.groupValues[1].replace(",", "").toDoubleOrNull() }.toList()

    fun read(messages: List<Msg>, p: Payment): String {
        val near = Regex("(?<!\\d)${Regex.escape(p.last4)}(?!\\d)")
        val candidates = messages.mapNotNull { m ->
            if (m.ts < p.openedAt - 30 || m.ts > p.openedAt + p.windowS) return@mapNotNull null
            val text = m.text.split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ")
            val sender = m.from.lowercase(Locale.US)
            val fromBank = (p.last4.isNotBlank() && near.containsMatchIn(text)) ||
                p.senders.any { it.isNotBlank() && it.lowercase(Locale.US) in sender }
            if (!fromBank || !KEYWORD.containsMatchIn(text)) null else m.ts to text
        }
        if (candidates.isEmpty()) throw Error("No OTP from the card's bank arrived for this payment yet.")
        val text = candidates.maxWith(compareBy<Pair<Double, String>> { it.first }.thenBy { it.second }).second
        val amounts = amounts(text)
        if (amounts.isNotEmpty() && amounts.none { Math.abs(it - p.amount) < 0.005 }) throw Error("The newest bank OTP is for a different amount; stopped.")
        val brand = p.merchant.lowercase(Locale.US).substringBefore('.')
        val shops = MERCHANT.findAll(text).map { it.groupValues[1].trim().lowercase(Locale.US) }.filter {
            !NOT_SHOP.containsMatchIn(it) && !FILLER.matches(it) && !AMOUNT.containsMatchIn(it) && !NUMBERISH.matches(it)
        }.toList()
        if (shops.isNotEmpty() && brand.isNotBlank() && shops.none { brand in it.replace(" ", "") })
            throw Error("The newest bank OTP names a different merchant; stopped.")
        val c = code(text, p.last4)
        if (c == null || (p.last4.isNotBlank() && c == p.last4)) throw Error("The bank's message has no readable OTP.")
        return c
    }
}

/** The card-checkout rows in the payment ledger, the approval, and the single-use token. */
class CardCheckouts(private val payments: Payments, private val vault: DeviceVault, private val verifier: ApprovalVerifier,
                    private val clock: () -> Long = System::currentTimeMillis) {
    class Card(val number: String, val expiry: String, val name: String) {
        val last4 get() = number.takeLast(4)
        override fun toString() = "Card(••$last4)"          // never the number in a log line
    }

    private val tokens = ConcurrentHashMap<String, Pair<String, Long>>()

    private fun cardMeta(handle: String) = vault.list().firstOrNull { it.s("handle") == handle }

    /** Every rule that must hold before the card is shown or filled, or null when allowed. */
    fun refuse(url: String, card: String, amount: Double, currency: String): String? {
        val caps = payments.caps()
        val merchant = CheckoutRules.merchantOf(url)
        val test = CheckoutRules.isTestHost(url)
        val meta = cardMeta(card)
        return when {
            merchant.isBlank() || !(url.startsWith("https://") || url.startsWith("http://")) -> "Give the shop's checkout page link (https://…)."
            !url.startsWith("https://") && !test -> "The checkout page isn't on HTTPS; card checkout won't run there."
            !caps.enabled -> "Payments are switched off on this phone (Settings → Spending)."
            !caps.cardCheckout -> "Card checkout is switched off (Settings → Spending)."
            CheckoutRules.blocked(merchant) -> "Card checkout never runs on banking, wallet, crypto or trading sites ($merchant)."
            meta == null || meta.s("type") != "card" -> "No card $card in the vault (vault_list shows the card handles)."
            card !in caps.cards -> "The card $card isn't turned on for card checkout (Settings → Spending)."
            merchant !in caps.cardMerchants -> "$merchant isn't on the card-checkout shop list (Settings → Spending)."
            !test && merchant !in meta.a("domains").strings().map { CheckoutRules.merchantOf(it) } ->
                "The card $card isn't allowed on $merchant (Vault → the card's sites)."
            !currency.equals("INR", ignoreCase = true) -> "Card checkout on this phone pays in rupees (INR) only."
            amount <= 0 -> "Give the amount shown on the checkout page."
            else -> caps.refuse(amount, merchant, payments.spent(), payments.spent(merchant))
        }
    }

    /** The agent's step: a `checkout` card (status pending). Nothing is opened or filled yet. */
    fun create(url: String, card: String, amount: Double, currency: String, items: List<String>, recurring: Boolean, sessionId: String): JsonObject {
        val rounded = Math.round(amount * 100) / 100.0
        val cur = currency.trim().ifBlank { "INR" }.uppercase(Locale.US)
        refuse(url.trim(), card.trim(), rounded, cur)?.let { throw ToolError("Card checkout can't run: $it") }
        val merchant = CheckoutRules.merchantOf(url)
        val row = jsonOf(
            "id" to UUID.randomUUID().toString().replace("-", "").take(16), "kind" to "card", "status" to "pending",
            "url" to url.trim(), "merchant" to merchant, "payee" to merchant, "card" to card.trim(),
            "last4" to cardMeta(card.trim())?.s("last4").orEmpty(), "amount" to rounded, "currency" to cur,
            "items" to items.map { it.take(80) }.take(10), "recurring" to recurring, "session_id" to sessionId, "created" to clock() / 1000.0,
        )
        payments.save(row)
        return row
    }

    fun get(id: String): JsonObject = payments.get(id)?.takeIf { it.s("kind") == "card" } ?: throw ApiException(404, "No such card checkout.")

    private fun action(row: JsonObject) = jsonOf("kind" to "card_checkout", "id" to row.s("id"), "merchant" to row.s("merchant"),
        "amount" to Upi.amount(row.d("amount") ?: 0.0), "currency" to row.s("currency"), "card" to row.s("card"))

    /**
     * Before the fingerprint: what the open page shows must be this payment. [pageUrl],
     * [pageAmount] and [pageCurrency] are read from the page in code, not the model.
     */
    fun challenge(id: String, pageUrl: String, pageAmount: Double?, pageCurrency: String, pageText: String): JsonObject {
        val row = get(id)
        if (row.s("status") !in PAYABLE) return jsonOf("ok" to false, "error" to "This checkout is already ${row.s("status")}.")
        val amount = row.d("amount") ?: 0.0
        val why = when {
            CheckoutRules.merchantOf(pageUrl) != row.s("merchant") -> "The open page (${CheckoutRules.host(pageUrl)}) isn't ${row.s("merchant")}; stopped."
            pageAmount == null -> "Couldn't read the payable amount on the page; stopped."
            Math.abs(pageAmount - amount) >= 0.005 -> "The page shows ${Upi.amount(pageAmount)}, not the ${Upi.amount(amount)} the agent asked for; stopped. " +
                "Ask the agent again if the new amount is right."
            pageCurrency.isNotBlank() && !pageCurrency.equals(row.s("currency"), ignoreCase = true) -> "The page's currency is $pageCurrency, not ${row.s("currency")}; stopped."
            !row.b("recurring") && CheckoutRules.RECURRING.containsMatchIn(pageText) ->
                "This checkout looks like a subscription or recurring charge, which needs its own approval; stopped."
            else -> refuse(pageUrl, row.s("card"), amount, row.s("currency"))
        }
        if (why != null) return jsonOf("ok" to false, "error" to why)
        val c = verifier.issue(action(row))
        return jsonOf("ok" to true, "nonce" to c.nonce, "hash" to c.actionHash, "message" to c.message)
    }

    /** The fingerprint-signed challenge comes back: a single-use token for this payment (no tap fallback). */
    fun authorize(id: String, nonce: String, signature: String): JsonObject {
        val row = get(id)
        if (row.s("status") !in PAYABLE) return jsonOf("ok" to false, "error" to "This checkout is already ${row.s("status")}.")
        when (val r = verifier.verify(nonce, action(row), signature)) {
            is ApprovalVerifier.Result.Refused -> return jsonOf("ok" to false, "error" to r.reason)
            ApprovalVerifier.Result.Ok -> Unit
        }
        val token = ByteArray(16).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
        tokens[id] = token to clock() + TOKEN_MS
        payments.update(id, "status" to "authorized", "approval" to "fingerprint-signed", "authorized_at" to clock() / 1000.0)
        return jsonOf("ok" to true, "token" to token)
    }

    /** The sealed fill step: the token opens this card once. */
    fun openCard(id: String, token: String): Card {
        val row = get(id)
        val held = tokens.remove(id)
        if (held == null || held.first != token || clock() > held.second || row.s("status") != "authorized")
            throw ApiException(403, "This checkout's approval was used or has expired; approve it again.")
        val e = vault.cardForCheckout(row.s("card"), row.s("merchant"))
        return Card(e.s("number"), e.s("expiry"), e.s("name"))
    }

    fun submitted(id: String): JsonObject = payments.update(id, "status" to "submitted", "submitted_at" to clock() / 1000.0)

    /** Stopped: before Pay the card can be tried again; after Pay the bank may have taken it. */
    fun stopped(id: String, why: String, afterPay: Boolean): JsonObject {
        tokens.remove(id)
        val row = get(id)
        if (row.s("status") in setOf("success", "failure")) return row
        return payments.update(id, "status" to (if (afterPay) "unknown" else "pending"), "outcome" to why.take(300), "finished_at" to clock() / 1000.0)
    }

    fun finish(id: String, info: JsonObject): JsonObject {
        val status = when { info.b("success") -> "success"; info.b("failed") -> "failure"; else -> "unknown" }
        return payments.update(id, "status" to status, "outcome" to when (status) {
                "success" -> "paid"; "failure" -> "the shop said the payment failed"; else -> "submitted; the shop's page didn't confirm it"
            }, "order_id" to info.s("order_id").take(80), "receipt" to info.s("receipt").take(500),
            "cancel_url" to info.s("cancel_url").take(500), "finished_at" to clock() / 1000.0)
    }

    companion object {
        /** A card can be paid while it waits, and again after the shop said it failed. */
        val PAYABLE = setOf("pending", "failure")
        const val TOKEN_MS = 10 * 60_000L
    }
}

class CheckoutStop(message: String) : Exception(message)

/** The open checkout page, driven one step at a time (the WebView one is [com.namma.agent.ui.components.WebCheckoutPage]). */
interface CheckoutPage {
    suspend fun url(): String
    suspend fun total(): Pair<Double?, String>
    suspend fun text(): String
    suspend fun openCardForm(): Boolean
    suspend fun fill(part: String, value: String): Boolean
    suspend fun numberFilled(): Boolean
    suspend fun unsave(): Int
    /** Press Pay; then the provider's "save this card?" gets the no-save answer. Throws [CheckoutStop] on a captcha. */
    suspend fun submit()
    suspend fun otpNeeded(): Boolean
    /** One look: is the bank's code box still on the page? false = the user finished it there (Nod-style takeover). */
    suspend fun otpShown(): Boolean = true
    suspend fun fillOtp(code: String)
    suspend fun order(): JsonObject
}

/** Steps 4–7 after the fingerprint: everything in code, the model is not involved. */
class CheckoutFlow(private val checkouts: CardCheckouts, private val page: CheckoutPage,
                   private val clock: () -> Long = System::currentTimeMillis) {

    private suspend fun checkAmount(row: JsonObject, whenText: String) {
        val (amount, currency) = page.total()
        val want = row.d("amount") ?: 0.0
        if (amount == null) throw CheckoutStop("Couldn't read the payable amount on the page ($whenText); stopped.")
        if (currency.isNotBlank() && !currency.equals(row.s("currency"), ignoreCase = true))
            throw CheckoutStop("The page's currency changed to $currency ($whenText); stopped.")
        if (Math.abs(amount - want) >= 0.005) throw CheckoutStop("The page's amount changed to ${Upi.amount(amount)} ($whenText); stopped.")
    }

    /**
     * Pay checkout [id] with the approval [token]. [askCvc] asks the user (null = they backed
     * out); [typedOtp] is a code the user typed themselves, if any; [bankMessages] are this
     * phone's bank messages since a time (ms). Returns the ledger row.
     */
    suspend fun pay(id: String, token: String, askCvc: suspend (String) -> String?, bankMessages: (Long) -> List<SealedOtp.Msg>,
                    typedOtp: () -> String?, status: (String) -> Unit, otpSenders: List<String> = emptyList(),
                    otpWaitMs: Long = 180_000, pollMs: Long = 2_000): JsonObject {
        val row = checkouts.get(id)
        var afterPay = false
        try {
            checkAmount(row, "before filling")
            var card: CardCheckouts.Card? = checkouts.openCard(id, token)
            val last4 = card!!.last4
            status("Opening the card form…")
            page.openCardForm()
            status("Filling in card ••$last4…")
            var filled = 0
            if (page.fill("number", card.number)) filled++
            if (page.fill("expiry", card.expiry)) filled++
            else {
                val (mm, yy) = card.expiry.split('/').let { it[0] to it.getOrElse(1) { "" } }
                if (page.fill("exp_month", mm)) filled++
                if (yy.isNotBlank() && (page.fill("exp_year", yy) || page.fill("exp_year", "20$yy"))) filled++
            }
            if (card.name.isNotBlank() && page.fill("name", card.name)) filled++
            card = null                                                  // drop the card data
            if (filled == 0 || !page.numberFilled()) throw CheckoutStop("Couldn't find the card fields on this page; stopped before paying.")
            page.unsave()
            val amountText = "${row.s("currency")} ${Upi.amount(row.d("amount") ?: 0.0)}"
            var cvc = askCvc("Security code (CVC) of card ••$last4 for ${row.s("merchant")} — $amountText. Used once, never stored.")?.trim()
            if (cvc == null || !Regex("\\d{3,4}").matches(cvc)) throw CheckoutStop("No security code was given; stopped before paying.")
            val ok = page.fill("cvc", cvc)
            cvc = null                                                   // used once, never kept
            if (!ok) throw CheckoutStop("Couldn't find the security-code field; stopped before paying.")
            checkAmount(row, "just before paying")
            status("Paying $amountText…")
            checkouts.submitted(id)
            afterPay = true
            val opened = clock()
            page.submit()
            if (page.otpNeeded()) {
                status("Waiting for your bank's one-time code…")
                val pay = SealedOtp.Payment(row.s("merchant"), row.d("amount") ?: 0.0, last4, opened / 1000.0,
                    windowS = maxOf(otpWaitMs / 1000.0, 60.0), senders = otpSenders)
                var code: String? = null
                var lastErr = "no OTP arrived"
                var doneOnPage = false
                val deadline = clock() + otpWaitMs
                while (code == null && clock() < deadline) {
                    code = typedOtp()?.trim()?.takeIf { Regex("\\d{4,10}").matches(it) }
                    if (code != null) break
                    // The user can type the code on the bank's page themselves; then the box goes away.
                    if (!page.otpShown()) { doneOnPage = true; break }
                    try {
                        code = SealedOtp.read(bankMessages(opened - 30_000), pay)
                    } catch (e: SealedOtp.Error) {
                        lastErr = e.message.orEmpty()
                        if ("different" in lastErr) {
                            checkouts.stopped(id, lastErr, afterPay = true)
                            throw CheckoutStop(lastErr)
                        }
                        delay(pollMs)
                    }
                }
                if (code == null && !doneOnPage) throw CheckoutStop("Stopped at the bank's OTP page: $lastErr.")
                if (code != null) {
                    status("Entering the bank's code…")
                    page.fillOtp(code)
                }
            }
            // No code box the app could see (or the bank wants more): the page is the user's to finish.
            status("Waiting for the shop to confirm. If the bank's page asks for anything, finish it there.")
            return checkouts.finish(id, page.order())
        } catch (e: CheckoutStop) {
            checkouts.stopped(id, e.message.orEmpty(), afterPay)
            throw e
        } catch (e: ApiException) {
            checkouts.stopped(id, e.message.orEmpty(), afterPay)
            throw CheckoutStop(e.message.orEmpty())
        }
    }
}

/** The agent's card-checkout tool (Phase 23.4 on the phone). */
fun checkoutTool(agent: DeviceAgent): PhoneTool = PhoneTool("card_checkout",
    "Pay at a shop's checkout page with a saved card (vault://card/…), where a card is the only way to pay. Shows a checkout " +
        "card in the chat: the USER opens it, sees the page, approves with their fingerprint and types the card's security code; " +
        "the app fills the card, checks the amount on the page, reads the bank's OTP itself and records the order. You never see " +
        "the card, the code or the OTP, and you can't press Pay. Only works when the user turned card checkout on for that card " +
        "and shop (Settings → Spending). Give the checkout page's link, the card handle (vault_list) and the exact amount shown. " +
        "Call it straight away with the link the user gave: don't open_url, web_fetch or read the page first — the card opens " +
        "the page inside the app and reads the amount itself.",
    jsonOf("type" to "object", "properties" to jsonOf(
        "url" to jsonOf("type" to "string", "description" to "The shop's checkout page link (https://…)"),
        "card" to jsonOf("type" to "string", "description" to "The card's vault handle, e.g. vault://card/4242"),
        "amount" to jsonOf("type" to "number", "description" to "The payable total shown on the page"),
        "currency" to jsonOf("type" to "string", "description" to "INR"),
        "items" to jsonOf("type" to "array", "items" to jsonOf("type" to "string"), "description" to "What is being bought"),
        "recurring" to jsonOf("type" to "boolean", "description" to "true only if the user asked for a subscription"),
    // readOnly: preparing the card opens and fills nothing; paying is on the card, behind its own fingerprint-signed approval.
    ), "required" to listOf("url", "card", "amount")), readOnly = true, group = "payments") { a ->
    val sid = kotlinx.coroutines.currentCoroutineContext()[TurnSession]?.id.orEmpty()
    val row = agent.checkouts.create(a.s("url"), a.s("card"), a.d("amount") ?: 0.0, a.s("currency"),
        a.a("items").strings(), a.b("recurring"), sid)
    attachCard("checkout", jsonOf("id" to row.s("id"), "title" to "Card checkout at ${row.s("merchant")}", "merchant" to row.s("merchant"), "amount" to row.d("amount"),
        "currency" to row.s("currency"), "last4" to row.s("last4"), "items" to row.a("items")))
    "A card-checkout card for ${row.s("currency")} ${Upi.amount(row.d("amount") ?: 0.0)} at ${row.s("merchant")} with card " +
        "••${row.s("last4")} is shown at the end of your reply. Nothing is paid yet: the user opens it, approves with their " +
        "fingerprint and types the security code. Don't say it's paid, and don't repeat the card's details."
}
