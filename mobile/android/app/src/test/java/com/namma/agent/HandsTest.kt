package com.namma.agent

import com.namma.agent.hands.Hands
import com.namma.agent.hands.KillSwitch
import com.namma.agent.hands.Replay
import com.namma.agent.hands.ScreenItem
import com.namma.agent.hands.ShizukuCommands
import com.namma.agent.hands.SkillRecorder
import com.namma.agent.hands.SkillStep
import com.namma.agent.hands.SkillStore
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** Phase 21.5, 21.6 and 21.8: hands mode's screen view, never-touch list, kill switch, recorded skills and Shizuku commands. */
class HandsTest {
    @get:Rule val tmp = TemporaryFolder()

    private fun item(id: Int, text: String = "", desc: String = "", viewId: String = "", role: String = "button",
                     clickable: Boolean = true, editable: Boolean = false, password: Boolean = false, scrollable: Boolean = false) =
        ScreenItem(id, role, text, desc, viewId, 0, id * 100, 500, id * 100 + 80, clickable, editable, scrollable, password = password)

    // ── 21.5 screen view ──────────────────────────────────────────────────

    @Test fun serializesTheScreenCompactlyWithIdsAndActions() {
        val out = Hands.serialize("Swiggy (in.swiggy.android)", listOf(
            item(1, "Search for restaurants", role = "field", editable = true, clickable = false),
            item(2, "Reorder", viewId = "reorder_btn"),
            item(3, text = "", desc = "", viewId = "", clickable = false),      // nothing to show: dropped
            item(4, "hunter2", role = "field", editable = true, password = true),
        ))
        assertTrue(out.startsWith("Screen: Swiggy"))
        assertTrue(out.contains("[1] field \"Search for restaurants\" (type)"))
        assertTrue(out.contains("[2] button \"Reorder\" (tap)"))
        assertFalse(out.contains("[3]"))
        assertTrue(out.contains("[4] field \"[password]\""))
        assertFalse(out.contains("hunter2"))
    }

    @Test fun emptyScreenSaysSo() {
        assertTrue(Hands.serialize("Game", emptyList()).contains("Nothing readable"))
    }

    @Test fun findsByIdThenExactTextThenContains() {
        val items = listOf(item(1, "Add to cart", clickable = false), item(2, "Add to cart"), item(3, "Add address"))
        assertEquals(3, Hands.find(items, "[3]")!!.id)
        assertEquals(2, Hands.find(items, "add to cart")!!.id)          // the tappable one of the two
        assertEquals(3, Hands.find(items, "address")!!.id)
        assertNull(Hands.find(items, "checkout"))
    }

    @Test fun shortTargetsMatchWordStartsOnly() {
        // On the owner's Redmi, "AC" tapped "factorial".
        val calc = listOf(item(1, "factorial"), item(2, "7"), item(3, "Battery saver"))
        assertNull(Hands.find(calc, "AC"))
        assertEquals(1, Hands.find(calc, "fact")!!.id)
        assertEquals(3, Hands.find(calc, "saver")!!.id)                // a later word still counts
        assertEquals(1, Hands.find(calc, "ctorial")!!.id)              // 4+ characters: a plain substring is fine
    }

    @Test fun rolesFromClassNames() {
        assertEquals("field", Hands.role("android.widget.EditText"))
        assertEquals("switch", Hands.role("androidx.appcompat.widget.SwitchCompat"))
        assertEquals("button", Hands.role("android.widget.ImageButton"))
        assertEquals("list", Hands.role("androidx.recyclerview.widget.RecyclerView"))
    }

    // ── 21.5 never touch ──────────────────────────────────────────────────

    @Test fun neverTouchesMoneyPasswordsProtectedScreensOrSecuritySettings() {
        assertNotNull(Hands.neverTouch("com.phonepe.app"))
        assertNotNull(Hands.neverTouch("com.google.android.apps.nbu.paisa.user"))        // Google Pay
        assertNotNull(Hands.neverTouch("com.example.mybank.app"))                        // "bank" in the name
        assertNotNull(Hands.neverTouch("com.x8bit.bitwarden"))
        assertNotNull(Hands.neverTouch("in.swiggy.android", secure = true))
        assertNotNull(Hands.neverTouch("com.android.settings", "Screen lock"))
        assertNotNull(Hands.neverTouch("com.android.settings", "Accessibility"))
        assertNotNull(Hands.neverTouch("com.namma.agent", ownPackages = setOf("com.namma.agent")))
        assertNotNull(Hands.neverTouch("com.ge.capital.konysbiapp"))                     // SBI Card
        assertNotNull(Hands.neverTouch("com.fampay.in"))
        assertNotNull(Hands.neverTouch("com.digilocker.android"))
        assertNull(Hands.neverTouch("com.android.settings", "Display"))
        assertNull(Hands.neverTouch("in.swiggy.android"))
    }

