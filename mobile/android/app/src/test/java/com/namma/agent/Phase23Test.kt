package com.namma.agent

import androidx.test.core.app.ApplicationProvider
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.obj
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.device.ApprovalKey
import com.namma.agent.device.ApprovalVerifier
import com.namma.agent.device.Base64Codec
import com.namma.agent.device.DeviceAgent
import com.namma.agent.device.DeviceDb
import com.namma.agent.device.DeviceLearning
import com.namma.agent.device.Geo
import com.namma.agent.device.GeoPoint
import com.namma.agent.device.LocationTools
import com.namma.agent.device.MapTools
import com.namma.agent.device.Payments
import com.namma.agent.device.Sealer
import com.namma.agent.device.SpendingCaps
import com.namma.agent.device.ToolError
import com.namma.agent.device.TurnCards
import com.namma.agent.device.Upi
import com.namma.agent.device.attachCard
import com.namma.agent.ui.components.TileMath
import com.namma.agent.ui.components.rupees
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import com.namma.agent.data.ApiException
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.Collections

private object Phase23Sealer : Sealer {
    override fun seal(plain: String) = "sealed:$plain"
    override fun open(sealed: String) = sealed.removePrefix("sealed:")
}

/**
 * Phase 23 on the phone (money and proof) and the 2026-12-15 phone work: embedded
 * map / payment cards, UPI intents with a ledger and caps, fingerprint-signed
 * approvals, and the Learning Room run by the phone's own agent.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class Phase23Test {
    private val ctx = ApplicationProvider.getApplicationContext<android.content.Context>()
    private val server = MockWebServer()
    private val bodies = Collections.synchronizedList(mutableListOf<String>())
    private val events = Collections.synchronizedList(mutableListOf<JsonObject>())
    private val scope = CoroutineScope(Dispatchers.Default)

    @After fun tearDown() { scope.cancel(); runCatching { server.shutdown() }; ApprovalKey.testPublicKey = null }

    private fun ecKeys(): KeyPair = KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair()
    private fun sign(k: KeyPair, message: String): String =
        Base64Codec.encode(Signature.getInstance("SHA256withECDSA").run { initSign(k.private); update(message.toByteArray()); sign() })
    private fun pub(k: KeyPair) = Base64Codec.encode(k.public.encoded)

    // ── embedded cards ──────────────────────────────────────────────────────

    @Test fun cardsAttachInsideATurnAndReadBackAsOneLine() = runBlocking {
        assertFalse("no turn, no card", attachCard("place", jsonOf("title" to "x")))
        val cards = TurnCards()
        withContext(cards) {
            assertTrue(attachCard("route", jsonOf("title" to "Airport", "poly" to "abc")))
            attachCard("route", jsonOf("title" to "Airport", "poly" to "abc"))   // a retried call shows once
        }
        val fences = cards.fences()
        assertEquals(1, Regex("```route").findAll(fences).count())
        val saved = "Here you go.\n\n$fences"
        assertEquals("Here you go.\n\n[route card shown: Airport]", TurnCards.forModel(saved))
        try { cards.add("secret", jsonOf()); fail("unknown card kinds are refused") } catch (_: IllegalArgumentException) {}
    }

    // ── maps ────────────────────────────────────────────────────────────────

    @Test fun polylinesDecodeAndEncode() {
        // Google's documented example.
        val pts = Geo.decode("_p~iF~ps|U_ulLnnqC_mqNvxq`@")
        assertEquals(3, pts.size)
        assertEquals(38.5, pts[0].first, 1e-5); assertEquals(-120.2, pts[0].second, 1e-5)
        assertEquals(43.252, pts[2].first, 1e-5); assertEquals(-126.453, pts[2].second, 1e-5)
        assertEquals("_p~iF~ps|U_ulLnnqC_mqNvxq`@", Geo.encode(pts))
        assertEquals(400, Geo.thin(List(5000) { it / 1000.0 to 0.0 }).size)
    }

    @Test fun geoHelpersFormatAndBuildLinks() {
        assertEquals(GeoPoint(12.97, 77.59), Geo.parseLatLng(" 12.97, 77.59 "))
        assertNull(Geo.parseLatLng("Indiranagar"))
        assertNull(Geo.parseLatLng("95.0, 10.0"))
        assertEquals("850 m", Geo.distance(848.0)); assertEquals("12.4 km", Geo.distance(12_400.0)); assertEquals("150 km", Geo.distance(150_200.0))
        assertEquals("28 min", Geo.duration(28 * 60.0)); assertEquals("1 h 5 min", Geo.duration(65 * 60.0)); assertEquals("2 h", Geo.duration(7200.0))
        val a = GeoPoint(12.97, 77.59, "Home"); val b = GeoPoint(13.1986, 77.7066, "Airport")
        assertEquals("https://www.google.com/maps/dir/?api=1&origin=12.970000,77.590000&destination=13.198600,77.706600&travelmode=walking",
            Geo.directionsUrl(a, b, "walk"))
        assertEquals("google.navigation:q=13.198600,77.706600&mode=b", Geo.navigationUri(b, "bike"))
        assertEquals("Indiranagar, Bengaluru", Geo.areaLabel("Indiranagar", "Bengaluru", "Bangalore Urban"))
        assertEquals("Nellore", Geo.areaLabel(null, null, "Nellore"))
        assertNull(Geo.areaLabel(" ", null, null))
        assertEquals(29_000.0, Geo.haversine(a.lat, a.lng, b.lat, b.lng), 2_000.0)
    }

    @Test fun mercatorTilesFitTheRoute() {
        assertEquals(128.0, TileMath.x(0.0, 0), 1e-9); assertEquals(128.0, TileMath.y(0.0, 0), 1e-9)
        val pts = listOf(12.97 to 77.59, 13.1986 to 77.7066)
        val z = TileMath.fitZoom(pts, 360.0, 200.0, 30.0)
        val span = TileMath.y(12.97, z) - TileMath.y(13.1986, z)
        assertTrue("fits at $z", span <= 140.0)
        assertTrue("and not at ${z + 1}", TileMath.y(12.97, z + 1) - TileMath.y(13.1986, z + 1) > 140.0 ||
            TileMath.x(77.7066, z + 1) - TileMath.x(77.59, z + 1) > 300.0)
        assertTrue(TileMath.tiles(TileMath.x(77.6, z), TileMath.y(13.0, z), 360.0, 200.0, z).size in 2..6)
    }

    @Test fun showRouteAttachesAMapCardFromTheRoutingService() = runBlocking {
        val poly = Geo.encode(listOf(12.97 to 77.59, 13.05 to 77.62, 13.1986 to 77.7066))
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                bodies += request.path.orEmpty()
                return MockResponse().setBody("""{"code":"Ok","routes":[{"distance":34210.5,"duration":2580,"geometry":${JsonPrimitive(poly)},
                    "legs":[{"summary":"Bellary Road","steps":[{"name":"MG Road","maneuver":{"type":"depart"}},
                    {"name":"Bellary Road","maneuver":{"type":"turn","modifier":"left"}},{"name":"","maneuver":{"type":"arrive"}}]}]}]}""")
            }
        }
        server.start()
        val maps = MapTools(ctx, LocationTools(ctx), routeBase = server.url("/").toString().trimEnd('/'))
        val tool = maps.all().first { it.name == "show_route" }
        val cards = TurnCards()
        val out = withContext(cards) { tool.handler(jsonOf("from" to "12.97,77.59", "to" to "13.1986,77.7066", "mode" to "walk")) }
        assertTrue(out, out.contains("34.2 km, about 43 min via Bellary Road"))
        assertTrue(bodies.single().startsWith("/routed-foot/route/v1/driving/77.590000,12.970000;77.706600,13.198600"))
        val card = JsonCodec.parseToJsonElement(cards.fences().substringAfter("```route\n").substringBefore("\n```")).obj()
        assertEquals("walk", card.s("mode")); assertFalse(card.b("straight"))
        assertEquals(listOf("Head out on MG Road", "Turn left onto Bellary Road", "Arrive"), card.a("steps").map { (it as JsonPrimitive).content })
        assertEquals(3, Geo.decode(card.s("poly")).size)
        assertTrue(card.s("maps_url").contains("travelmode=walking"))
    }

    @Test fun aRouteWithNoRoutingServiceStillShowsTheStraightLine() = runBlocking {
        server.dispatcher = object : Dispatcher() { override fun dispatch(request: RecordedRequest) = MockResponse().setResponseCode(503) }
        server.start()
        val maps = MapTools(ctx, LocationTools(ctx), routeBase = server.url("/").toString().trimEnd('/'))
        val cards = TurnCards()
        val out = withContext(cards) { maps.all().first { it.name == "show_route" }.handler(jsonOf("from" to "12.97,77.59", "to" to "13.0,77.6")) }
        assertTrue(out, out.contains("straight line"))
        assertTrue(cards.fences().contains("\"straight\":true"))
    }

    // ── UPI, caps and the ledger (23.3 / 23.5) ──────────────────────────────

    @Test fun upiIntentsAreBuiltForEachPayee() {
        assertTrue(Upi.validVpa("ravi.k@okaxis")); assertTrue(Upi.validVpa("9876543210@ybl"))
        assertFalse(Upi.validVpa("ravi")); assertFalse(Upi.validVpa("@okaxis")); assertFalse(Upi.validVpa("ravi@1bank"))
        // No tr: UPI apps decline a person-to-person intent that carries one.
        assertEquals("upi://pay?pa=ravi.k%40okaxis&pn=Ravi%20K&am=450.50&cu=INR&tn=Dinner%20%26%20movie",
            Upi.uri("ravi.k@okaxis", "Ravi K", 450.5, "Dinner & movie", "NA1"))
        assertEquals("upi://pay?pa=shop%40paytm&am=99.00&cu=INR", Upi.uri("shop@paytm", "", 99.0, "", "NA2"))
        try { Upi.uri("x@ybl", "", 0.0, "", "r"); fail() } catch (_: IllegalArgumentException) {}
        try { Upi.uri("x@ybl", "", 100_000.01, "", "r"); fail() } catch (_: IllegalArgumentException) {}
    }

    @Test fun upiResultsAreParsed() {
        assertEquals(mapOf("status" to "success", "txn_id" to "T1", "txn_ref" to "NA1", "approval_ref" to "99", "response_code" to "00"),
            Upi.parseResponse("txnId=T1&responseCode=00&Status=SUCCESS&txnRef=NA1&ApprovalRefNo=99"))
        assertEquals("failure", Upi.parseResponse("status=FAILURE&txnRef=NA1").getValue("status"))
        // what the owner's UPI app returned on 2026-12-15 (shown as "Txn null" before)
        assertEquals(mapOf("status" to "submitted", "response_code" to "02"), Upi.parseResponse("txnId=null&responseCode=02&Status=SUBMITTED"))
        assertEquals("submitted", Upi.parseResponse("Status=Submitted").getValue("status"))
        assertEquals("unknown", Upi.parseResponse(null).getValue("status"))
        assertEquals("₹1,20,000.50", rupees(120_000.5)); assertEquals("₹450.00", rupees(450.0))
    }

    @Test fun capsAreEnforcedInCode() {
        val caps = SpendingCaps(monthly = 5_000.0, perPayment = 2_000.0, perPayee = mapOf("shop@ybl" to 1_000.0), enabled = true)
        assertNull(caps.refuse(1_500.0, "asha@ybl", 0.0, 0.0))
        assertTrue(caps.refuse(2_500.0, "asha@ybl", 0.0, 0.0)!!.contains("per-payment"))
        assertTrue(caps.refuse(1_500.0, "asha@ybl", 4_000.0, 0.0)!!.contains("budget"))
        assertTrue(caps.refuse(600.0, "Shop@ybl", 0.0, 500.0)!!.contains("cap for"))
        assertTrue(caps.copy(enabled = false).refuse(1.0, "asha@ybl", 0.0, 0.0)!!.contains("switched off"))
    }

    private fun payments(key: KeyPair?): Payments {
        val db = DeviceDb(ctx, null)
        return Payments(db, ApprovalVerifier({ key?.let(::pub) }))
    }

    @Test fun aPaymentNeedsAValidFingerprintSignatureBeforeTheLinkIsReleased() {
        val keys = ecKeys()
        val p = payments(keys)
        val row = p.create("ravi@okaxis", "Ravi", 450.0, "Dinner", "s1")
        assertEquals("pending", row.s("status"))
        val ch = p.challenge(row.s("id"))
        assertTrue(ch.b("ok"))
        // a tap without a signature, a wrong key, and a signature over something else all fail
        assertFalse(p.authorize(row.s("id"), ch.s("nonce"), "", keyless = false).b("ok"))
        assertFalse(p.authorize(row.s("id"), ch.s("nonce"), sign(ecKeys(), ch.s("message")), keyless = false).b("ok"))
        assertFalse(p.authorize(row.s("id"), ch.s("nonce"), sign(keys, ch.s("message") + "x"), keyless = false).b("ok"))
        // the real one
        val ok = p.authorize(row.s("id"), ch.s("nonce"), sign(keys, ch.s("message")), keyless = false)
        assertTrue(ok.toString(), ok.b("ok"))
        assertEquals("upi://pay?pa=ravi%40okaxis&pn=Ravi&am=450.00&cu=INR&tn=Dinner", ok.s("uri"))
        assertEquals("authorized", p.get(row.s("id"))!!.s("status"))
        assertEquals("fingerprint-signed", p.get(row.s("id"))!!.s("approval"))
        // the same nonce can't pay twice
        assertFalse(p.authorize(row.s("id"), ch.s("nonce"), sign(keys, ch.s("message")), keyless = false).b("ok"))
    }

    @Test fun thePaymentQrHandedToTheUpiAppCarriesTheExactLink() {
        val link = Upi.uri("9398542229@fam", "Test", 1.0, "Test payment", "NA1")
        val bmp = com.namma.agent.device.UpiHandoff.qr(link, 360)
        val px = IntArray(360 * 360).also { bmp.getPixels(it, 0, 360, 0, 0, 360, 360) }
        val src = com.google.zxing.RGBLuminanceSource(360, 360, px)
        val read = com.google.zxing.qrcode.QRCodeReader().decode(com.google.zxing.BinaryBitmap(com.google.zxing.common.HybridBinarizer(src)))
        assertEquals(link, read.text)
        assertFalse(read.text.contains("tr="))
    }

    @Test fun aPaymentToAPersonIsPaidInTheUpiAppAndReportedBack() {
        // UPI apps decline a payment to a person that another app starts (owner's phone,
        // 2026-12-15): the user pays to the UPI ID in their app and says how it went.
        val keys = ecKeys()
        val p = payments(keys)
        val row = p.create("9398542229@fam", "Test", 1.0, "Test payment", "s1")
        try { p.manual(row.s("id"), paid = true); fail("not authorized yet") } catch (_: ApiException) {}
        fun authorize(id: String) {
            val ch = p.challenge(id)
            assertTrue(p.authorize(id, ch.s("nonce"), sign(keys, ch.s("message")), keyless = false).b("ok"))
        }
        authorize(row.s("id"))
        // "it didn't go through": the card can be paid again, and it no longer counts
        assertEquals("pending", p.manual(row.s("id"), paid = false).s("status"))
        assertEquals(0.0, p.spent(), 0.001)
        authorize(row.s("id"))
        val paid = p.manual(row.s("id"), paid = true)
        assertEquals("success", paid.s("status"))
        assertTrue(paid.s("outcome").contains("you said"))
        assertEquals(1.0, p.spent(), 0.001)
        try { p.manual(row.s("id"), paid = false); fail("already reported") } catch (_: ApiException) {}
    }

    @Test fun theOutcomeLandsInTheLedger() {
        val p = payments(null)
        val row = p.create("ravi@okaxis", "Ravi", 200.0, "", "s1")
        assertTrue(p.authorize(row.s("id"), "", "", keyless = true).let { it.b("ok") || it.s("error").contains("key") })
        // the link carries no tr, so the app's own txnRef is just recorded
        assertEquals("success", p.result(row.s("id"), "txnId=T9&Status=SUCCESS&txnRef=APP123", false).s("status"))
        assertEquals("T9", p.get(row.s("id"))!!.s("txn_id"))
        val failed = p.create("shop@ybl", "", 50.0, "", "s1")
        assertEquals("failure", p.result(failed.s("id"), "Status=FAILURE", false).s("status"))
        // a failed one can be paid again; a cancelled one goes back to waiting
        assertTrue(p.challenge(failed.s("id")).b("ok"))
        val c = p.create("shop@ybl", "", 10.0, "", "s1")
        assertEquals("pending", p.result(c.s("id"), null, cancelled = true).s("status"))
        assertEquals(200.0, p.spent(), 1e-9)   // paid 200; the failed 50 and the never-paid 10 don't count
    }

    @Test fun theLedgerRefusesPaymentsOverTheCaps() {
        val p = payments(null)
        p.saveCaps(jsonOf("monthly" to 1_000.0, "per_payment" to 600.0))
        val paid = p.create("asha@ybl", "", 500.0, "", "s")
        p.create("chitra@ybl", "", 590.0, "", "s")   // never paid: doesn't hold budget
        assertEquals("success", p.result(paid.s("id"), "Status=SUCCESS&txnRef=${paid.s("ref")}", false).s("status"))
        try { p.create("asha@ybl", "", 700.0, "", "s"); fail() } catch (e: ToolError) { assertTrue(e.message!!.contains("per-payment")) }
        try { p.create("bala@ybl", "", 600.0, "", "s"); fail() } catch (e: ToolError) { assertTrue(e.message!!.contains("budget")) }
        p.saveCaps(jsonOf("enabled" to false))
        try { p.create("bala@ybl", "", 1.0, "", "s"); fail() } catch (e: ToolError) { assertTrue(e.message!!.contains("switched off")) }
        try { p.create("not-a-upi-id", "", 1.0, "", "s"); fail() } catch (e: ToolError) { assertTrue(e.message!!.contains("UPI ID")) }
    }

    // ── signed approvals (23.1) ─────────────────────────────────────────────

    @Test fun approvalChallengesAreSingleUseBoundToTheActionAndExpire() {
        val keys = ecKeys()
        var now = 1_000_000L
        val v = ApprovalVerifier({ pub(keys) }, clock = { now })
        val action = jsonOf("tool" to "gmail_send", "args" to jsonOf("to" to "a@b.c", "subject" to "Hi"))
        val ch = v.issue(action)
        // field order doesn't change the hash
        assertEquals(ch.actionHash, ApprovalVerifier.actionHash(jsonOf("args" to jsonOf("subject" to "Hi", "to" to "a@b.c"), "tool" to "gmail_send")))
        assertTrue(v.verify(ch.nonce, jsonOf("tool" to "gmail_send", "args" to jsonOf("to" to "evil@x.y", "subject" to "Hi")), sign(keys, ch.message))
            is ApprovalVerifier.Result.Refused)
        assertTrue(v.verify(ch.nonce, action, sign(ecKeys(), ch.message)) is ApprovalVerifier.Result.Refused)
        assertEquals(ApprovalVerifier.Result.Ok, v.verify(ch.nonce, action, sign(keys, ch.message)))
        assertTrue((v.verify(ch.nonce, action, sign(keys, ch.message)) as ApprovalVerifier.Result.Refused).reason.contains("replayed"))
        val late = v.issue(action)
        now += ApprovalVerifier.TTL_MS + 1
        assertTrue((v.verify(late.nonce, action, sign(keys, late.message)) as ApprovalVerifier.Result.Refused).reason.contains("expired"))
    }

    @Test fun theActionHashMatchesTheServer() {
        // The same vector is asserted in namma_agent/tests/test_capabilities.py.
        val action = jsonOf("tool" to "upi_pay", "args" to jsonOf("upi_id" to "ravi@okaxis", "amount" to 450.5, "note" to "Dinner – ₹"))
        assertEquals("{\"args\":{\"amount\":450.5,\"note\":\"Dinner – ₹\",\"upi_id\":\"ravi@okaxis\"},\"tool\":\"upi_pay\"}", ApprovalVerifier.canonical(action))
        assertEquals("49f230c0f05d03d5a058fdb2b2603bf56fbe0df395a55c722777c153e8896a8c", ApprovalVerifier.actionHash(action))
    }

    private fun sse(vararg chunks: String) = MockResponse().setHeader("Content-Type", "text/event-stream").setBody(chunks.joinToString("") { "data: $it\n\n" })
    private fun text(t: String) = sse("""{"choices":[{"delta":{"content":${JsonPrimitive(t)}}}]}""", "[DONE]")
    private fun call(name: String, args: String) = sse(
        """{"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c0","function":{"name":"$name","arguments":${JsonPrimitive(args)}}}]}}]}""", "[DONE]")

    private fun agent(route: (String) -> MockResponse): DeviceAgent {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse { val b = request.body.readUtf8(); bodies += b; return route(b) }
        }
        server.start()
        File(ctx.filesDir, "workspace").deleteRecursively()
        val a = DeviceAgent(ctx, dbName = null, sealer = Phase23Sealer)
        a.addModel("test", "openai_compat", server.url("/v1").toString().trimEnd('/'), "test-model", "Test", "sk-test")
        scope.launch { a.events.collect { events += it } }
        Thread.sleep(150)
        return a
    }

    private fun waitFor(type: String): JsonObject {
        val until = System.currentTimeMillis() + 10_000
        while (System.currentTimeMillis() < until) { synchronized(events) { events.firstOrNull { it.s("type") == type } }?.let { return it }; Thread.sleep(25) }
        throw AssertionError("no $type")
    }

    @Test fun aRiskyStepNeedsTheFingerprintSignatureNotJustATap() {
        val keys = ecKeys()
        ApprovalKey.testPublicKey = pub(keys)
        val a = agent { body -> if (body.contains("\"role\":\"tool\"")) text("ok") else call("delete_file", """{"path":"a.txt"}""") }
        a.db.put("approval_biometric", "all")
        a.updateSettings(jsonOf("auto_approve" to true))   // Auto mode doesn't skip a signed step
        val f = File(a.tools.workspace, "a.txt").apply { parentFile?.mkdirs(); writeText("x") }
        a.startTurn("Delete a.txt", null, "agent", "r1", "r1", null)
        val ask = waitFor("approval_request")
        val ch = ask.o("challenge")
        assertTrue(ch.s("nonce").isNotBlank())
        a.answerApproval(ask.s("id"), true, "once")   // Allow, but no signature
        waitFor("turn_result")
        assertTrue(f.exists())
        assertTrue(bodies.last().contains("NOT approved"))
        events.clear()
        a.startTurn("Delete a.txt", null, "agent", "r2", "r2", null)
        val ask2 = waitFor("approval_request")
        a.answerApproval(ask2.s("id"), true, "session", ask2.o("challenge").s("nonce"), sign(keys, ask2.o("challenge").s("message")))
        waitFor("turn_result")
        assertFalse("signed: it ran", f.exists())
    }

    @Test fun preparingAPaymentCardAsksNothingThePayButtonIsTheSignedStep() {
        ApprovalKey.testPublicKey = pub(ecKeys())
        val a = agent { body -> if (body.contains("\"role\":\"tool\"")) text("Tap Pay when you're ready.")
            else call("upi_pay", """{"upi_id":"ravi@okaxis","amount":120,"name":"Ravi","note":"Chai"}""") }
        a.startTurn("Pay Ravi 120 for chai", null, "agent", "p1", "p1", null)
        waitFor("turn_result")
        assertFalse(synchronized(events) { events.any { it.s("type") == "approval_request" } })
        val row = a.payments.list().single()
        assertEquals("pending", row.s("status")); assertEquals(120.0, row.d("amount")!!, 1e-9)
        assertEquals(0.0, a.payments.spent(), 1e-9)   // not paid, so it holds no budget
        val reply = a.db.turns(a.db.sessions().first().s("id")).last().s("content")
        assertTrue(reply, reply.contains("```payment"))
        // …and Pay itself refuses without the fingerprint signature
        val ch = a.payments.challenge(row.s("id"))
        assertFalse(a.payments.authorize(row.s("id"), ch.s("nonce"), "", keyless = true).b("ok"))
    }

    // ── the Learning Room on the phone ──────────────────────────────────────

    @Test fun questionsNormalizeHideTheirKeyAndGradeInCode() {
        fun q(spec: String) = DeviceLearning.normalize(JsonCodec.parseToJsonElement(spec).obj())
        val (single, _) = q("""{"qtype":"mcq","prompt":"2+2?","options":["3","4","5"],"answer":"4","explanation":"Add."}""")
        assertEquals("single", single!!.s("qtype")); assertEquals(1, single.d("answer")!!.toInt())
        val pub = DeviceLearning.public(single, "q1")
        assertNull(pub["answer"]); assertNull(pub["explanation"]); assertEquals("q1", pub.s("id"))
        assertTrue(DeviceLearning.grade(single, JsonPrimitive(1)).correct!!)
        assertFalse(DeviceLearning.grade(single, JsonPrimitive(0)).correct!!)
        assertEquals("4", DeviceLearning.grade(single, JsonPrimitive(0)).expected)

        val multi = q("""{"qtype":"multi","prompt":"Primes?","options":["2","4","5","9"],"answer":[0,2]}""").first!!
        val half = DeviceLearning.grade(multi, JsonArray(listOf(JsonPrimitive(0), JsonPrimitive(1))))
        assertFalse(half.correct!!); assertEquals(0.0, half.score!!, 1e-9)
        assertTrue(DeviceLearning.grade(multi, JsonArray(listOf(JsonPrimitive(2), JsonPrimitive(0)))).correct!!)

        val num = q("""{"qtype":"numeric","prompt":"pi?","answer":3.14,"tolerance":0.01}""").first!!
        assertTrue(DeviceLearning.grade(num, JsonPrimitive("3.145")).correct!!)
        assertFalse(DeviceLearning.grade(num, JsonPrimitive("3.2")).correct!!)

        val blank = q("""{"qtype":"fill_blank","prompt":"H2O is ___","answer":["water","Water."]}""").first!!
        assertTrue(DeviceLearning.grade(blank, JsonPrimitive("  WATER ")).correct!!)

        val order = q("""{"qtype":"ordering","prompt":"Order","options":["a","b","c"],"answer":[2,0,1]}""").first!!
        assertTrue(DeviceLearning.grade(order, JsonArray(listOf(2, 0, 1).map(::JsonPrimitive))).correct!!)
        assertEquals(1.0 / 3, DeviceLearning.grade(order, JsonArray(listOf(2, 1, 0).map(::JsonPrimitive))).score!!, 0.01)

        val essay = q("""{"qtype":"explain","prompt":"Why?","rubric":"mentions X"}""").first!!
        assertFalse(DeviceLearning.grade(essay, JsonPrimitive("because")).graded)
        assertTrue(q("""{"qtype":"single","prompt":"?","options":["a"]}""").second.contains("at least 2"))
        assertTrue(q("""{"qtype":"riddle","prompt":"?"}""").second.contains("unknown qtype"))
        assertEquals("q9" to jsonOf("response" to 1), DeviceLearning.parseAnswer("[answer q=q9] {\"response\":1}"))
    }

    @Test fun learningRoutesServeTheScreensShapes() = runBlocking {
        val a = DeviceAgent(ctx, dbName = null, sealer = Phase23Sealer)
        val api = com.namma.agent.device.DeviceApi(a)
        val topic = api.post("/api/learning", jsonOf("topic" to "Photosynthesis", "depth" to "deep")).o("topic")
        assertEquals("deep", topic.s("depth")); assertEquals(0, topic.o("progress").d("total")!!.toInt())
        a.learning.setPlan(topic.s("id"), listOf(jsonOf("title" to "Light"), jsonOf("title" to "Calvin cycle", "summary" to "Fixing carbon")))
        val again = a.learning.setPlan(topic.s("id"), listOf(jsonOf("title" to "Calvin cycle"), jsonOf("title" to "Light"), jsonOf("title" to "C4 plants")))
        val first = a.learning.topic(topic.s("id"))!!.objs("plan")
        assertEquals(listOf("Calvin cycle", "Light", "C4 plants"), again.objs("plan").map { it.s("title") })
        assertEquals("ids are kept when modules move", 3, first.map { it.s("id") }.toSet().size)
        val list = api.get("/api/learning").objs("topics")
        assertEquals(listOf("Photosynthesis"), list.map { it.s("title") })
        val path = api.post("/api/learning/${topic.s("id")}/session").s("session_id")
        assertEquals(path, api.post("/api/learning/${topic.s("id")}/session").s("session_id"))
        val detail = api.get("/api/sessions/$path")
        assertEquals("learning", detail.o("room").s("room")); assertEquals("Paedagogus", detail.o("room").s("role"))
        assertEquals("Photosynthesis", detail.o("topic").s("title"))
        assertTrue(api.get("/api/learning/${topic.s("id")}").o("insights").o("quiz").isNotEmpty())
        assertTrue(api.delete("/api/learning/${topic.s("id")}").b("ok"))
        assertFalse(a.db.sessionExists(path))
    }

    @Test fun aLessonChatIsLockedToTheTeacherAndAnswersAreGradedBeforeTheModelSeesThem() {
        val a = agent { body ->
            when {
                body.contains("Graded in code") -> text("Exactly right!")
                body.contains("\"role\":\"tool\"") -> text("Quick check:")
                else -> call("ask_question", """{"qtype":"single","prompt":"Which gas do plants take in?","options":["O2","CO2"],"answer":1}""")
            }
        }
        val t = a.learning.create("Photosynthesis", "solid", listOf(jsonOf("title" to "Inputs"), jsonOf("title" to "Outputs")))
        val mid = t.objs("plan").first().s("id")
        val (sid, created) = a.learning.session(t.s("id"), mid)
        assertTrue(created)
        val r = runBlocking { a.runUnattended("Teach me", sessionId = sid) }
        assertTrue(r.error, r.ok)
        // the teacher's prompt and tools, not the general agent's
        assertTrue(bodies.first().contains("ask_question")); assertFalse(bodies.first().contains("delete_file"))
        assertTrue(bodies.first().contains("you are Magister"))
        // the card is in the saved reply, without its answer key
        val reply = a.db.turns(sid).last().s("content")
        assertTrue(reply, reply.contains("```question"))
        val card = JsonCodec.parseToJsonElement(reply.substringAfter("```question\n").substringBefore("\n```")).obj()
        assertNull(card["answer"])
        val qid = card.s("id")
        // the answer is graded in code; the model is told the grade
        val r2 = runBlocking { a.runUnattended("[answer q=$qid] {\"response\":1,\"confidence\":\"high\"}", sessionId = sid) }
        assertTrue(r2.ok)
        assertTrue(bodies.last().contains("I answered: CO2 (confidence: high)"))
        assertTrue(bodies.last().contains("Graded in code: correct"))
        assertFalse("the earlier card goes back as one line", bodies.last().contains("\"options\":[\"O2\""))
        val states = a.sessionDetail(sid)!!.o("questions")
        assertEquals(true, (states.o(qid).o("attempt")["correct"] as JsonPrimitive).content.toBoolean())
        assertNotNull(synchronized(events) { events.firstOrNull { it.s("type") == "question_graded" } })
    }

    // ---- Phase 23, finishing round: the linked server's approvals and its sealed OTP reader ----

    @Test fun `the phone hashes an action exactly like the server`() {
        // The same call hashed by core/approval_signing.py (python): the phone re-derives it
        // before signing, so a server that changed the call can't get it signed.
        val action = JsonCodec.parseToJsonElement(
            """{"tool":"card_checkout","args":{"merchant":"amazon.in","amount":499.0,"note":"₹ cable \"x\"","items":[1,2.5,true,null]}}""",
        ) as kotlinx.serialization.json.JsonObject
        assertEquals("038f1f516a628b5395b24bd9d1553ed185ec7a2c2f49516c7266a4c428adb0fd", ApprovalVerifier.actionHash(action))
    }

    @Test fun `only fresh code-like SMS reach the sealed reader`() {
        val now = 1_000_000L
        val items = listOf(
            com.namma.agent.device.SealedText("HDFCBK", "123456 is the OTP for INR 499.00 at AMAZON on card XX4242", now),
            com.namma.agent.device.SealedText("Mom", "call me when you're free", now),
            com.namma.agent.device.SealedText("HDFCBK", "Your OTP is 654321", now - 600_000),
            com.namma.agent.device.SealedText("VK-SBI", "Use verification code 8812 to continue", now + 10),
        )
        val out = com.namma.agent.device.NotificationTools.otpLike(items, now - 1000)
        assertEquals(listOf("VK-SBI", "HDFCBK"), out.map { it.from })
    }

    @Test fun `the hello offers the sealed reader as internal only when the bridge is on`() {
        val on = com.namma.agent.data.PhoneBridge.hello("Redmi", emptyList(), sealedSms = true)
        val spec = on.objs("tools").single()
        assertEquals("sealed_sms", spec.s("name"))
        assertTrue(spec.b("internal"))
        assertTrue(com.namma.agent.data.PhoneBridge.hello("Redmi", emptyList()).objs("tools").isEmpty())
    }

    @Test fun `the app declares the biometric permission the fingerprint prompt needs`() {
        // Found on the Redmi (2026-12-15): Pay failed with "Must have USE_BIOMETRIC permission".
        val manifest = listOf("src/main/AndroidManifest.xml", "app/src/main/AndroidManifest.xml")
            .map { java.io.File(it) }.first { it.exists() }.readText()
        assertTrue(manifest.contains("android.permission.USE_BIOMETRIC"))
    }
}
