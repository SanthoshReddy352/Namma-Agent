package com.namma.agent.device

import android.content.ContentValues
import com.namma.agent.data.ApiException
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.obj
import com.namma.agent.data.s
import kotlinx.serialization.json.JsonObject
import java.net.URLEncoder
import java.time.Instant
import java.time.ZoneId
import java.time.ZonedDateTime
import java.util.Locale
import java.util.UUID

/**
 * Phase 23.3: UPI payment intents, the default way the agent pays (D-5). The agent
 * builds a `upi://pay` intent (payee, amount, note) and shows it as a payment card;
 * the user confirms with a fingerprint (23.1) and pays in their own UPI app with
 * their PIN. The agent never holds money or the PIN, and never launches the payment
 * by itself.
 */
object Upi {
    /** NPCI's usual per-transaction ceiling for person-to-person UPI. */
    const val MAX_AMOUNT = 100_000.0

    private val VPA = Regex("^[A-Za-z0-9][A-Za-z0-9.\\-_]{1,255}@[A-Za-z][A-Za-z0-9.\\-]{1,63}$")

    fun validVpa(vpa: String): Boolean = VPA.matches(vpa.trim())

    fun amount(a: Double): String = String.format(Locale.US, "%.2f", a)

    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8").replace("+", "%20")

    /** A transaction reference the UPI app echoes back, so the result can be matched to the ledger row. */
    fun newRef(): String = "NA" + UUID.randomUUID().toString().replace("-", "").take(14).uppercase(Locale.US)

    /**
     * The `upi://pay` URI (NPCI's linking spec): pa = payee address, pn = payee name,
     * am = amount (2 decimals), cu = INR, tn = note. No tr (merchant-only; see below).
     */
    fun uri(vpa: String, name: String, amount: Double, note: String, ref: String): String {
        require(validVpa(vpa)) { "Not a UPI ID: $vpa" }
        require(amount > 0 && amount <= MAX_AMOUNT) { "Amount must be between ₹0.01 and ₹${amount(MAX_AMOUNT)}" }
        val parts = mutableListOf("pa=${enc(vpa.trim())}")
        if (name.isNotBlank()) parts += "pn=${enc(name.trim().take(50))}"
        parts += "am=${amount(amount)}"
        parts += "cu=INR"
        if (note.isNotBlank()) parts += "tn=${enc(note.trim().take(50))}"
        // No tr: it marks a merchant transaction, and some UPI apps decline a person-to-person
        // intent that carries one. [ref] stays in the ledger to tell payments apart.
        return "upi://pay?" + parts.joinToString("&")
    }

    /**
     * The UPI app's result (`response` extra, e.g. "txnId=…&responseCode=00&Status=SUCCESS&txnRef=…").
     * Apps differ in key case; the status is normalised to success / failure / submitted / unknown.
     */
    fun parseResponse(raw: String?): Map<String, String> {
        if (raw.isNullOrBlank()) return mapOf("status" to "unknown")
        val kv = raw.split('&').mapNotNull { p ->
            val i = p.indexOf('=')
            if (i <= 0) null else p.substring(0, i).trim().lowercase(Locale.US) to java.net.URLDecoder.decode(p.substring(i + 1), "UTF-8").trim()
        }.filter { (_, v) -> v.isNotEmpty() && !v.equals("null", ignoreCase = true) }.toMap()   // apps send "txnId=null"
        val status = when (kv["status"]?.uppercase(Locale.US)) {
            "SUCCESS" -> "success"
            "FAILURE", "FAILED" -> "failure"
            "SUBMITTED", "PENDING" -> "submitted"
            else -> "unknown"
        }
        return buildMap {
            put("status", status)
            kv["txnid"]?.let { put("txn_id", it) }
            kv["txnref"]?.let { put("txn_ref", it) }
            (kv["approvalrefno"] ?: kv["approvalref"])?.let { put("approval_ref", it) }
            kv["responsecode"]?.let { put("response_code", it) }
        }
    }
}

/**
 * Phase 23.5: spending caps, enforced in code (never the prompt): a monthly budget,
 * a per-payment cap and per-payee caps. "Always ask above" is moot for UPI (every
 * payment already asks), and becomes the card-checkout threshold in 23.4.
 */
