package com.namma.agent

import com.namma.agent.voice.EMB_DIM
import com.namma.agent.voice.EMB_WINDOW
import com.namma.agent.voice.MEL_WINDOW
import com.namma.agent.voice.PhoneNow
import com.namma.agent.voice.RAW_KEEP
import com.namma.agent.voice.WAKE_CHUNK
import com.namma.agent.voice.WakeDetector
import com.namma.agent.voice.WakeFeatures
import com.namma.agent.voice.WakeHead
import com.namma.agent.voice.WakeOptions
import com.namma.agent.voice.cleanSsid
import com.namma.agent.voice.pickWakeModel
import com.namma.agent.voice.wakePauseReason
import com.namma.agent.voice.wakePhrase
import com.namma.agent.voice.wakeModelPhrase
import com.namma.agent.voice.wakeSlug
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.float
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** Phase 22.2: the phone's wake word against the Python implementation's numbers. */
class WakeWordTest {

    private fun tinyHead(): WakeHead {
        // W1: 1536x2 with three non-zero weights; the same head gave the expected scores in Python.
        val rows = (0 until EMB_WINDOW * EMB_DIM).joinToString(",") { r ->
            when (r) { 0 -> "[0.5,0]"; 1 -> "[0,-0.25]"; 1535 -> "[0.1,0]"; else -> "[0,0]" }
        }
        val json = """{"phrase":"Hey Test","threshold":0.6,"meta":{"false_accepts_per_10h":0.4},
            "layers":[{"W":[$rows],"b":[0.1,0.2]},{"W":[[1.5],[-2.0]],"b":[-0.3]}]}"""
        return WakeHead.parse(json)
    }

    private fun window(a: Float, b: Float, c: Float) = FloatArray(EMB_WINDOW * EMB_DIM).also { it[0] = a; it[1] = b; it[1535] = c }

    @Test fun phraseFollowsTheAssistantName() {
        assertEquals("Hey Namma Agent", wakePhrase("Namma Agent"))
        assertEquals("Hey jarvis", wakePhrase("  jarvis!! "))
        assertEquals("hey_namma_agent", wakeSlug(wakePhrase("Namma Agent")))
    }

    @Test fun aNameWithNoModelFallsBackToTheOnlyShippedOne() {
        val one = mapOf("hey_namma_agent" to "Hey Namma Agent")
        assertEquals("hey_namma_agent" to "Hey Namma Agent", pickWakeModel("Namma Agent", one))
        // a phone with no server link calls the assistant "Assistant": still listen, for the shipped phrase
        assertEquals("hey_namma_agent" to "Hey Namma Agent", pickWakeModel("Assistant", one))
        val two = one + ("hey_jarvis" to "Hey Jarvis")
        assertEquals("hey_jarvis" to "Hey jarvis", pickWakeModel("jarvis", two))
        assertNull(pickWakeModel("Assistant", two))
        assertNull(pickWakeModel("Assistant", emptyMap()))
    }

    @Test fun modelPhraseIsReadFromTheFileStart() {
        assertEquals("Hey Namma Agent", wakeModelPhrase("{\"phrase\":\"Hey Namma Agent\",\"threshold\":0.998,\"inp"))
        assertNull(wakeModelPhrase("{\"threshold\":0.5"))
        val shipped = File("src/main/assets/wakeword/hey_namma_agent.json")
        if (shipped.exists()) assertEquals("hey_namma_agent", wakeSlug(wakeModelPhrase(shipped.readText().take(400))!!))
    }

    @Test fun headScoresMatchPython() {
        val h = tinyHead()
        assertEquals(0.6f, h.threshold, 0f)
        assertEquals(0.4, h.falseAcceptsPer10h!!, 1e-9)
        assertEquals(0.7407748699188232, h.score(window(1f, 2f, 3f)).toDouble(), 1e-5)
        assertEquals(0.3893607556819916, h.score(window(-4f, 0.5f, 10f)).toDouble(), 1e-5)
        assertEquals(0.36586442589759827, h.score(window(0f, 0f, 0f)).toDouble(), 1e-5)
    }