    @Test fun drivesOnlyAllowedApps() {
        val allow = setOf("in.swiggy.android")
        assertNull(Hands.mayDrive("in.swiggy.android", allow))
        assertTrue(Hands.mayDrive("com.whatsapp", allow)!!.contains("hasn't let"))
        assertTrue(Hands.mayDrive("com.phonepe.app", setOf("com.phonepe.app"))!!.contains("never driven"))   // allowlist can't override
        assertNull(Hands.mayDrive("com.miui.home", allow, launcher = setOf("com.miui.home")))
    }

    @Test fun goesBackToTheAppAfterAnApprovalBroughtNammaForward() {
        val own = setOf("com.namma.agent.debug"); val allow = setOf("com.miui.calculator", "com.phonepe.app")
        assertEquals("com.miui.calculator", Hands.returnTo("com.namma.agent.debug", "com.miui.calculator", own, allow))
        assertNull(Hands.returnTo("com.miui.calculator", "com.miui.calculator", own, allow))        // already there
        assertNull(Hands.returnTo("com.namma.agent.debug", null, own, allow))                       // nothing read yet
        assertNull(Hands.returnTo("com.namma.agent.debug", "com.whatsapp", own, allow))             // no longer allowed
        assertNull(Hands.returnTo("com.namma.agent.debug", "com.phonepe.app", own, allow))          // never-touch wins
    }

    // ── 21.5 kill switch ──────────────────────────────────────────────────

    @Test fun volumeDownTwiceQuicklyStops() {
        var now = 1_000L
        val k = KillSwitch(windowMs = 600, pauseMs = 60_000) { now }
        assertFalse(k.onVolumeDown())
        now += 300
        assertTrue(k.onVolumeDown())
        assertTrue(k.stopped)
        now += 61_000
        assertFalse(k.stopped)
    }

    @Test fun slowPressesAndGentleMovesDont() {
        var now = 1_000L
        val k = KillSwitch(windowMs = 600) { now }
        k.onVolumeDown(); now += 900
        assertFalse(k.onVolumeDown())
        assertFalse(k.onShake(12f))
        assertFalse(k.stopped)
        assertTrue(k.onShake(30f))
        assertTrue(k.stopped)
        k.reset()
        assertFalse(k.stopped)
    }

    // ── 21.8 recorded skills ──────────────────────────────────────────────

    @Test fun recordsSemanticStepsAndSkipsPasswordsAndBanks() {
        val r = SkillRecorder(setOf("com.namma.agent"))
        r.onEvent("window", "in.swiggy.android", null)
        r.onEvent("click", "in.swiggy.android", item(5, "Orders", viewId = "tab_orders"))
        r.onEvent("text", "in.swiggy.android", item(6, "", viewId = "search", role = "field", editable = true), typed = "bi")
        r.onEvent("text", "in.swiggy.android", item(6, "", viewId = "search", role = "field", editable = true), typed = "biryani")
        r.onEvent("text", "in.swiggy.android", item(7, "", viewId = "pin", role = "field", editable = true, password = true), typed = "1234")
        r.onEvent("click", "com.phonepe.app", item(8, "Pay"))
        r.onEvent("scroll", "in.swiggy.android", null, direction = "down", at = 5_000)
        val s = r.finish("Reorder usual", 1, 0)
        assertEquals(listOf("open", "tap", "type", "scroll"), s.steps.map { it.action })
        assertEquals("tab_orders", s.steps[1].viewId)
        assertEquals("biryani", s.steps[2].value)                          // only the final text of one field
        assertFalse(s.steps.any { it.value == "1234" || it.pkg == "com.phonepe.app" })
    }