data class SpendingCaps(val monthly: Double, val perPayment: Double, val perPayee: Map<String, Double>, val enabled: Boolean,
                        // Phase 23.4 on the phone: card checkout is off until the user turns it on, per card and per shop.
                        val cardCheckout: Boolean = false, val cards: List<String> = emptyList(), val cardMerchants: List<String> = emptyList()) {
    fun json() = jsonOf("monthly" to monthly, "per_payment" to perPayment, "per_payee" to perPayee, "enabled" to enabled,
        "card_checkout" to cardCheckout, "cards" to cards, "card_merchants" to cardMerchants)

    /** Why a payment of [amount] to [payee] isn't allowed, or null. [spentThisMonth] counts paid and pending rows. */
    fun refuse(amount: Double, payee: String, spentThisMonth: Double, spentToPayee: Double): String? = when {
        !enabled -> "Payments are switched off on this phone (Settings → Spending)."
        perPayment > 0 && amount > perPayment -> "₹${Upi.amount(amount)} is over the per-payment cap of ₹${Upi.amount(perPayment)}."
        monthly > 0 && spentThisMonth + amount > monthly ->
            "That would pass this month's budget of ₹${Upi.amount(monthly)} (₹${Upi.amount(spentThisMonth)} already spent or waiting)."
        perPayee[payee.lowercase(Locale.US)]?.let { cap -> cap > 0 && spentToPayee + amount > cap } == true ->
            "That would pass the cap for $payee this month (₹${Upi.amount(perPayee.getValue(payee.lowercase(Locale.US)))})."
        else -> null
    }

    companion object {
        val DEFAULT = SpendingCaps(monthly = 0.0, perPayment = 10_000.0, perPayee = emptyMap(), enabled = true)

        fun from(o: JsonObject?): SpendingCaps {
            if (o == null || o.isEmpty()) return DEFAULT
            val payee = o.o("per_payee").mapNotNull { (k, v) ->
                (v as? kotlinx.serialization.json.JsonPrimitive)?.content?.toDoubleOrNull()?.let { k.lowercase(Locale.US) to it.coerceAtLeast(0.0) }
            }.toMap()
            fun list(key: String) = (o[key] as? kotlinx.serialization.json.JsonArray).orEmpty()
                .mapNotNull { (it as? kotlinx.serialization.json.JsonPrimitive)?.content?.trim()?.takeIf { v -> v.isNotEmpty() } }.distinct()
            return SpendingCaps((o.d("monthly") ?: 0.0).coerceAtLeast(0.0), (o.d("per_payment") ?: DEFAULT.perPayment).coerceAtLeast(0.0),
                payee, o.b("enabled", true), o.b("card_checkout", false), list("cards"),
                list("card_merchants").map { CheckoutRules.merchantOf(it).ifBlank { it.lowercase(Locale.US) } }.distinct())
        }
    }
}

/** The payment ledger (23.3/23.5): every payment card, its approval and outcome. */
class Payments(private val db: DeviceDb, private val verifier: ApprovalVerifier, private val clock: () -> Long = System::currentTimeMillis) {

    fun caps(): SpendingCaps = SpendingCaps.from(runCatching { db.get("spending_caps")?.let { JsonCodec.parseToJsonElement(it).obj() } }.getOrNull())

    fun saveCaps(o: JsonObject): SpendingCaps {
        val merged = SpendingCaps.from(JsonObject(caps().json().toMap() + o.toMap()))
        db.put("spending_caps", merged.json().toString())
        return merged
    }

    private fun monthStart(zone: ZoneId = ZoneId.systemDefault()): Double =
        ZonedDateTime.ofInstant(Instant.ofEpochMilli(clock()), zone).withDayOfMonth(1).toLocalDate().atStartOfDay(zone).toEpochSecond().toDouble()

    /** What counts against the caps: paid, submitted, and cards still waiting for the user. */
    // A card that was never paid ("pending") doesn't count: an abandoned card would
    // otherwise hold budget forever. Caps are checked again at Pay, so it can't slip past.
    private val COUNTED = listOf("success", "submitted", "authorized", "unknown")

    fun spent(payee: String? = null): Double {
        val where = "created>=? AND status IN (${COUNTED.joinToString(",") { "'$it'" }})" + if (payee != null) " AND lower(payee)=?" else ""
        val args = listOfNotNull(monthStart().toString(), payee?.lowercase(Locale.US)).toTypedArray()
        return db.readableDatabase.rawQuery("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE $where", args).use { if (it.moveToFirst()) it.getDouble(0) else 0.0 }
    }

