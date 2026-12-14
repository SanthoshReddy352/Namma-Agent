package com.namma.agent

import android.content.ComponentName
import android.content.Intent
import android.graphics.Bitmap
import android.os.Looper
import android.service.quicksettings.TileService
import android.service.voice.VoiceInteractionService
import android.speech.RecognitionService
import androidx.activity.ComponentActivity
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.hasSetTextAction
import androidx.test.core.app.ApplicationProvider
import com.namma.agent.assist.AskController
import com.namma.agent.assist.AskRoute
import com.namma.agent.assist.AskSheet
import com.namma.agent.assist.AskSheetModel
import com.namma.agent.assist.AskState
import com.namma.agent.assist.PassThroughRecognitionService
import com.namma.agent.assist.ScreenAccess
import com.namma.agent.assist.ScreenContext
import com.namma.agent.assist.ScreenNode
import com.namma.agent.assist.chooseRoute
import com.namma.agent.assist.listensOnOpen
import com.namma.agent.assist.isPan
import com.namma.agent.assist.composeAsk
import com.namma.agent.assist.reduceAsk
import com.namma.agent.assist.screenText
import com.namma.agent.assist.sharedTextPrompt
import com.namma.agent.assist.suggestions
import com.namma.agent.data.AppState
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.LinkState
import com.namma.agent.data.ServerProfile
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/** Phase 19.4/19.5: the assistant sheet, its turn logic, routing, and the manifest wiring. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], qualifiers = "w411dp-h891dp-xxhdpi", application = android.app.Application::class)
class AssistTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()
    private val agent = FakeAgent()
    @After fun tearDown() { agent.stop() }

    private fun j(s: String) = JsonCodec.parseToJsonElement(s) as JsonObject

    // ── the turn ────────────────────────────────────────────────────────────
    @Test fun followsOnlyItsOwnChat() {
        var s = AskState(status = AskState.Status.Thinking, ref = "r1")
        s = reduceAsk(s, j("""{"type":"token","client_ref":"other","text":"no"}"""))
        assertEquals("", s.text)
        s = reduceAsk(s, j("""{"type":"session_started","client_ref":"r1","session_id":"s9"}"""))
        assertEquals("s9", s.sessionId)
        s = reduceAsk(s, j("""{"type":"tool_started","session_id":"s9","name":"calendar_list"}"""))
        s = reduceAsk(s, j("""{"type":"token","session_id":"s9","text":"Two "}"""))
        s = reduceAsk(s, j("""{"type":"token","session_id":"s8","text":"XX"}"""))
        s = reduceAsk(s, j("""{"type":"token","session_id":"s9","text":"meetings"}"""))
        assertEquals(AskState.Status.Streaming, s.status)
        assertEquals("Two meetings", s.text)
        assertEquals("calendar_list", s.tool)
        s = reduceAsk(s, j("""{"type":"approval_request","session_id":"s9"}"""))
        assertTrue(s.approval)
        s = reduceAsk(s, j("""{"type":"turn_result","session_id":"s9","content":"Two meetings today."}"""))
        assertEquals(AskState.Status.Done, s.status); assertFalse(s.approval); assertFalse(s.busy)
        assertEquals("Two meetings today.", s.text)
        s = reduceAsk(s, j("""{"type":"error","session_id":"s9","message":"boom"}"""))
        assertEquals("boom", s.error)
    }

    @Test fun routesToThePhoneOnlyWhenThePairedAgentIsUnreachable() {
        assertEquals(AskRoute.Active, chooseRoute(false, LinkState.Online, true))
        assertEquals(AskRoute.DeviceFallback, chooseRoute(false, LinkState.Offline, true))
        assertEquals(AskRoute.DeviceFallback, chooseRoute(false, null, true))
        assertEquals(AskRoute.Active, chooseRoute(false, LinkState.Offline, false))
        assertEquals(AskRoute.Active, chooseRoute(true, LinkState.Online, false))
    }

    @Test fun screenTextIsVisibleTextDeduplicatedAndCapped() {
        val tree = listOf(ScreenNode(null, listOf(
            ScreenNode("Inbox"), ScreenNode("  Lunch   at 1? "), ScreenNode("Inbox"),
            ScreenNode(null, listOf(ScreenNode("Reply"))))))
        assertEquals("Inbox\nLunch at 1?\nReply", screenText(tree))
        val big = listOf(ScreenNode(null, (1..2000).map { ScreenNode("line $it of the page") }))
        assertTrue(screenText(big, max = 500).length <= 500)
    }

    @Test fun theScreenGoesWithTheQuestionOnlyWhenGiven() {
        assertEquals("what's this?", composeAsk(" what's this? ", null, null, null, false))
        val withScreen = composeAsk("summarise", "Gmail", "Meeting moved to 3", "C:/u/s.jpg", false)
        assertTrue(withScreen.startsWith("[Context from my phone's screen, shared for this question — Gmail]"))
        assertTrue(withScreen.contains("```\nMeeting moved to 3\n```"))
        assertTrue(withScreen.contains("A screenshot is saved at C:/u/s.jpg. Look at it."))
        assertTrue(withScreen.endsWith("\n\nsummarise"))
        assertTrue(composeAsk("q", null, "has ``` fence", null, true).contains("````\nhas ``` fence\n````"))
        assertTrue(composeAsk("q", null, null, "w/s.jpg", true).contains("saved in your workspace at w/s.jpg"))
    }

    @Test fun suggestionsOfferTheScreenOnlyWhenItIsThere() {
        assertTrue(suggestions(ScreenAccess.Available).any { it.second })
        assertTrue(suggestions(ScreenAccess.Protected).none { it.second })
        assertTrue(suggestions(ScreenAccess.None).none { it.second })
    }

    @Test fun aProtectedScreenIsNeverOffered() {
        assertEquals(ScreenAccess.Protected, ScreenContext("Bank", "", null, protected = true).access)
        assertEquals(ScreenAccess.None, ScreenContext(null, "", null, protected = false).access)
        assertEquals(ScreenAccess.Available, ScreenContext(null, "hello", null, protected = false).access)
    }

    @Test fun passThroughPrefersGoogleAndNeverItself() {
        assertEquals("com.google.android.googlequicksearchbox/x.Rec",
            PassThroughRecognitionService.pickRecognizer(listOf("com.other/a.B", "com.google.android.googlequicksearchbox/x.Rec")))
        assertEquals("com.other/a.B", PassThroughRecognitionService.pickRecognizer(listOf("com.other/a.B")))
        assertNull(PassThroughRecognitionService.pickRecognizer(emptyList()))
    }

    @Test fun sharedTextStartsTheQuestion() {
        assertEquals("https://x.y/z\n\n", sharedTextPrompt(" https://x.y/z "))
        assertEquals("\"some words\"\n\n", sharedTextPrompt("some words"))
    }

    // ── the manifest ────────────────────────────────────────────────────────
    @Test fun theSystemCanFindEverySurface() {
        val ctx = ApplicationProvider.getApplicationContext<android.content.Context>()
        val pm = ctx.packageManager
        val vis = pm.queryIntentServices(Intent(VoiceInteractionService.SERVICE_INTERFACE).setPackage(ctx.packageName), 0)
        assertEquals(1, vis.size)
        assertEquals("android.permission.BIND_VOICE_INTERACTION", vis[0].serviceInfo.permission)
        val parser = ctx.resources.getXml(R.xml.assist_service)
        var attrs = emptyMap<String, String>()
        while (parser.next() != org.xmlpull.v1.XmlPullParser.END_DOCUMENT) {
            if (parser.eventType == org.xmlpull.v1.XmlPullParser.START_TAG && parser.name == "voice-interaction-service") {
                attrs = (0 until parser.attributeCount).associate { parser.getAttributeName(it) to parser.getAttributeValue(it) }
            }
        }
        assertTrue(attrs["sessionService"]!!.endsWith("NammaAssistSessionService"))
        assertTrue(attrs["recognitionService"]!!.endsWith("PassThroughRecognitionService"))
        assertEquals("true", attrs["supportsAssist"])
        assertEquals(1, pm.queryIntentServices(Intent(RecognitionService.SERVICE_INTERFACE).setPackage(ctx.packageName), 0).size)
        val tile = pm.queryIntentServices(Intent(TileService.ACTION_QS_TILE).setPackage(ctx.packageName), 0)
        assertEquals("android.permission.BIND_QUICK_SETTINGS_TILE", tile.single().serviceInfo.permission)
        for (type in listOf("text/plain", "image/png", "application/pdf")) {
            val share = pm.queryIntentActivities(Intent(Intent.ACTION_SEND).setType(type).setPackage(ctx.packageName), 0)
            assertEquals(type, "com.namma.agent.assist.QuickAskActivity", share.single().activityInfo.name)
        }
        val widgets = pm.queryBroadcastReceivers(Intent("android.appwidget.action.APPWIDGET_UPDATE").setPackage(ctx.packageName), 0)
        assertTrue(widgets.any { it.activityInfo.name.endsWith("AskWidget") })
        assertNotNull(pm.getActivityInfo(ComponentName(ctx, com.namma.agent.assist.QuickAskActivity::class.java), 0))
    }

    // ── the sheet ───────────────────────────────────────────────────────────
    private fun shot(name: String) {
        rule.waitForIdle()
        var bmp: Bitmap? = null
        rule.runOnUiThread {
            val v = rule.activity.window.decorView
            bmp = Bitmap.createBitmap(v.width, v.height, Bitmap.Config.ARGB_8888).also { v.draw(android.graphics.Canvas(it)) }
        }
        File("build/screenshots").apply { mkdirs() }.resolve("$name.png").outputStream().use { bmp!!.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    @Test fun sheetOffersTheScreenAndHandsTheChatOver() {
        val asked = mutableListOf<Pair<String, Boolean>>()
        val opened = mutableListOf<String>()
        var model by androidx.compose.runtime.mutableStateOf(AskSheetModel("Jarvis", AskState(), true, false,
            ScreenAccess.Available, "Gmail", canOpenInApp = true))
        var closed = false
        rule.setContent {
            NammaTheme("default", "light") {
                AskSheet(model, null, onAsk = { q, s -> asked += q to s }, onOpenInApp = { opened += it },
                    onStop = {}, onNew = {}, onDismiss = { closed = true })
            }
        }
        rule.onNodeWithText("Explain what's on my screen").assertExists()
        rule.onNodeWithText("Use screen · Gmail").assertExists()
        shot("40_assistant_sheet")
        rule.onNodeWithContentDescription("Ask").assertIsNotEnabled()
        rule.onNode(hasSetTextAction()).performTextInput("what's urgent?")
        rule.onNodeWithText("Use screen · Gmail").performClick()
        rule.onNodeWithContentDescription("Ask").assertIsEnabled().performClick()
        assertEquals(listOf("what's urgent?" to true), asked)
        rule.onNodeWithText("Summarise this").performClick()
        assertEquals("Summarise this" to true, asked.last())

        model = AskSheetModel("Jarvis", AskState(AskState.Status.Done, sessionId = "s42", text = "Two things: **A** and B."),
            true, false, ScreenAccess.Available, "Gmail", canOpenInApp = true)
        rule.waitForIdle()
        rule.onNodeWithText("New question").assertExists()
        shot("41_assistant_answer")
        rule.onNodeWithText("Open in app").performClick()
        assertEquals(listOf("s42"), opened)
        rule.onNodeWithContentDescription("Close").performClick()
        assertTrue(closed)
    }

    @Test fun aProtectedScreenSaysSoAndOffersNoScreenChip() {
        rule.setContent {
            NammaTheme("default", "light") {
                AskSheet(AskSheetModel("Jarvis", AskState(), true, true, ScreenAccess.Protected, "Bank", false),
                    null, { _, _ -> }, {}, {}, {}, {})
            }
        }
        rule.onNodeWithText("This app protects its screen, so it can't be shared.").assertExists()
        rule.onNodeWithText("Use screen", substring = true).assertDoesNotExist()
        rule.onNodeWithText("Explain what's on my screen").assertDoesNotExist()
        rule.onNodeWithText("On this phone").assertExists()
    }

    // ── end to end against a stand-in agent ─────────────────────────────────
    @Test fun asksThePairedAgentAndFollowsUp() {
        val url = agent.start()
        agent.answerWith = "Two meetings today."
        val app = AppState(ApplicationProvider.getApplicationContext())
        runBlocking {
            app.store.snapshot().first.forEach { app.store.remove(it.id) }
            app.store.upsert(ServerProfile(id = "s1", url = url, assistantName = "Jarvis"))
        }
        fun until(what: String, ok: () -> Boolean) {
            val end = System.currentTimeMillis() + 10_000
            while (!ok()) {
                shadowOf(Looper.getMainLooper()).idle()
                if (System.currentTimeMillis() > end) throw AssertionError("timed out waiting for $what")
                Thread.sleep(25)
            }
        }
        until("the link") { app.link.value?.socket?.state?.value == LinkState.Online || app.link.value != null }
        app.link.value!!.socket.start()
        until("online") { app.link.value?.socket?.state?.value == LinkState.Online }
        val c = AskController(app)
        c.open()
        until("open") { c.online.value }   // online only once the agent is picked and connected
        val bmp = Bitmap.createBitmap(4, 4, Bitmap.Config.ARGB_8888)
        c.ask("what's this?", ScreenContext("Calendar", "Standup 10:00", bmp, protected = false))
        until("the answer") { c.state.value.status == AskState.Status.Done }
        assertEquals("Two meetings today.", c.state.value.text)
        assertEquals("qs1", c.state.value.sessionId)
        val first = synchronized(agent.sentTexts) { agent.sentTexts.first() }
        assertTrue(first.contains("Standup 10:00"))
        assertTrue(first.contains("C:/uploads/screen.jpg"))
        assertTrue(synchronized(agent.requests) { agent.requests.contains("POST /api/upload") })
        // A follow-up continues the same chat and carries no screen.
        c.ask("and tomorrow?", null)
        until("the follow-up") { synchronized(agent.sentTexts) { agent.sentTexts.size } == 2 && c.state.value.status == AskState.Status.Done }
        assertEquals("and tomorrow?", agent.sentTexts[1])
        assertTrue(c.openableInApp)
        c.close()
    }

    @Test fun quickAskListensOnOpenOnlyWhenItCan() {
        assertTrue(listensOnOpen(true, recogniser = true, micAllowed = true, sharedText = "", attachment = null))
        // Setting off, no recogniser, or the mic refused: the keyboard instead.
        assertFalse(listensOnOpen(false, true, true, "", null))
        assertFalse(listensOnOpen(true, false, true, "", null))
        assertFalse(listensOnOpen(true, true, false, "", null))
        // Something shared in opens to type about it.
        assertFalse(listensOnOpen(true, true, true, "Summarise: hello", null))
        assertFalse(listensOnOpen(true, true, true, "", "report.pdf"))
    }

    @Test fun panDetection() {
        val lp = android.view.WindowManager.LayoutParams::class.java
        assertTrue(isPan(android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_PAN or android.view.WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE))
        assertFalse(isPan(android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_NOTHING))
        assertFalse(isPan(android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE))
        assertNotNull(lp)
    }
}