    @Test fun shippedModelMatchesPythonOnRealFeatures() {
        val asset = File("src/main/assets/wakeword/hey_namma_agent.json")
        val golden = File("src/test/resources/wake_golden.json")
        if (!asset.isFile || !golden.isFile) return
        val head = WakeHead.parse(asset.readText())
        val g = Json.parseToJsonElement(golden.readText()).jsonObject
        assertEquals(head.phrase, g["phrase"]!!.jsonPrimitive.content)
        val windows = g["windows"]!!.jsonArray
        val scores = g["scores"]!!.jsonArray
        assertTrue(windows.size >= 3)
        windows.forEachIndexed { i, w ->
            val x = w.jsonArray.map { it.jsonPrimitive.float }.toFloatArray()
            assertEquals(scores[i].jsonPrimitive.float, head.score(x), 2e-4f)
        }
        assertTrue("the shipped model meets the false-accept target", (head.falseAcceptsPer10h ?: 99.0) < 1.0)
    }

    /** Features that record what the detector gives them and return a level the test controls. */
    private class FakeFeatures : WakeFeatures {
        var lastRaw = FloatArray(0)
        var level = 0f
        override fun melspec(raw: FloatArray): Array<FloatArray> {
            lastRaw = raw.copyOf()
            return Array(8) { FloatArray(32) { level } }
        }
        override fun embed(mel: Array<FloatArray>): FloatArray {
            assertEquals(MEL_WINDOW, mel.size)
            return FloatArray(EMB_DIM) { mel.last()[0] }
        }
    }

    /** A head that fires when the embeddings are positive. */
    private fun levelHead(): WakeHead {
        val rows = (0 until EMB_WINDOW * EMB_DIM).joinToString(",") { r -> if (r == EMB_WINDOW * EMB_DIM - 1) "[10]" else "[0]" }
        return WakeHead.parse("""{"phrase":"Hey Test","threshold":0.9,"layers":[{"W":[$rows],"b":[-5]}]}""")
    }

    @Test fun detectorWarmsUpKeepsContextAndRestsAfterAHit() {
        val f = FakeFeatures()
        val d = WakeDetector(levelHead(), f, refractorySeconds = 2.0)
        val chunk = ShortArray(WAKE_CHUNK) { (it % 7).toShort() }
        f.level = 5f
        val hits = (1..20).map { d.feed(chunk) }
        assertEquals(RAW_KEEP, f.lastRaw.size)
        assertEquals((WAKE_CHUNK - 1) % 7f, f.lastRaw.last(), 0f)
        assertFalse("no score before 16 embeddings", hits.take(15).any { it })
        assertTrue(hits[15])
        assertFalse("then it rests for 2 s (25 chunks)", hits.drop(16).any { it })
        val later = (1..26).map { d.feed(chunk) }
        assertTrue(later.last() || later.any { it })
    }

    @Test fun detectorTakesOddSizedReads() {
        val f = FakeFeatures()
        val d = WakeDetector(levelHead(), f)
        f.level = 5f
        val odd = ShortArray(1000)
        var hits = 0
        repeat(25) { if (d.feed(odd)) hits++ }           // 25 000 samples = 19 chunks
        assertEquals(1, hits)
        d.reset()
        f.level = -5f
        repeat(40) { assertFalse(d.feed(ShortArray(WAKE_CHUNK))) }
    }

    @Test fun pausesForChargingWifiAndBattery() {
        val now = PhoneNow(charging = false, batteryPercent = 50, wifiSsid = "Home")
        assertNull(wakePauseReason(WakeOptions(pauseLowBattery = false), now))
        assertEquals("Paused: not charging", wakePauseReason(WakeOptions(onlyCharging = true), now))
        assertNull(wakePauseReason(WakeOptions(onlyCharging = true), now.copy(charging = true)))
        assertNull(wakePauseReason(WakeOptions(onlyHomeWifi = true, homeSsid = "\"Home\""), now))
        assertEquals("Paused: not on home Wi-Fi", wakePauseReason(WakeOptions(onlyHomeWifi = true, homeSsid = "Home"), now.copy(wifiSsid = "Cafe")))
        assertEquals("Paused: not on home Wi-Fi", wakePauseReason(WakeOptions(onlyHomeWifi = true, homeSsid = "Home"), now.copy(wifiSsid = null)))
        assertEquals("Paused: no home Wi-Fi set", wakePauseReason(WakeOptions(onlyHomeWifi = true), now))
        assertEquals("Paused: battery at 15%", wakePauseReason(WakeOptions(), now.copy(batteryPercent = 15)))
        assertNull(wakePauseReason(WakeOptions(), now.copy(batteryPercent = 15, charging = true)))
        assertNull(wakePauseReason(WakeOptions(), now.copy(batteryPercent = -1)))
        assertEquals("Home", cleanSsid("\"Home\""))
        assertNull(cleanSsid("<unknown ssid>"))
    }
}