    fun get(id: String): JsonObject? = db.readableDatabase.rawQuery("SELECT data FROM ledger WHERE id=?", arrayOf(id)).use {
        if (it.moveToFirst()) runCatching { JsonCodec.parseToJsonElement(it.getString(0)).obj() }.getOrNull() else null
    }

    fun list(limit: Int = 100): List<JsonObject> = db.readableDatabase.rawQuery("SELECT data FROM ledger ORDER BY created DESC LIMIT ?", arrayOf(limit.toString())).use { c ->
        buildList { while (c.moveToNext()) runCatching { JsonCodec.parseToJsonElement(c.getString(0)).obj() }.getOrNull()?.let(::add) }
    }

    internal fun save(row: JsonObject) {
        db.writableDatabase.insertWithOnConflict("ledger", null, ContentValues().apply {
            put("id", row.s("id")); put("created", row.d("created") ?: (clock() / 1000.0)); put("status", row.s("status"))
            put("amount", row.d("amount") ?: 0.0); put("payee", row.s("vpa").ifBlank { row.s("merchant") }); put("data", row.toString())
        }, android.database.sqlite.SQLiteDatabase.CONFLICT_REPLACE)
    }

    internal fun update(id: String, vararg fields: Pair<String, Any?>): JsonObject {
        val row = get(id) ?: throw ApiException(404, "No such payment.")
        return JsonObject(row.toMap() + jsonOf(*fields, "updated" to clock() / 1000.0).toMap()).also(::save)
    }

    /** A new UPI payment card (status pending): checked against the caps first. */
    fun create(vpa: String, name: String, amount: Double, note: String, sessionId: String): JsonObject {
        val clean = vpa.trim()
        if (!Upi.validVpa(clean)) throw ToolError("\"$vpa\" isn't a UPI ID (like name@bank). Ask the user for the payee's UPI ID.")
        if (amount <= 0 || amount > Upi.MAX_AMOUNT) throw ToolError("The amount must be between ₹0.01 and ₹${Upi.amount(Upi.MAX_AMOUNT)}.")
        val rounded = Math.round(amount * 100) / 100.0
        caps().refuse(rounded, clean, spent(), spent(clean))?.let { throw ToolError("Not allowed by the spending caps: $it") }
        val row = jsonOf(
            "id" to UUID.randomUUID().toString().replace("-", "").take(16), "kind" to "upi", "status" to "pending",
            "vpa" to clean, "payee" to name.trim().ifBlank { clean.substringBefore('@') }, "amount" to rounded, "currency" to "INR",
            "note" to note.trim().take(50), "ref" to Upi.newRef(), "session_id" to sessionId, "created" to clock() / 1000.0,
        )
        save(row)
        return row
    }

    /** The action a fingerprint approves for a payment: what will be paid, to whom, under which reference. */
    fun action(row: JsonObject): JsonObject = jsonOf("kind" to "upi_pay", "id" to row.s("id"), "vpa" to row.s("vpa"),
        "amount" to Upi.amount(row.d("amount") ?: 0.0), "currency" to row.s("currency"), "ref" to row.s("ref"))

    /** Step 1 of paying: a challenge for the fingerprint check (or none on a phone without a key). */
    fun challenge(id: String): JsonObject {
        val row = get(id) ?: throw ApiException(404, "No such payment.")
        if (row.s("status") !in PAYABLE) return jsonOf("ok" to false, "error" to "This payment is already ${row.s("status")}.", "payment" to row)
        val c = verifier.issue(action(row))
        return jsonOf("ok" to true, "nonce" to c.nonce, "hash" to c.actionHash, "message" to c.message, "signed" to ApprovalKey.usable())
    }

