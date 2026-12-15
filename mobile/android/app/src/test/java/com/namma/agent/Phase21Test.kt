package com.namma.agent

import com.namma.agent.data.PhoneBridge
import com.namma.agent.data.b
import com.namma.agent.data.jsonOf
import com.namma.agent.data.s
import com.namma.agent.device.PhoneTool
import com.namma.agent.device.PlatformTools
import com.namma.agent.device.ToolError
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZoneId

/** Phase 21.0 (the bridge) and 21.1 (phone controls): the parts that don't need a phone. */
class Phase21Test {
    private fun tool(name: String, group: String, destructive: Boolean = false, run: suspend (JsonObject) -> String = { "ran $name" }) =
        PhoneTool(name, "does $name", jsonOf("type" to "object"), destructive = destructive, group = group, handler = run)

    @Test fun onlyPhoneActingToolsAreOffered() {
        val phone = listOf(tool("web_search", "web"), tool("read_file", "files"), tool("set_timer", "apps"),
            tool("device_info", "device"), tool("current_time", "device"), tool("remember", "memory"), tool("notify", "reminders"))
        val platform = listOf(tool("media_control", PlatformTools.GROUP), tool("set_timer", PlatformTools.GROUP))
        val names = PhoneBridge.bridgedTools(phone, platform).map { it.name }
        assertEquals(listOf("set_timer", "device_info", "media_control"), names)   // set_timer once
    }

    @Test fun helloCarriesEachToolsSchemaAndFlag() {
        val hello = PhoneBridge.hello("Xiaomi Redmi", listOf(tool("set_do_not_disturb", PlatformTools.GROUP, destructive = true)))
        assertEquals("phone_hello", hello.s("type"))
        assertEquals("Xiaomi Redmi", hello.s("label"))
        val t = (hello["tools"] as JsonArray)[0] as JsonObject
        assertEquals("set_do_not_disturb", t.s("name"))
        assertTrue(t.b("destructive"))
        assertEquals("object", (t["parameters"] as JsonObject).s("type"))
    }

    @Test fun aCallRunsTheToolAndAnswersWithItsId() = runBlocking {
        val tools = listOf(tool("set_timer", "apps") { a -> "Timer for ${a.s("seconds")} s" })
        val res = PhoneBridge.runCall(tools, jsonOf("type" to "phone_tool_call", "id" to "pc7", "name" to "set_timer",
            "args" to jsonOf("seconds" to 60)))
        assertEquals("phone_tool_result", res.s("type"))
        assertEquals("pc7", res.s("id"))
        assertTrue(res.b("ok"))
        assertEquals("Timer for 60 s", res.s("result"))
    }

    @Test fun toolErrorsAndUnknownToolsComeBackAsRefusals() = runBlocking {
        val tools = listOf(tool("set_do_not_disturb", PlatformTools.GROUP) { throw ToolError("Allow Do Not Disturb access first.") })
        val err = PhoneBridge.runCall(tools, jsonOf("id" to "pc1", "name" to "set_do_not_disturb"))
        assertFalse(err.b("ok")); assertEquals("Allow Do Not Disturb access first.", err.s("error"))
        val unknown = PhoneBridge.runCall(tools, jsonOf("id" to "pc2", "name" to "read_file"))
        assertFalse(unknown.b("ok")); assertTrue(unknown.s("error").contains("doesn't offer"))
        val crash = PhoneBridge.runCall(listOf(tool("x_tool", "apps") { error("boom") }), jsonOf("id" to "pc3", "name" to "x_tool"))
        assertFalse(crash.b("ok")); assertTrue(crash.s("error").contains("boom"))
    }

    @Test fun volumePercentMapsIntoTheStreamRange() {
        assertEquals(0, PlatformTools.volumeIndex(0, 15))
        assertEquals(15, PlatformTools.volumeIndex(100, 15))
        assertEquals(8, PlatformTools.volumeIndex(50, 15))
        assertEquals(1, PlatformTools.volumeIndex(0, 7, min = 1))      // alarm can't go below its minimum
        assertEquals(15, PlatformTools.volumeIndex(250, 15))
    }

    @Test fun photoSearchSelection() {
        assertEquals(null to null, PlatformTools.photoSelection(null, null, "", ""))
        val (sel, args) = PlatformTools.photoSelection(1000L, 2000L, "Screenshot", "WhatsApp")
        val w = "COALESCE(datetaken, date_added * 1000)"   // photos copied in without a taken date still count
        assertEquals("$w >= 1000 AND $w < 2000 AND _display_name LIKE ? AND bucket_display_name LIKE ?", sel)
        assertEquals(listOf("%Screenshot%", "%WhatsApp%"), args!!.toList())
        val zone = ZoneId.of("Asia/Kolkata")
        assertEquals(java.time.LocalDate.of(2026, 12, 1).atStartOfDay(zone).toInstant().toEpochMilli(), PlatformTools.dayStart("2026-12-01", zone))
        assertNull(PlatformTools.dayStart("", zone))
        assertTrue(runCatching { PlatformTools.dayStart("last tuesday", zone) }.exceptionOrNull() is ToolError)
    }

    @Test fun openAppFindsWhatTheUserMeant() {
        val apps = listOf("YouTube" to "com.google.android.youtube", "YouTube Music" to "com.google.android.apps.youtube.music",
            "Swiggy" to "in.swiggy.android", "Settings" to "com.android.settings")
        assertEquals("com.google.android.youtube", PlatformTools.bestAppMatch("youtube", apps)?.second)
        assertEquals("com.google.android.apps.youtube.music", PlatformTools.bestAppMatch("YouTube Music", apps)?.second)
        assertEquals("in.swiggy.android", PlatformTools.bestAppMatch("swig", apps)?.second)
        assertEquals("com.google.android.apps.youtube.music", PlatformTools.bestAppMatch("music", apps)?.second)
        assertNull(PlatformTools.bestAppMatch("Zomato", apps))
        assertNull(PlatformTools.bestAppMatch("  ", apps))
    }

    @Test fun screenTimeSummary() {
        val text = PlatformTools.formatUsage(listOf("YouTube" to 95 * 60_000L, "Chrome" to 20 * 60_000L, "YouTube" to 5 * 60_000L), 5, 1)
        assertEquals("Screen time today: 2 h 0 min.\nYouTube: 1 h 40 min\nChrome: 20 min", text)
        assertTrue(PlatformTools.formatUsage(emptyList(), 5, 3).contains("last 3 days"))
        assertEquals("1.5 GB", PlatformTools.humanBytes(3L * (1L shl 29)))
    }
}
