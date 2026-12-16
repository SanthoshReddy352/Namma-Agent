package com.namma.agent

import androidx.test.core.app.ApplicationProvider
import com.namma.agent.data.ApiException
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.jsonOf
import com.namma.agent.data.s
import com.namma.agent.device.ApprovalVerifier
import com.namma.agent.device.Base64Codec
import com.namma.agent.device.CardCheckouts
import com.namma.agent.device.CheckoutFlow
import com.namma.agent.device.CheckoutPage
import com.namma.agent.device.CheckoutRules
import com.namma.agent.device.CheckoutStop
import com.namma.agent.device.DeviceDb
import com.namma.agent.device.DeviceVault
import com.namma.agent.device.Payments
import com.namma.agent.device.SealedOtp
import com.namma.agent.device.SpendingCaps
import com.namma.agent.device.ToolError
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
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.Signature
import java.security.spec.ECGenParameterSpec

/**
 * Phase 23.4 on the phone-only agent (2026-12-16): guarded card checkout — the rules,
 * the fingerprint-signed single-use token, the sealed OTP reader and the flow, with a
 * fake page and test card numbers only.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class Phase23CheckoutTest {
    private val ctx = ApplicationProvider.getApplicationContext<android.content.Context>()
    private val keys: KeyPair = KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair()
    private fun sign(message: String, k: KeyPair = keys): String =
        Base64Codec.encode(Signature.getInstance("SHA256withECDSA").run { initSign(k.private); update(message.toByteArray()); sign() })

    private object TestSealer : DeviceVault.Sealer {
        override fun seal(plain: String) = "sealed:$plain"
        override fun open(sealed: String) = sealed.removePrefix("sealed:")
    }

    private class Setup(val payments: Payments, val vault: DeviceVault, val checkouts: CardCheckouts, val card: String)

    private fun setup(on: Boolean = true, shops: List<String> = listOf("shop.example", "127.0.0.1")): Setup {
        val db = DeviceDb(ctx, null)
        val payments = Payments(db, ApprovalVerifier({ Base64Codec.encode(keys.public.encoded) }))
        val store = HashMap<String, String>()
        val vault = DeviceVault(object : DeviceVault.Kv {
            override fun get(key: String) = store[key]
            override fun put(key: String, value: String) { store[key] = value }
        }, TestSealer)
        val card = vault.add(jsonOf("type" to "card", "number" to "4386 2894 0766 0153", "expiry" to "12/30", "name" to "Test User",
            "domains" to listOf("shop.example"))).s("handle")
        payments.saveCaps(jsonOf("card_checkout" to on, "cards" to listOf(card), "card_merchants" to shops))
        return Setup(payments, vault, CardCheckouts(payments, vault, ApprovalVerifier({ Base64Codec.encode(keys.public.encoded) })), card)
    }

    /** A checkout page in memory: what was filled and clicked, and what it shows. */
    private class FakePage(var amount: Double? = 499.0, var currency: String = "INR", var text: String = "Order total: ₹499.00",
                           val otp: Boolean = true, val success: Boolean = true, val otpGoneAfter: Int = Int.MAX_VALUE) : CheckoutPage {
        var looks = 0
        override suspend fun otpShown() = ++looks <= otpGoneAfter
        val filled = mutableMapOf<String, String>()
        var paid = false
        var otpCode: String? = null
        var beforePay: (() -> Unit)? = null
        override suspend fun url() = "https://www.shop.example/checkout"
        override suspend fun total() = amount to currency
        override suspend fun text() = text
        override suspend fun openCardForm() = true
        override suspend fun fill(part: String, value: String): Boolean {
            if (part in setOf("exp_month", "exp_year")) return false
            filled[part] = value; return true
        }
        override suspend fun numberFilled() = filled.containsKey("number")
        override suspend fun unsave() = 1
        override suspend fun submit() { paid = true }
        override suspend fun otpNeeded() = otp
        override suspend fun fillOtp(code: String) { otpCode = code }
        override suspend fun order(): JsonObject = jsonOf("success" to success, "failed" to !success, "order_id" to "order_TEST123", "receipt" to "Thank you!")
    }

    // ── rules ───────────────────────────────────────────────────────────────

    @Test fun theShopIsTheRegistrableDomainAndOnlyItsFramesAndProvidersGetTheHelper() {
        assertEquals("amazon.in", CheckoutRules.merchantOf("https://www.amazon.in/gp/buy"))
        assertEquals("irctc.co.in", CheckoutRules.merchantOf("https://www.irctc.co.in/nget/payment"))
        assertEquals("127.0.0.1", CheckoutRules.merchantOf("http://127.0.0.1:8767/checkout?auto=1"))
        assertTrue(CheckoutRules.isProvider("api.razorpay.com"))
        assertFalse(CheckoutRules.isProvider("razorpay.com.evil.example"))
        val rules = CheckoutRules.originRules("http://127.0.0.1:8767/checkout")
        assertTrue("http://127.0.0.1:8767" in rules)
        assertTrue("https://*.razorpay.com" in rules)
        assertFalse(rules.any { it == "*" })
    }

    @Test fun cardCheckoutIsOffUntilTurnedOnPerCardAndShop() {
        val off = setup(on = false)
        assertTrue(off.checkouts.refuse("https://shop.example/pay", off.card, 499.0, "INR")!!.contains("switched off"))
        val s = setup()
        assertNull(s.checkouts.refuse("https://shop.example/pay", s.card, 499.0, "INR"))
        assertTrue(s.checkouts.refuse("https://other.example/pay", s.card, 499.0, "INR")!!.contains("shop list"))
        assertTrue(s.checkouts.refuse("https://shop.example/pay", "vault://card/9999", 499.0, "INR")!!.contains("No card"))
        assertTrue(s.checkouts.refuse("http://shop.example/pay", s.card, 499.0, "INR")!!.contains("HTTPS"))
        assertTrue(s.checkouts.refuse("https://shop.example/pay", s.card, 499.0, "USD")!!.contains("INR"))
        assertTrue(s.checkouts.refuse("https://shop.example/pay", s.card, 50_000.0, "INR")!!.contains("per-payment cap"))
        // a test shop on the phone itself may be plain http, and the card's site list doesn't apply
        assertNull(s.checkouts.refuse("http://127.0.0.1:8767/checkout", s.card, 499.0, "INR"))
        // banking, wallet, crypto and trading sites are always refused, even when listed
        s.payments.saveCaps(jsonOf("card_merchants" to listOf("netbanking.example")))
        assertTrue(s.checkouts.refuse("https://netbanking.example/pay", s.card, 10.0, "INR")!!.contains("never runs"))
        try { s.checkouts.create("https://other.example/pay", s.card, 1.0, "INR", emptyList(), false, "s1"); fail("not allowed") } catch (_: ToolError) {}
        // the caps' new fields round-trip, and shops are kept as sites
        val caps = SpendingCaps.from(jsonOf("card_checkout" to true, "cards" to listOf("vault://card/0153"), "card_merchants" to listOf("https://www.Amazon.in/x")))
        assertEquals(listOf("amazon.in"), caps.cardMerchants)
        assertEquals(caps, SpendingCaps.from(caps.json()))
    }

    // Its first 8 digits, spaced or not: the first four alone can turn up inside a
    // timestamp (1797438600…) and fail the check by chance.
    private val CARD = Regex("""4386\D?2894""")

    // ── approval and token ──────────────────────────────────────────────────

    @Test fun thePageAmountIsApprovedWithAFingerprintAndTheTokenOpensTheCardOnce() {
        val s = setup()
        val row = s.checkouts.create("https://shop.example/checkout", s.card, 499.0, "INR", listOf("USB cable"), false, "s1")
        val id = row.s("id")
        assertEquals("pending", row.s("status"))
        assertEquals("0153", row.s("last4"))
        assertFalse("row never holds the number", CARD.containsMatchIn(row.toString()))
        // the page shows another amount, another site, or a subscription: no challenge
        assertFalse(s.checkouts.challenge(id, "https://shop.example/c", 599.0, "INR", "").b("ok"))
        assertFalse(s.checkouts.challenge(id, "https://evil.example/c", 499.0, "INR", "").b("ok"))
        assertFalse(s.checkouts.challenge(id, "https://shop.example/c", null, "", "").b("ok"))
        assertFalse(s.checkouts.challenge(id, "https://shop.example/c", 499.0, "INR", "Billed monthly, auto-renews").b("ok"))
        val ch = s.checkouts.challenge(id, "https://shop.example/c", 499.0, "INR", "Order total ₹499")
        assertTrue(ch.toString(), ch.b("ok"))
        // no signature, another key, or a signature over something else: refused
        assertFalse(s.checkouts.authorize(id, ch.s("nonce"), "").b("ok"))
        val other = KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair()
        assertFalse(s.checkouts.authorize(id, ch.s("nonce"), sign(ch.s("message"), other)).b("ok"))
        val ok = s.checkouts.authorize(id, ch.s("nonce"), sign(ch.s("message")))
        assertTrue(ok.toString(), ok.b("ok"))
        assertEquals("authorized", s.payments.get(id)!!.s("status"))
        try { s.checkouts.openCard(id, "wrong"); fail("wrong token") } catch (_: ApiException) {}
        // a wrong token used it up: approve again
        val ch2 = s.checkouts.challenge(id, "https://shop.example/c", 499.0, "INR", "")
        assertFalse("already authorized", ch2.b("ok"))
        s.checkouts.stopped(id, "test", afterPay = false)
        val ch3 = s.checkouts.challenge(id, "https://shop.example/c", 499.0, "INR", "")
        val token = s.checkouts.authorize(id, ch3.s("nonce"), sign(ch3.s("message"))).s("token")
        val card = s.checkouts.openCard(id, token)
        assertEquals("4386289407660153", card.number)
        assertEquals("12/30", card.expiry)
        assertFalse(CARD.containsMatchIn(card.toString()))
        try { s.checkouts.openCard(id, token); fail("single use") } catch (_: ApiException) {}
    }

    private fun approved(s: Setup, url: String = "https://shop.example/checkout"): Pair<String, String> {
        val id = s.checkouts.create(url, s.card, 499.0, "INR", emptyList(), false, "s1").s("id")
        val ch = s.checkouts.challenge(id, url, 499.0, "INR", "")
        return id to s.checkouts.authorize(id, ch.s("nonce"), sign(ch.s("message"))).s("token")
    }

    // ── the flow ────────────────────────────────────────────────────────────

    @Test fun aCheckoutFillsTheCardTakesTheCvcOnceReadsTheBankOtpAndRecordsTheOrder() = runBlocking {
        val s = setup()
        val (id, token) = approved(s)
        val page = FakePage()
        var clock = 1_800_000_000_000L
        var asked = ""
        val row = CheckoutFlow(s.checkouts, page) { clock }.pay(id, token,
            askCvc = { asked = it; "123" },
            bankMessages = { _ -> listOf(
                SealedOtp.Msg("AX-AXISBK", "123456 is your OTP for txn of INR 999.00 at other on card XX0153", clock / 1000.0 - 600),   // too old
                SealedOtp.Msg("AX-AXISBK", "OTP 482913 for INR 499.00 at shop on card XX0153. Do not share.", clock / 1000.0 + 2)) },
            typedOtp = { null }, status = { }, pollMs = 1)
        assertEquals("4386289407660153", page.filled["number"])
        assertEquals("12/30", page.filled["expiry"])
        assertEquals("123", page.filled["cvc"])
        assertTrue(asked.contains("••0153") && asked.contains("never stored"))
        assertTrue(page.paid)
        assertEquals("482913", page.otpCode)
        assertEquals("success", row.s("status"))
        assertEquals("order_TEST123", row.s("order_id"))
        assertEquals(499.0, s.payments.spent(), 0.001)
        assertFalse("the ledger never holds the card or codes", s.payments.get(id).toString().let { CARD.containsMatchIn(it) || it.contains("482913") || it.contains("\"123\"") })
    }

    @Test fun theUserCanFinishTheBanksStepOnThePageItselfLikeNodsTakeover() = runBlocking {
        val s = setup()
        val (id, token) = approved(s)
        val page = FakePage(otpGoneAfter = 2)                            // no SMS, nothing typed in the app
        val row = CheckoutFlow(s.checkouts, page).pay(id, token, { "123" }, { emptyList() }, { null }, { }, pollMs = 1)
        assertNull("the app typed no code", page.otpCode)
        assertEquals("success", row.s("status"))
        assertEquals(3, page.looks)
    }

    @Test fun aTestShopOnThisPhoneKeepsItsAddressAndTheVaultFormHelpersBehave() {
        assertEquals("127.0.0.1", com.namma.agent.device.DeviceVault.normDomain("http://127.0.0.1:8767/checkout"))
        assertEquals("localhost", com.namma.agent.device.DeviceVault.normDomain("localhost"))
        assertEquals("amazon.in", com.namma.agent.device.DeviceVault.normDomain("https://www.amazon.in/x"))
        assertEquals("12/", com.namma.agent.ui.screens.formatExpiry("12", "1"))
        assertEquals("04/", com.namma.agent.ui.screens.formatExpiry("4", ""))
        assertEquals("12/3", com.namma.agent.ui.screens.formatExpiry("12/3", "12/"))
        assertEquals("1", com.namma.agent.ui.screens.formatExpiry("12", "12/"))       // deleting the slash
        val now = java.time.YearMonth.of(2026, 12)
        assertNull(com.namma.agent.ui.screens.expiryProblem("12/30", true, now))
        assertEquals("This card has expired", com.namma.agent.ui.screens.expiryProblem("11/26", true, now))
        assertEquals("The month is 01 to 12", com.namma.agent.ui.screens.expiryProblem("13/30", true, now))
        assertEquals("Visa", com.namma.agent.ui.screens.brand("4386289407660153"))
        assertEquals("amazon.in", com.namma.agent.ui.screens.cleanSite(" https://www.Amazon.in/cart "))
    }

    @Test fun aChangedAmountOrNoCvcStopsBeforePayAndTheCardCanBeTriedAgain() = runBlocking {
        val s = setup()
        val (id, token) = approved(s)
        try {
            CheckoutFlow(s.checkouts, FakePage(amount = 599.0)).pay(id, token, { "123" }, { emptyList() }, { null }, { })
            fail("amount changed")
        } catch (e: CheckoutStop) { assertTrue(e.message!!.contains("changed")) }
        assertEquals("pending", s.payments.get(id)!!.s("status"))
        assertEquals(0.0, s.payments.spent(), 0.001)
        val (id2, token2) = approved(s)
        val page = FakePage()
        try {
            CheckoutFlow(s.checkouts, page).pay(id2, token2, { null }, { emptyList() }, { null }, { })
            fail("no cvc")
        } catch (e: CheckoutStop) { assertTrue(e.message!!.contains("security code")) }
        assertFalse(page.paid)
        assertEquals("pending", s.payments.get(id2)!!.s("status"))
        // the token was used: the same approval can't pay again
        try {
            CheckoutFlow(s.checkouts, FakePage()).pay(id2, token2, { "123" }, { emptyList() }, { null }, { })
            fail("token reused")
        } catch (_: CheckoutStop) {}
    }

    @Test fun anOtpForAnotherPaymentStopsAfterPayAndATypedCodeIsUsed() = runBlocking {
        val s = setup()
        val (id, token) = approved(s)
        val now = 1_800_000_000_000L
        try {
            CheckoutFlow(s.checkouts, FakePage()) { now }.pay(id, token, { "123" },
                { listOf(SealedOtp.Msg("AXISBK", "OTP 111222 for INR 1,999.00 on card XX0153", now / 1000.0 + 1)) }, { null }, { }, pollMs = 1)
            fail("different amount")
        } catch (e: CheckoutStop) { assertTrue(e.message!!.contains("different amount")) }
        assertEquals("after Pay the bank may have taken it", "unknown", s.payments.get(id)!!.s("status"))
        // no bank message on the phone (test mode sends none): the owner types the code
        val (id2, token2) = approved(s)
        val page = FakePage()
        val row = CheckoutFlow(s.checkouts, page).pay(id2, token2, { "123" }, { emptyList() }, { "123456" }, { }, pollMs = 1)
        assertEquals("123456", page.otpCode)
        assertEquals("success", row.s("status"))
    }

    // ── the sealed reader (same cases as core/sealed_otp.py) ────────────────

    @Test fun theSealedReaderTakesOnlyThisPaymentsCode() {
        val p = SealedOtp.Payment("amazon.in", 499.0, "4242", openedAt = 1000.0)
        fun read(text: String, ts: Double = 1010.0, from: String = "VM-HDFCBK") = SealedOtp.read(listOf(SealedOtp.Msg(from, text, ts)), p)
        assertEquals("382910", read("382910 is your OTP for INR 499.00 at Amazon on card XX4242"))
        assertEquals("771204", read("Your OTP for card ending 4242 is 771204."))
        assertEquals("552211", read("OTP for txn of Rs 499.00 at AMAZON on card 4242 is 552211. Valid 5 min"))
        try { read("OTP 123456 for INR 499.00 at Flipkart on card XX4242"); fail("other shop") } catch (e: SealedOtp.Error) { assertTrue(e.message!!.contains("different merchant")) }
        try { read("OTP 123456 for INR 999.00 on card XX4242"); fail("other amount") } catch (e: SealedOtp.Error) { assertTrue(e.message!!.contains("different amount")) }
        try { read("OTP 123456 for INR 499.00 on card XX4242", ts = 500.0); fail("old") } catch (e: SealedOtp.Error) { assertTrue(e.message!!.contains("No OTP")) }
        try { read("OTP 123456 for INR 499.00 on card XX1111"); fail("another card") } catch (_: SealedOtp.Error) {}
        // the bank named in Settings may send it without the last four
        val q = p.copy(senders = listOf("hdfcbk"))
        assertEquals("998877", SealedOtp.read(listOf(SealedOtp.Msg("VM-HDFCBK", "998877 is your one time password", 1010.0)), q))
        assertNotNull(Regex("\\d+").find(read("Use OTP 4321 to verify INR 499.00 on 4242")))
    }

    @Test fun thePageHelperShipsWithEveryStepTheFlowUses() {
        val js = ctx.assets.open("checkout_agent.js").bufferedReader().use { it.readText() }
        for (cmd in listOf("total", "state", "pickCard", "fill", "unsave", "pay", "noSave", "fillOtp", "otpSubmit", "order"))
            assertTrue(cmd, js.contains("$cmd: function"))
        assertTrue("the bridge name the app listens on", js.contains("window.nammaPay"))
    }
}