    /**
     * Step 2: the signed challenge comes back. The UPI URI is released only after the
     * signature checks out (and the caps still allow it), so a tap alone can't pay.
     * [keyless] is for phones that can't hold a key (Android 8): the in-app confirm
     * and the UPI PIN are the checks there.
     */
    fun authorize(id: String, nonce: String, signature: String, keyless: Boolean): JsonObject {
        val row = get(id) ?: throw ApiException(404, "No such payment.")
        if (row.s("status") !in PAYABLE) return jsonOf("ok" to false, "error" to "This payment is already ${row.s("status")}.")
        val amount = row.d("amount") ?: 0.0
        // This row already counts against the caps while it waits; a failed one doesn't.
        val own = if (row.s("status") in COUNTED) amount else 0.0
        caps().refuse(amount, row.s("vpa"), spent() - own, spent(row.s("vpa")) - own)?.let { return jsonOf("ok" to false, "error" to it) }
        val how = if (keyless && !ApprovalKey.usable()) "confirmed in the app (no approval key on this Android version)" else {
            when (val r = verifier.verify(nonce, action(row), signature)) {
                is ApprovalVerifier.Result.Refused -> return jsonOf("ok" to false, "error" to r.reason)
                ApprovalVerifier.Result.Ok -> "fingerprint-signed"
            }
        }
        val uri = Upi.uri(row.s("vpa"), row.s("payee"), amount, row.s("note"), row.s("ref"))
        update(id, "status" to "authorized", "approval" to how, "authorized_at" to clock() / 1000.0)
        return jsonOf("ok" to true, "uri" to uri)
    }

    /** Step 3: what the UPI app reported (or that the user backed out). */
    fun result(id: String, response: String?, cancelled: Boolean): JsonObject {
        val row = get(id) ?: throw ApiException(404, "No such payment.")
        val parsed = Upi.parseResponse(response)
        // The link carries no tr, so the app's own txnRef can't be matched against ours.
        val refOk = true
        val status = when {
            cancelled && response.isNullOrBlank() -> "cancelled"
            !refOk -> "unknown"
            else -> parsed.getValue("status")
        }
        // A cancelled card can be tried again; anything the bank may have taken can't.
        val next = if (status == "cancelled") "pending" else status
        return update(id, "status" to next, "outcome" to status, "txn_id" to parsed["txn_id"], "approval_ref" to parsed["approval_ref"],
            "response_code" to parsed["response_code"], "finished_at" to clock() / 1000.0)
    }

    /**
     * Paying a person: UPI apps decline a payment to a person that another app starts
     * ("declined for security reasons … try using a mobile number, UPI ID, or QR code",
     * the owner's phone, 2026-12-15). The user pays inside their UPI app and tells us how
     * it went. "Paid" is the user's word, not the bank's, and the row says so.
     */
    fun manual(id: String, paid: Boolean): JsonObject {
        val row = get(id) ?: throw ApiException(404, "No such payment.")
        if (row.s("status") != "authorized") throw ApiException(409, "This payment isn't waiting for your UPI app.")
        return if (paid) update(id, "status" to "success", "outcome" to "paid in your UPI app (you said so)", "finished_at" to clock() / 1000.0)
        else update(id, "status" to "pending", "outcome" to "cancelled", "finished_at" to clock() / 1000.0)
    }

    /** A card can be paid while it waits, and again after the bank said it failed (no money moved). */
    private val PAYABLE = setOf("pending", "failure")

    fun overview(): JsonObject = jsonOf("ok" to true, "caps" to caps().json(), "month_spent" to spent(),
        "ledger" to list(), "approval_key" to ApprovalKey.usable(), "currency" to "INR")
}

/** `/api/payments/…` and `/api/spending` on the phone (Phase 23.3/23.5). */
class PaymentRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    override suspend fun handle(r: DeviceRequest): JsonObject? {
        val p = agent.payments
        if (r.isGet("/api/spending")) return overview()
        if (r.path == "/api/spending" && r.method in setOf("POST", "PATCH")) {
            r.body.s("approval_biometric").takeIf { it in setOf("risky", "all", "off") }?.let { agent.db.put("approval_biometric", it) }
            val caps = r.body.o("caps")
            if (caps.isNotEmpty()) p.saveCaps(caps)
            return overview()
        }
        val s = r.seg
        if (s.firstOrNull() != "payments" || s.size < 2) return null
        val id = s[1]
        return when {
            s.size == 2 && r.method == "GET" -> jsonOf("ok" to true, "payment" to (p.get(id) ?: throw ApiException(404, "No such payment.")))
            s.size == 3 && s[2] == "challenge" && r.method == "POST" -> p.challenge(id)
            s.size == 3 && s[2] == "authorize" && r.method == "POST" -> p.authorize(id, r.body.s("nonce"), r.body.s("signature"), r.body.b("keyless"))
            s.size == 3 && s[2] == "manual" && r.method == "POST" -> jsonOf("ok" to true, "payment" to p.manual(id, r.body.b("paid")))
            s.size == 3 && s[2] == "result" && r.method == "POST" -> jsonOf("ok" to true, "payment" to p.result(id, r.body.s("response").ifBlank { null }, r.body.b("cancelled")))
            else -> null
        }
    }

    private fun overview() = JsonObject(agent.payments.overview().toMap() + jsonOf("approval_biometric" to agent.biometricApprovals(),
        // The saved cards Settings → Spending can turn on for card checkout (handles and last four only).
        "vault_cards" to agent.vault.handles().filter { it.s("type") == "card" }).toMap())
}

