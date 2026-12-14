package com.namma.agent

import androidx.test.core.app.ApplicationProvider
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.b
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.s
import com.namma.agent.device.DeviceAgent
import com.namma.agent.device.DeviceApi
import com.namma.agent.device.DeviceDb
import com.namma.agent.device.DeviceVault
import com.namma.agent.device.PhoneGate
import com.namma.agent.device.Sealer
import com.namma.agent.device.SmallTools
import com.namma.agent.device.ToolError
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

private object SmallSealer : Sealer, DeviceVault.Sealer {
    override fun seal(plain: String) = "x:" + plain.reversed()
    override fun open(sealed: String) = sealed.removePrefix("x:").reversed()
}

/** Phase 25.8: weather, news, Home Assistant, goals and Telegram on the phone (mocked services). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class Phase25SmallToolsTest {
    private val ctx = ApplicationProvider.getApplicationContext<android.app.Application>()
    private lateinit var server: MockWebServer
    private val seen = mutableListOf<Pair<RecordedRequest, String>>()
    private var now = 1_800_000_000.0

    @Before fun up() {
        server = MockWebServer()
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val body = request.body.readUtf8()
                seen += request to body
                val path = request.requestUrl!!.encodedPath
                fun json(s: String, code: Int = 200) = MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(s)
                return when {
                    path == "/geo" -> if (request.requestUrl!!.queryParameter("name") == "Nowhere") json("""{"generationtime_ms":0.1}""")
                        else json("""{"results":[{"name":"Mysuru","country":"India","latitude":12.3,"longitude":76.6}]}""")
                    path == "/forecast" -> json("""{"current":{"temperature_2m":24.1,"apparent_temperature":25.0,"relative_humidity_2m":61,"wind_speed_10m":9.4,"weather_code":2}}""")
                    path.startsWith("/botTOKEN123/sendMessage") -> json("""{"ok":true,"result":{"message_id":7}}""")
                    path.startsWith("/botBAD/sendMessage") -> json("""{"ok":false,"description":"Unauthorized"}""", 401)
                    path == "/api/states/light.bedroom" -> if (request.getHeader("Authorization") == "Bearer ha-token") json("""{"entity_id":"light.bedroom","state":"off"}""") else json("{}", 401)
                    path.startsWith("/api/services/") -> json("""[{"entity_id":"light.bedroom","state":"on"}]""")
                    else -> json("{}", 404)
                }
            }
        }
        server.start()
    }

    @After fun down() = server.shutdown()

    private fun base() = server.url("/").toString().trimEnd('/')
    private fun tools(db: DeviceDb = DeviceDb(ctx, null)) =
        SmallTools(db, SmallSealer, clock = { now }, geoUrl = "${base()}/geo", forecastUrl = "${base()}/forecast", telegramApi = base())

    @Test fun weatherIsLookedUpAndCachedForHalfAnHour() = runBlocking {
        val t = tools()
        assertEquals("Weather in Mysuru, India: partly cloudy, 24.1°C (feels like 25.0°C), humidity 61%, wind 9.4 km/h.", t.weather("Mysuru"))
        val calls = seen.size
        t.weather("mysuru"); assertEquals("cached", calls, seen.size)
        now += SmallTools.WEATHER_TTL_S + 1
        t.weather("Mysuru"); assertEquals(calls + 2, seen.size)
        try { t.weather("Nowhere"); fail() } catch (e: ToolError) { assertTrue(e.message!!.contains("couldn't find a place")) }
        try { t.weather(" "); fail() } catch (e: ToolError) { assertTrue(e.message!!.contains("location is required")) }
    }

    @Test fun rssAndAtomFeedsAreRead() {
        val rss = """<?xml version="1.0"?><rss><channel><title>Feed</title><item><title>First story</title><link>https://a.example/1</link></item>
            <item><title><![CDATA[Second & more]]></title><link>https://a.example/2</link></item></channel></rss>"""
        assertEquals(listOf("First story" to "https://a.example/1", "Second & more" to "https://a.example/2"), SmallTools.parseFeed(rss, 5))
        val atom = """<feed xmlns="http://www.w3.org/2005/Atom"><title>F</title><entry><title>Atom one</title><link href="https://b.example/x"/></entry></feed>"""
        assertEquals(listOf("Atom one" to "https://b.example/x"), SmallTools.parseFeed(atom, 5))
        assertEquals(1, SmallTools.parseFeed(rss, 1).size)
        assertTrue("headlines taint the turn", PhoneGate.untrusted("get_news"))
    }

    @Test fun goalsAreTracked() = runBlocking {
        val t = tools()
        val by = t.tools().associateBy { it.name }
        assertEquals("Goal #1 added: Run 5k", by.getValue("add_goal").handler(jsonOf("title" to "Run 5k", "target" to "March")))
        by.getValue("add_goal").handler(jsonOf("title" to "Read 12 books"))
        assertEquals("Goal #1 now at 100%. Done — well done!", by.getValue("update_goal_progress").handler(jsonOf("id" to 1, "progress" to 140)))
        assertTrue(by.getValue("list_goals").handler(jsonOf()).contains("#1: Run 5k — 100% (target: March)"))
        assertTrue(by.getValue("remove_goal").destructive)
        by.getValue("remove_goal").handler(jsonOf("id" to 2))
        assertEquals(1, t.goals().size)
        try { by.getValue("remove_goal").handler(jsonOf("id" to 9)); fail() } catch (e: ToolError) {}
    }

    @Test fun homeAssistantAppearsOnceSetUpAndItsWritesAsk() = runBlocking {
        val db = DeviceDb(ctx, null)
        val t = tools(db)
        assertFalse(t.tools().any { it.name.startsWith("ha_") })
        t.save(jsonOf("home_assistant" to jsonOf("url" to "${base()}/", "token" to "ha-token", "aliases" to jsonOf("bedroom lights" to "light.bedroom"))))
        assertFalse("the token is sealed", db.get("smart_home_token").orEmpty().contains("ha-token"))
        assertFalse(t.status().toString().contains("ha-token"))
        val by = t.tools().associateBy { it.name }
        assertFalse(by.getValue("ha_get_state").destructive)
        assertTrue(by.getValue("ha_turn_on").destructive && by.getValue("ha_turn_off").destructive && by.getValue("ha_set_temperature").destructive)
        assertEquals("light.bedroom is off", by.getValue("ha_get_state").handler(jsonOf("entity" to "Bedroom Lights")))
        assertEquals("Called light.turn_on on light.bedroom.", by.getValue("ha_turn_on").handler(jsonOf("entity" to "bedroom lights")))
        assertEquals("""{"entity_id":"light.bedroom"}""", seen.last().second)
        try { by.getValue("ha_set_temperature").handler(jsonOf("entity" to "light.bedroom", "temperature" to 22)); fail() } catch (e: ToolError) {}
        assertFalse(t.save(jsonOf("home_assistant" to jsonOf("url" to "not a url"))).b("ok"))
    }

    @Test fun telegramSendsToTheOwnersChatOnlyOnceSetUp() = runBlocking {
        val db = DeviceDb(ctx, null)
        val t = tools(db)
        assertFalse(t.tools().any { it.name == "telegram_send" })
        t.save(jsonOf("telegram" to jsonOf("token" to "TOKEN123", "chat_id" to "4242")))
        val send = t.tools().single { it.name == "telegram_send" }
        assertTrue(send.destructive)
        assertEquals("Sent to your Telegram chat.", send.handler(jsonOf("text" to "Hello from the phone")))
        val sent = JsonCodec.parseToJsonElement(seen.last().second) as JsonObject
        assertEquals("4242", sent.s("chat_id")); assertEquals("Hello from the phone", sent.s("text"))
        assertFalse(db.get("telegram_token").orEmpty().contains("TOKEN123"))
        t.save(jsonOf("telegram" to jsonOf("token" to "BAD")))
        try { t.telegramSend("x"); fail() } catch (e: ToolError) { assertTrue(e.message!!.contains("Unauthorized")) }
    }

    @Test fun theRoutesNeverShowATokenAndTheBriefGetsTheWeather() = runBlocking {
        val a = DeviceAgent(ctx, dbName = null, sealer = SmallSealer)
        val api = DeviceApi(a)
        val st = api.post("/api/device/integrations", jsonOf("telegram" to jsonOf("token" to "TOKEN123", "chat_id" to "1")))
        assertTrue(st.o("telegram").b("has_token")); assertFalse(st.toString().contains("TOKEN123"))
        assertTrue(a.toolCatalog().any { it.name == "telegram_send" })
        assertTrue(a.toolCatalog().any { it.name == "get_weather" } && a.toolCatalog().any { it.name == "get_news" })
        // Settings → Proactivity keeps the brief's place.
        api.post("/api/proactivity", jsonOf("brief" to jsonOf("location" to "Mysuru")))
        assertEquals("Mysuru", api.get("/api/proactivity").o("settings").o("brief").s("location"))
    }
}
