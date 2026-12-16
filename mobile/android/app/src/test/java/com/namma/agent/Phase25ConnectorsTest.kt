package com.namma.agent

import androidx.test.core.app.ApplicationProvider
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.b
import com.namma.agent.data.jsonOf
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.device.DeviceAgent
import com.namma.agent.device.DeviceApi
import com.namma.agent.device.DeviceConnectors
import com.namma.agent.device.DeviceDb
import com.namma.agent.device.OAuthBroker
import com.namma.agent.device.OAuthError
import com.namma.agent.device.PhoneGate
import com.namma.agent.device.Sealer
import com.namma.agent.device.ToolError
import com.namma.agent.device.DeviceVault
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.security.MessageDigest

/** Seals by reversing, so a test can tell a sealed value from a plain one. */
private object ReverseSealer : Sealer, DeviceVault.Sealer {
    override fun seal(plain: String) = "r:" + plain.reversed()
    override fun open(sealed: String) = sealed.removePrefix("r:").reversed()
}

/**
 * Phase 25.5: the connector broker on the phone, against a mocked authorization server.
 * Cases follow `test_connectors.py`: PKCE + single-use state, the signed relay state,
 * refresh after a 401, client authentication, the device grant and the tool toggles.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class Phase25ConnectorsTest {
    private val ctx = ApplicationProvider.getApplicationContext<android.app.Application>()
    private lateinit var server: MockWebServer
    private var now = 1_800_000_000.0

    // The provider's state.
    private var challenge = ""
    private var access = "at1"
    private var devicePolls = 0
    private val seen = mutableListOf<RecordedRequest>()

    private fun form(r: RecordedRequest): Map<String, String> = r.body.readUtf8().split("&").filter { "=" in it }.associate {
        val (k, v) = it.split("=", limit = 2); java.net.URLDecoder.decode(k, "UTF-8") to java.net.URLDecoder.decode(v, "UTF-8")
    }

    private fun s256(v: String) = OAuthBroker.b64url(MessageDigest.getInstance("SHA-256").digest(v.toByteArray()))

    private fun json(code: Int, body: String) = MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(body)

    private var lastForm: Map<String, String> = emptyMap()

    @Before fun up() {
        server = MockWebServer()
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                seen += request
                val auth = request.getHeader("Authorization").orEmpty()
                return when (request.requestUrl!!.encodedPath) {
                    "/token" -> {
                        val f = form(request); lastForm = f
                        when (f["grant_type"]) {
                            "authorization_code" ->
                                if (f["code"] == "good" && s256(f["code_verifier"].orEmpty()) == challenge)
                                    json(200, """{"access_token":"at1","refresh_token":"rt1","expires_in":3600,"scope":["read","write"]}""")
                                else json(400, """{"error":"invalid_grant"}""")
                            "refresh_token" -> if (f["refresh_token"] == "rt1") { access = "at2"; json(200, """{"access_token":"at2","expires_in":3600}""") }
                                else json(400, """{"error":"invalid_grant"}""")
                            "urn:ietf:params:oauth:grant-type:device_code" -> when (++devicePolls) {
                                1 -> json(400, """{"error":"authorization_pending"}""")
                                2 -> json(400, """{"error":"slow_down"}""")
                                else -> json(200, """{"access_token":"at1","refresh_token":"rt1"}""")
                            }
                            else -> json(400, """{"error":"unsupported_grant_type"}""")
                        }
                    }
                    "/device" -> json(200, """{"device_code":"dc1","user_code":"ABCD-1234","verification_uri":"https://acme.test/device","interval":5,"expires_in":600}""")
                    "/revoke" -> MockResponse().setResponseCode(200)
                    "/me" -> if (auth == "Bearer $access") json(200, """{"email":"user1@acme.test","name":"User One"}""") else json(401, "{}")
                    "/items" -> when {
                        auth != "Bearer $access" -> json(401, """{"error":"invalid_token"}""")
                        request.method == "GET" -> json(200, """{"items":[{"name":"Milk","etag":"x1","notes":""}],"nextPageToken":"p2"}""")
                        else -> json(200, """{"id":"i9","created":true}""")
                    }
                    else -> json(404, "{}")
                }
            }
        }
        server.start()
    }

    @After fun down() = server.shutdown()

    private fun spec(extra: String = ""): String {
        val base = server.url("/").toString().trimEnd('/')
        return """[{"id":"acme","title":"Acme","authorize_url":"https://acme.test/authorize","token_url":"$base/token",
            "revoke_url":"$base/revoke","device_url":"$base/device","scopes":["read","write"],"client_auth":"none","pkce":true,
            "api_base":"$base","test_path":"/me","identity_fields":["email"],"docs_url":"https://acme.test/dev",
            "operations":[{"name":"list_items","method":"GET","path":"/items","description":"List items","params":{"q":{"type":"string"}}},
                          {"name":"add_item","method":"POST","path":"/items","description":"Add an item","params":{"name":{"type":"string"}},"required":["name"]},
                          {"name":"get_item","method":"GET","path":"/items/{item_id}","description":"One item"}]
            $extra}]"""
    }

    private fun hub(catalogue: String = spec()): Pair<DeviceConnectors, DeviceDb> {
        val db = DeviceDb(ctx, null)
        return DeviceConnectors(db, ReverseSealer, { catalogue }, clock = { now }) to db
    }

    private suspend fun signIn(h: DeviceConnectors): JsonObject {
        h.patch("acme", jsonOf("client_id" to "cid-1"))
        val start = h.connect("acme", "Work", device = false)
        val url = start.s("authorize_url").toHttpUrl()
        challenge = url.queryParameter("code_challenge").orEmpty()
        return h.complete("acme", "good", url.queryParameter("state").orEmpty())
    }

    // ── the catalogue ───────────────────────────────────────────────────────

    @Test fun theAppShipsTheEightPresetsFromTheServer() {
        val a = DeviceAgent(ctx, dbName = null, sealer = ReverseSealer)
        val ids = a.connectors.specs.map { it.id }
        assertEquals(listOf("digilocker", "dropbox", "github", "microsoft", "notion", "slack", "spotify", "todoist", "zoom"), ids.sorted())
        val ms = a.connectors.spec("microsoft")!!
        assertTrue(ms.authorizeUrl.startsWith("https://login.microsoftonline.com/"))
        assertTrue(ms.operations.any { !it.writes } && ms.operations.any { it.writes })
        assertEquals("authed_user", a.connectors.spec("slack")!!.tokenPath)
        assertFalse(a.connectors.spec("notion")!!.pkce)
        // Nobody is connected, so no tool is offered; each one needs the owner's OAuth app first.
        assertTrue(a.connectors.tools().isEmpty())
        val st = a.connectors.status(ms)
        assertTrue(st.b("needs_client")); assertEquals("namma://oauth/microsoft", st.s("redirect_uri")); assertEquals("device", st.s("runs_on"))
    }

    @Test fun pkceIsTheUnpaddedS256OfTheVerifier() {
        // Same value as Python's base64.urlsafe_b64encode(sha256(v)).rstrip("=") (the server's broker).
        assertEquals("0SsCmK4IQXoJtI4sKS76y6JpaCzKHFBAnNqJZixSVGc", OAuthBroker.pkceChallenge("dBjftJeZ4CVP-mJ92K9mJ0sYGa_q9iNl0w3dM4pT0-q8"))
        val v = OAuthBroker.pkceVerifier()
        assertTrue(v.length in 43..128 && v.all { it.isLetterOrDigit() || it == '-' || it == '_' })
    }

    // ── authorization code + PKCE ───────────────────────────────────────────

    @Test fun signInSavesTheAccountSealedAndTheStateIsSingleUse() = runBlocking {
        val (h, db) = hub()
        val start = run { h.patch("acme", jsonOf("client_id" to "cid-1")); h.connect("acme", "Work", device = false) }
        assertEquals("redirect", start.s("mode"))
        val url = start.s("authorize_url").toHttpUrl()
        assertEquals("cid-1", url.queryParameter("client_id"))
        assertEquals("namma://oauth/acme", url.queryParameter("redirect_uri"))
        assertEquals("S256", url.queryParameter("code_challenge_method"))
        assertEquals("read write", url.queryParameter("scope"))
        challenge = url.queryParameter("code_challenge").orEmpty()
        val state = url.queryParameter("state").orEmpty()

        val done = h.complete("acme", "good", state)
        assertEquals("user1@acme.test", done.s("identity"))
        assertEquals("cid-1", lastForm["client_id"])
        assertEquals("namma://oauth/acme", lastForm["redirect_uri"])
        val acct = h.status(h.spec("acme")!!).objs("accounts").single()
        assertEquals("Work", acct.s("label")); assertEquals("user1@acme.test", acct.s("identity"))
        assertFalse("tokens never reach the screen", h.status(h.spec("acme")!!).toString().contains("at1"))
        // At rest the tokens are sealed.
        assertFalse(db.get("conn_acme_accounts").orEmpty().contains("at1"))
        assertTrue(db.get("conn_acme_accounts").orEmpty().startsWith("r:"))

        try { h.complete("acme", "good", state); fail("a state works once") } catch (e: OAuthError) { assertTrue(e.message!!.contains("expired or was already used")) }
    }

    @Test fun aWrongCodeOrAnExpiredFlowIsRefused() = runBlocking {
        val (h, _) = hub()
        h.patch("acme", jsonOf("client_id" to "cid-1"))
        val url = h.connect("acme", "", false).s("authorize_url").toHttpUrl()
        challenge = url.queryParameter("code_challenge").orEmpty()
        try { h.complete("acme", "stolen", url.queryParameter("state")!!); fail() } catch (e: OAuthError) { assertTrue(e.message!!.contains("rejected the sign-in")) }
        val url2 = h.connect("acme", "", false).s("authorize_url").toHttpUrl()
        now += OAuthBroker.FLOW_TTL_S + 1
        try { h.complete("acme", "good", url2.queryParameter("state")!!); fail() } catch (e: OAuthError) { assertTrue(e.message!!.contains("expired")) }
        // A cancelled sign-in says so and spends the state.
        now = 1_800_000_000.0
        val url3 = h.connect("acme", "", false).s("authorize_url").toHttpUrl()
        try { h.complete("acme", "", url3.queryParameter("state")!!, "access_denied"); fail() } catch (e: OAuthError) { assertTrue(e.message!!.contains("cancelled")) }
        assertEquals(0, h.broker.pending())
    }

    @Test fun withTheRelayTheStateIsSignedAndTamperingIsRefused() = runBlocking {
        val (h, db) = hub()
        db.put("connectors_relay_url", "https://namma-agent.app/oauth/relay.html")
        h.patch("acme", jsonOf("client_id" to "cid-1"))
        val url = h.connect("acme", "", false).s("authorize_url").toHttpUrl()
        assertEquals("https://namma-agent.app/oauth/relay.html", url.queryParameter("redirect_uri"))
        val state = url.queryParameter("state")!!
        val (n, ret, mac) = state.split(".")
        assertEquals("namma://oauth/acme", String(android.util.Base64.decode(ret, android.util.Base64.URL_SAFE or android.util.Base64.NO_PADDING)))
        val evil = OAuthBroker.b64url("https://evil.example/api/oauth/acme/callback".toByteArray())
        try { h.complete("acme", "good", "$n.$evil.$mac"); fail() } catch (e: OAuthError) { assertTrue(e.message!!.contains("altered")) }
        challenge = url.queryParameter("code_challenge")!!
        assertEquals("user1@acme.test", h.complete("acme", "good", state).s("identity"))
    }

    // ── client authentication and odd token replies ─────────────────────────

    @Test fun clientSecretsAreSealedAndSentTheWayTheSpecSays() = runBlocking {
        val (h, db) = hub(spec().replace("\"client_auth\":\"none\"", "\"client_auth\":\"client_secret_basic\""))
        h.patch("acme", jsonOf("client_id" to "cid-1"))
        assertTrue(h.status(h.spec("acme")!!).b("needs_client"))
        try { signIn(h); fail() } catch (e: OAuthError) { assertTrue(e.message!!.contains("client secret")) }
        h.patch("acme", jsonOf("client_secret" to "shh"))
        assertFalse(h.status(h.spec("acme")!!).b("needs_client"))
        assertFalse(db.get("conn_acme_secret").orEmpty().contains("shh"))
        signIn(h)
        val tokenCall = seen.last { it.requestUrl!!.encodedPath == "/token" }
        assertEquals("Basic " + android.util.Base64.encodeToString("cid-1:shh".toByteArray(), android.util.Base64.NO_WRAP), tokenCall.getHeader("Authorization"))
        assertFalse("basic auth keeps the id out of the form", lastForm.containsKey("client_id"))
    }

    @Test fun tokenRepliesCanBeNestedFormEncodedOrA200Error() {
        val (h, _) = hub(spec(""",
            "token_path":"authed_user""""))
        val s = h.spec("acme")!!
        val nested = h.broker.tokensFrom(s, JsonCodec.parseToJsonElement("""{"ok":true,"authed_user":{"access_token":"xoxp","scope":"a,b"}}""") as JsonObject)
        assertEquals("xoxp", nested.accessToken); assertEquals("a,b", nested.scope)
        assertEquals("gho", OAuthBroker.parseBody("access_token=gho&scope=repo&token_type=bearer").s("access_token"))
        assertEquals("bad_verification_code", OAuthBroker.parseBody("""{"error":"bad_verification_code"}""").s("error"))
        try { h.broker.tokensFrom(s, jsonOf("ok" to false)); fail() } catch (e: OAuthError) { assertTrue(e.message!!.contains("no access token")) }
    }

    // ── the device grant ────────────────────────────────────────────────────

    @Test fun theDeviceCodeGrantPollsUntilApproved() = runBlocking {
        val (h, _) = hub()
        h.patch("acme", jsonOf("client_id" to "cid-1"))
        val start = h.connect("acme", "Home", device = true)
        assertEquals("device", start.s("mode")); assertEquals("ABCD-1234", start.s("user_code"))
        val flow = start.s("flow_id")
        assertEquals("pending", h.devicePoll("acme", flow).s("status"))
        assertEquals("pending", h.devicePoll("acme", flow).s("status"))      // too soon: not even sent
        now += 5; assertEquals("slow_down", h.devicePoll("acme", flow).s("status"))
        now += 5; assertEquals("pending", h.devicePoll("acme", flow).s("status"))  // the interval grew to 10
        now += 5; val ok = h.devicePoll("acme", flow)
        assertEquals("ok", ok.s("status")); assertEquals("user1@acme.test", ok.s("identity"))
        assertEquals("expired", h.devicePoll("acme", flow).s("status"))
        assertEquals(3, devicePolls)
    }

    // ── the tools ───────────────────────────────────────────────────────────

    @Test fun readToolsAreOnWritesAreOffAndOutputIsUntrusted() = runBlocking {
        val (h, _) = hub()
        signIn(h)
        val names = h.tools().map { it.name }
        assertEquals(listOf("acme_list_items", "acme_get_item"), names)
        val list = h.tools().first()
        assertFalse(list.destructive)
        assertTrue("what a connector returns is written by others", PhoneGate.untrusted(list.name, list.group))
        val out = list.handler(jsonOf("q" to "milk"))
        assertTrue(out.startsWith("Acme (Work):")); assertTrue(out.contains("Milk"))
        assertFalse("bookkeeping and empty values are slimmed", out.contains("etag") || out.contains("nextPageToken") || out.contains("notes"))
        assertEquals("milk", seen.last { it.requestUrl!!.encodedPath == "/items" }.requestUrl!!.queryParameter("q"))

        h.patch("acme", jsonOf("write" to true))
        val add = h.tools().single { it.name == "acme_add_item" }
        assertTrue("a write asks first", add.destructive)
        assertTrue(add.handler(jsonOf("name" to "Eggs")).contains("i9"))
        assertEquals("""{"name":"Eggs"}""", seen.last { it.method == "POST" && it.requestUrl!!.encodedPath == "/items" }.body.readUtf8())

        val one = h.tools().single { it.name == "acme_get_item" }
        try { one.handler(jsonOf("item_id" to "../admin")); fail() } catch (e: ToolError) { assertTrue(e.message!!.contains("one path segment")) }
        h.patch("acme", jsonOf("read" to false))
        assertEquals(listOf("acme_add_item"), h.tools().map { it.name })
    }

    @Test fun anExpiredTokenIsRefreshedAndA401RetriesOnce() = runBlocking {
        val (h, _) = hub()
        signIn(h)
        access = "at2"                          // the provider revoked at1 early: 401, refresh, retry
        val out = h.tools().first().handler(jsonOf())
        assertTrue(out.contains("Milk"))
        assertEquals("rt1", lastForm["refresh_token"])
        // The refreshed token was saved, and the refresh token kept (the provider sent none).
        now += 7200
        access = "at2"
        assertTrue(h.tools().first().handler(jsonOf()).contains("Milk"))
        assertTrue(h.test("acme", "").b("ok"))
    }

    @Test fun disconnectRevokesAndForgets() = runBlocking {
        val (h, _) = hub()
        signIn(h)
        assertTrue(h.disconnect("acme", ""))
        assertTrue(seen.any { it.requestUrl!!.encodedPath == "/revoke" })
        assertFalse(h.connected("acme"))
        assertTrue(h.tools().isEmpty())
        try { h.call(h.spec("acme")!!, h.spec("acme")!!.op("list_items")!!, jsonOf()); fail() } catch (e: ToolError) { assertTrue(e.message!!.contains("isn't connected")) }
    }

    @Test fun theRoutesSpeakTheServersShapes() = runBlocking {
        val a = DeviceAgent(ctx, dbName = null, sealer = ReverseSealer)
        val api = DeviceApi(a)
        val all = api.get("/api/connectors").objs("connectors")
        assertEquals("google", all.first().s("id"))
        val ms = all.single { it.s("id") == "microsoft" }
        assertTrue(ms.b("needs_client")); assertTrue(ms.b("read")); assertFalse(ms.b("write")); assertFalse(ms.b("connected"))
        assertTrue(api.patch("/api/connectors/microsoft", jsonOf("client_id" to "my-app-id")).b("ok"))
        val r = api.post("/api/connectors/microsoft/connect", jsonOf("label" to "Work"))
        assertTrue(r.b("ok")); assertEquals("redirect", r.s("mode"))
        assertTrue(r.s("authorize_url").startsWith("https://login.microsoftonline.com/"))
        assertEquals("my-app-id", r.s("authorize_url").toHttpUrl().queryParameter("client_id"))
        // Todoist authenticates with a secret: refused until the owner saves one.
        api.patch("/api/connectors/todoist", jsonOf("client_id" to "td"))
        assertTrue(api.get("/api/connectors/todoist").b("needs_client"))
        val dev = api.post("/api/connectors/spotify/connect", jsonOf("device" to true))
        assertFalse(dev.b("ok")); assertTrue(dev.s("error").isNotBlank())
        assertNotNull(a.connectors.spec("zoom"))
    }
}