/** The agent's payment tools (Phase 23.3). */
fun paymentTools(agent: DeviceAgent): List<PhoneTool> = listOf(
    PhoneTool("upi_pay",
        "Prepare a UPI payment: shows a payment card in the chat with the payee, amount and note. The USER confirms with their " +
            "fingerprint and pays in their own UPI app with their UPI PIN — you never pay, never see the PIN, and can't press Pay. " +
            "Needs the payee's UPI ID (name@bank); ask for it if you don't have it. Checked against the user's spending caps.",
        jsonOf("type" to "object", "properties" to jsonOf(
            "upi_id" to jsonOf("type" to "string", "description" to "The payee's UPI ID, e.g. ravi@okaxis"),
            "amount" to jsonOf("type" to "number", "description" to "Amount in rupees"),
            "name" to jsonOf("type" to "string", "description" to "The payee's name, as the user knows them"),
            "note" to jsonOf("type" to "string", "description" to "Short note shown to the payee, e.g. 'Dinner split'"),
        // readOnly: preparing the card moves no money and only writes a pending ledger row.
        // The money step is Pay on the card, which has its own fingerprint-signed approval
        // (PaymentRoutes /authorize) — asking here too would mean two fingerprints per payment.
        ), "required" to listOf("upi_id", "amount")), readOnly = true, group = "payments") { a ->
        val sid = currentSession()
        val row = agent.payments.create(a.s("upi_id"), a.s("name"), a.d("amount") ?: 0.0, a.s("note"), sid)
        attachCard("payment", jsonOf("id" to row.s("id"), "title" to "Pay ${row.s("payee")}", "payee" to row.s("payee"), "vpa" to row.s("vpa"),
            "amount" to row.d("amount"), "currency" to "INR", "note" to row.s("note")))
        "A payment card for ₹${Upi.amount(row.d("amount") ?: 0.0)} to ${row.s("payee")} (${row.s("vpa")}) is shown at the end of your reply. " +
            "Nothing is paid yet: the user taps Pay, confirms with their fingerprint, and pays in their UPI app with their PIN. " +
            "Don't say it's paid, and don't repeat the card's details."
    },
    PhoneTool("spending_summary", "This month's payments from the ledger on this phone, the spending caps, and what's left.",
        jsonOf("type" to "object", "properties" to jsonOf()), readOnly = true, group = "payments") {
        val p = agent.payments
        val caps = p.caps()
        val rows = p.list(20)
        val left = if (caps.monthly > 0) " (₹${Upi.amount((caps.monthly - p.spent()).coerceAtLeast(0.0))} left of ₹${Upi.amount(caps.monthly)})" else " (no monthly budget set)"
        "This month: ₹${Upi.amount(p.spent())} paid or waiting$left. Per-payment cap: " +
            (if (caps.perPayment > 0) "₹${Upi.amount(caps.perPayment)}" else "none") + ".\n" +
            rows.joinToString("\n") { "- ${it.s("payee")} ₹${Upi.amount(it.d("amount") ?: 0.0)} · ${it.s("status")}" + (it.s("note").takeIf { n -> n.isNotBlank() }?.let { n -> " · $n" } ?: "") }
                .ifBlank { "No payments yet." }
    },
)

/** The chat a tool call runs in (set by the turn), for ledger rows. */
private suspend fun currentSession(): String = kotlinx.coroutines.currentCoroutineContext()[TurnSession]?.id.orEmpty()

/** The current turn's session id in the coroutine context (installed with [TurnCards]). */
class TurnSession(val id: String) : kotlin.coroutines.AbstractCoroutineContextElement(Key) {
    companion object Key : kotlin.coroutines.CoroutineContext.Key<TurnSession>
}