    @Test fun aDisplayScrollingByItselfIsNotAStep() {
        val r = SkillRecorder(emptySet())
        r.onEvent("window", "com.miui.calculator", null)
        r.onEvent("click", "com.miui.calculator", item(1, "2"), at = 10_000)
        r.onEvent("scroll", "com.miui.calculator", item(9, "2", role = "field", editable = true, clickable = false), direction = "down", at = 12_000)
        r.onEvent("scroll", "com.miui.calculator", item(8, "", role = "list", clickable = false, scrollable = true), direction = "down", at = 10_200)  // right after the tap
        r.onEvent("scroll", "com.miui.calculator", item(8, "", role = "list", clickable = false, scrollable = true), direction = "down", at = 13_000)  // the owner
        assertEquals(listOf("open", "tap", "scroll"), r.finish("x", 1, 0).steps.map { it.action })
    }

    @Test fun replayFindsTheElementBySelectorsNotPosition() {
        val step = SkillStep("tap", "in.swiggy.android", text = "Reorder", viewId = "reorder_btn", role = "button")
        val moved = listOf(item(1, "Help"), item(9, "Reorder", viewId = "reorder_btn"))       // same button, new place
        assertEquals(9, Replay.locate(step, moved)!!.id)
        val renamedText = listOf(item(1, "Order again", viewId = "reorder_btn"))              // id still unique
        assertEquals(1, Replay.locate(step.copy(text = ""), renamedText)!!.id)
    }

    @Test fun driftIsDetectedAndRepairSavesANewVersion() {
        val store = SkillStore(tmp.newFolder("skills"))
        val step = SkillStep("tap", "in.swiggy.android", text = "Reorder", viewId = "reorder_btn", role = "button")
        val v1 = store.save(com.namma.agent.hands.RecordedSkill("Reorder usual", 0, listOf(SkillStep("open", "in.swiggy.android"), step), 1))
        assertEquals("reorder-usual", v1.name)
        assertEquals(1, v1.version)

        val drifted = listOf(item(1, "Help"), item(2, "Order again", viewId = "repeat_order"))
        assertNull(Replay.locate(step, drifted))                              // the app changed: replay stops here

        val fixed = Replay.repair(step, drifted[1], "in.swiggy.android")
        val v2 = store.repair("reorder-usual", 1, fixed, "step 2 repaired", 2)
        assertEquals(2, v2.version)
        assertEquals(listOf(1, 2), store.versions("reorder-usual"))
        assertEquals("repeat_order", store.latest("reorder-usual")!!.steps[1].viewId)
        assertEquals("reorder_btn", store.load("reorder-usual", 1)!!.steps[1].viewId)   // v1 kept
        assertEquals(2, Replay.locate(store.latest("reorder-usual")!!.steps[1], drifted)!!.id)
    }

    @Test fun placeholdersFillFromInputs() {
        assertEquals("2 x biryani", Replay.fill("{qty} x {dish}", mapOf("qty" to "2", "dish" to "biryani")))
        assertEquals("{missing}", Replay.fill("{missing}", emptyMap()))
    }

    // ── 21.6 Shizuku ──────────────────────────────────────────────────────

    @Test fun shizukuRunsOnlyFixedCommands() {
        assertEquals(listOf("svc", "wifi", "disable"), ShizukuCommands.build("wifi", "off").getOrThrow())
        assertEquals(listOf("cmd", "connectivity", "airplane-mode", "enable"), ShizukuCommands.build("airplane_mode", "on").getOrThrow())
        assertEquals(listOf("settings", "put", "system", "screen_brightness", "127"), ShizukuCommands.build("brightness", "50").getOrThrow())
        assertEquals(listOf("am", "set-standby-bucket", "com.example.game", "rare"),
            ShizukuCommands.build("app_standby", "rare", "com.example.game").getOrThrow())
        assertEquals(listOf("input", "tap", "100", "200"), ShizukuCommands.build("tap", "100,200").getOrThrow())
        assertEquals(listOf("input", "text", "hello%sworld"), ShizukuCommands.build("type_text", "hello world").getOrThrow())
    }

    @Test fun shizukuRefusesTheRest() {
        assertTrue(ShizukuCommands.build("shell", "rm -rf /").isFailure)
        assertTrue(ShizukuCommands.build("wifi", "maybe").isFailure)
        assertTrue(ShizukuCommands.build("force_stop", "", "com.namma.agent", own = setOf("com.namma.agent")).isFailure)
        assertTrue(ShizukuCommands.build("force_stop", "", "com.android.systemui").isFailure)
        assertTrue(ShizukuCommands.build("app_standby", "rare", "; reboot").isFailure)
        assertTrue(ShizukuCommands.build("tap", "1,2,3").isFailure)
        assertTrue(ShizukuCommands.build("type_text", "నమస్కారం").isFailure)
    }
}
