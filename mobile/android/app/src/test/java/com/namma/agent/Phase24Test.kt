package com.namma.agent

import android.media.AudioDeviceInfo
import androidx.test.core.app.ApplicationProvider
import com.namma.agent.data.PhoneBridge
import com.namma.agent.data.b
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.s
import com.namma.agent.device.DeviceStatus
import com.namma.agent.device.Situation
import kotlinx.serialization.json.JsonNull
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.time.ZoneId
import java.time.ZonedDateTime

/** Phase 24 (Lab) on the phone: the situation summary (24.3) and the mesh status (24.2). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class Phase24Test {
    private val zone = ZoneId.of("Asia/Kolkata")
    private val nine = ZonedDateTime.of(2026, 12, 16, 9, 0, 0, 0, zone).toInstant().toEpochMilli()

    @Test fun theSummaryIsOneShortLineAndSaysNothingWhenNothingIsGoingOn() {
        assertEquals("", Situation.summary(Situation.Facts(), nine, zone))
        val driving = Situation.Facts(driving = true, place = "out", nextMeetingAt = nine + 60 * 60_000L, audio = "car")
        assertEquals("Driving · meeting at 10:00", Situation.summary(driving, nine, zone))
        val meeting = Situation.Facts(inMeeting = true, meetingUntil = nine + 30 * 60_000L, focus = true, place = "work", audio = "earbuds")
        assertEquals("At work · in a meeting until 09:30 · Do Not Disturb on · earbuds in", Situation.summary(meeting, nine, zone))
        // A meeting more than 2 hours away isn't worth a mention.
        assertEquals("At home", Situation.summary(Situation.Facts(place = "home", nextMeetingAt = nine + 3 * 3600_000L), nine, zone))
        assertEquals("Walking · out", Situation.summary(Situation.Facts(activity = "walking", place = "out"), nine, zone))
    }

    @Test fun drivingComesFromCarModeACarOnBluetoothOrAVehicleWithoutEarbuds() {
        assertTrue(Situation.driving(carMode = true, audio = null, activity = null))
        assertTrue(Situation.driving(false, "car", null))
        assertTrue(Situation.driving(false, null, "in a vehicle"))
        assertFalse("a passenger with earbuds on a bus isn't driving", Situation.driving(false, "earbuds", "in a vehicle"))
        assertFalse(Situation.driving(false, null, "walking"))
    }

    @Test fun bluetoothAudioIsACarOrEarbudsByItsName() {
        assertEquals("car", Situation.audioKind(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, "Hyundai Creta"))
        assertEquals("car", Situation.audioKind(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, "My Car"))
        assertEquals("earbuds", Situation.audioKind(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, "boAt Airdopes 141"))
        assertEquals("earbuds", Situation.audioKind(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, "Scarlett headphones"))  // "car" inside a word
        assertEquals("earbuds", Situation.audioKind(AudioDeviceInfo.TYPE_BLE_HEADSET, "Galaxy Buds"))
        assertNull(Situation.audioKind(AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, "Speaker"))
    }

    @Test fun placesMatchOnlyTheSavedHomeAndWork() {
        val places = mapOf("home" to (14.4426 to 79.9865), "work" to (14.4500 to 79.9900))
        assertEquals("home", Situation.placeFor(14.4430, 79.9866, places))       // ~45 m away
        assertEquals("out", Situation.placeFor(14.5, 80.1, places))
        assertEquals("unknown", Situation.placeFor(null, null, places))
        assertEquals("out", Situation.placeFor(14.4426, 79.9865, emptyMap()))
        val d = Situation.distanceM(14.4426, 79.9865, 14.4430, 79.9866)
        assertTrue(d in 30.0..60.0)
    }

    @Test fun theTimelineKeeps48HoursAndRecordsOnlyChanges() {
        val day = 24 * 3600_000L
        val rows = listOf(nine - 3 * day to "old", nine - day to "kept", nine to "now")
        assertEquals(listOf("kept", "now"), Situation.prune(rows, nine).map { it.second })
        assertTrue(Situation.shouldRecord(null, "a", nine))
        assertFalse(Situation.shouldRecord(nine to "a", "a", nine + 60_000L))
        assertTrue(Situation.shouldRecord(nine to "a", "b", nine + 60_000L))
        assertTrue(Situation.shouldRecord(nine to "a", "a", nine + 16 * 60_000L))
    }

    @Test fun onlyYesNoFactsLeaveThePhone() {
        val f = Situation.facts(Situation.Facts(inMeeting = true, driving = true, place = "home", activity = "walking",
            notifications15m = 9, meetingUntil = nine))
        assertEquals(setOf("in_meeting", "focus", "driving", "place", "using_phone"), f.keys)
        assertTrue(f.b("driving")); assertEquals("home", f.s("place"))
    }

    @Test fun theSituationIsOffByDefaultAndTurningItOffDeletesTheTimeline() {
        val ctx = ApplicationProvider.getApplicationContext<android.app.Application>()
        assertFalse(Situation.enabled(ctx))
        assertNull(Situation.current(ctx))
        Situation.setEnabled(ctx, true)
        assertTrue(Situation.enabled(ctx))
        Situation.setEnabled(ctx, false)
        assertFalse(Situation.enabled(ctx))
        assertTrue(Situation.timeline(ctx).isEmpty())
    }

    @Test fun theMeshStatusNamesTheNetworkAndCapabilities() {
        assertEquals("offline", DeviceStatus.network(wifi = true, cellular = false, ethernet = false, connected = false))
        assertEquals("wifi", DeviceStatus.network(true, true, false, true))
        assertEquals("cellular", DeviceStatus.network(false, true, false, true))
        assertEquals(listOf("sms", "camera", "call"), DeviceStatus.capabilities(sms = true, biometric = false, camera = true, location = false, call = true))
        val ctx = ApplicationProvider.getApplicationContext<android.app.Application>()
        val st = DeviceStatus.build(ctx)
        assertEquals("", st.s("situation"))                     // situation off: no line
        assertTrue(st["situation_facts"] is JsonNull)
        assertTrue("upi_apps" in st && "caps" in st)
    }

    @Test fun helloCarriesTheStatus() {
        val h = PhoneBridge.hello("Redmi", emptyList(), status = jsonOf("battery" to 50))
        assertEquals(50, h.o("status").s("battery").toInt())
        assertTrue(PhoneBridge.hello("Redmi", emptyList())["status"] is JsonNull)
    }

    // 24.4: the phone's live view of the agent's browser.
    @Test fun liveViewStateAndInputs() {
        val L = com.namma.agent.ui.screens.LiveView
        var st = com.namma.agent.ui.screens.LiveView.State()
        st = L.reduce(st, jsonOf("type" to "browser_handoff", "reason" to "Sign in"))
        assertEquals("Sign in", st.request)
        st = L.reduce(st, jsonOf("type" to "browser_control", "control" to "user", "request" to jsonOf("reason" to "Sign in")))
        assertEquals("user", st.control); assertEquals("Sign in", st.request)
        st = L.reduce(st, jsonOf("type" to "browser_control", "control" to "agent", "request" to JsonNull))
        assertEquals("agent", st.control); assertEquals("", st.request)
        assertEquals("The agent's browser isn't open yet.", L.reduce(com.namma.agent.ui.screens.LiveView.State(), jsonOf("type" to "browser_state", "running" to false)).note)
        assertEquals(st, L.reduce(st, jsonOf("type" to "other")))
        val tap = L.tap(50f, 300f, 200, 200)
        assertEquals("browser_input", tap.s("type"))
        assertEquals("click", tap.o("event").s("kind"))
        assertEquals("0.25", tap.o("event").s("x")); assertEquals("1.0", tap.o("event").s("y"))
        assertEquals(500, L.text("x".repeat(900)).o("event").s("text").length)
        assertTrue(L.watch(true).b("on")); assertFalse(L.takeover(false).b("on"))
    }

    // 24.1: the shadow display's commands and parsing (shapes from the owner's HyperOS phone).
    @Test fun shadowDisplayCommands() {
        val C = com.namma.agent.hands.ShadowCommands
        assertTrue(C.settingFree("null")); assertTrue(C.settingFree("")); assertTrue(C.settingFree(C.SPEC))
        assertFalse(C.settingFree("1920x1080/320"))
        assertEquals(null, C.handsBlocked(null))
        assertTrue(C.handsBlocked(4)!!.contains("shadow_act"))
        val seven = com.namma.agent.hands.ScreenItem(id = 12, role = "button", text = "7", desc = "", viewId = "",
            left = 40, top = 600, right = 140, bottom = 700, clickable = true, editable = false, scrollable = false,
            checked = null, password = false, focused = false)
        assertEquals("90,650", C.tapPoint("[12]", listOf(seven)))
        assertEquals("90,650", C.tapPoint("7", listOf(seven)))
        assertEquals("10,20", C.tapPoint("10, 20", listOf(seven)))
        assertNull(C.tapPoint("9", listOf(seven)))
        val display = """    mDisplayId=0
    mBaseDisplayInfo=DisplayInfo{"Overlay #1", displayId 2, displayGroupId 0, FLAG_PRESENTATION, FLAG_TRUSTED, real 720 x 1280}"""
        assertEquals(2, C.displayId(display)); assertNull(C.displayId("    mDisplayId=0"))
        val sf = "Display 4630946370515662722 (HWC display 0): port=130 pnpId=QCM displayName=\"\"\n" +
            "Display 11529215047351448598 (Virtual display): displayName=\"Overlay #1\""
        assertEquals("11529215047351448598", C.layerId(sf))
        assertEquals(listOf("screencap", "-d", "11529215047351448598", "-p"), C.screencap("11529215047351448598").getOrThrow())
        assertTrue(C.screencap("1; rm -rf /").isFailure)
        val acts = """Display #2 (activities from top to bottom):
  * Task{b68799f #838 type=standard A=10271:com.miui.calculator U=0 visible=true}
    * Hist  #0: ActivityRecord{233038528 u0 com.miui.calculator/.cal.CalculatorActivity t838}
Display #0 (activities from top to bottom):
  * Task{a1 #12 type=home A=10100:com.miui.home}
    * Hist  #0: ActivityRecord{1 u0 com.android.chrome/.Main t12}"""
        assertTrue(C.landed(acts, 2, "com.miui.calculator")); assertFalse(C.landed(acts, 2, "com.android.chrome"))
        assertFalse(C.landed(acts, 3, "com.miui.calculator"))
        assertEquals(listOf(838), C.tasks(acts, 2))
        assertEquals(listOf("am", "stack", "remove", "838"), C.closeTask(838))
        assertEquals(listOf("am", "start", "--display", "2", "-n", "com.miui.calculator/.cal.CalculatorActivity"),
            C.launch(2, "com.miui.calculator/.cal.CalculatorActivity").getOrThrow())
        assertTrue(C.launch(2, "x; reboot").isFailure); assertTrue(C.launch(0, "a.b/.C").isFailure)
        assertEquals(listOf("input", "-d", "2", "tap", "90", "1000"), C.input(2, "tap", "90,1000").getOrThrow())
        assertEquals(listOf("input", "-d", "2", "keyevent", "4"), C.input(2, "key", "back").getOrThrow())
        assertTrue(C.input(2, "wifi", "off").isFailure); assertTrue(C.input(2, "tap", "1").isFailure)
        assertTrue(C.input(0, "tap", "1,1").isFailure)
    }
}
