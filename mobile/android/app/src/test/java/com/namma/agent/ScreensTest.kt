package com.namma.agent

import android.graphics.Bitmap
import androidx.activity.ComponentActivity
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.hasScrollToNodeAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.semantics.SemanticsActions
import androidx.test.core.app.ApplicationProvider
import com.namma.agent.data.AppState
import com.namma.agent.data.ServerProfile
import com.namma.agent.ui.NammaRoot
import com.namma.agent.ui.screens.ConnectScreen
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/**
 * Renders the real screens against a fake agent and saves screenshots to
 * app/build/screenshots — a visual check without a device or emulator.
 * Navigation uses the accessibility labels, so it also proves TalkBack can
 * reach every tab.
 */
@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], qualifiers = "w411dp-h891dp-xxhdpi", application = android.app.Application::class)
class ScreensTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()
    private val agent = FakeAgent()
    private val outDir = File("build/screenshots").apply { mkdirs() }

    @After fun tearDown() { agent.stop() }

    private fun shot(name: String) {
        rule.waitForIdle()
        var bmp: Bitmap? = null
        rule.runOnUiThread {
            val view = rule.activity.window.decorView
            bmp = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888).also { view.draw(android.graphics.Canvas(it)) }
        }
        File(outDir, "$name.png").outputStream().use { bmp!!.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private fun waitText(text: String, timeout: Long = 10_000) {
        try {
            rule.waitUntilAtLeastOneExists(hasText(text, substring = true), timeout)
        } catch (e: Throwable) {
            shot("FAILED_waiting_for_" + text.take(24).replace(Regex("[^A-Za-z0-9]"), "_"))
            throw e
        }
    }

    private fun tab(label: String) {
        rule.onNodeWithContentDescription(label, useUnmergedTree = false).performClick()
        rule.waitForIdle()
    }

    private fun back() {
        rule.runOnUiThread { rule.activity.onBackPressedDispatcher.onBackPressed() }
        rule.waitForIdle()
    }

    /** No computer or server: the agent runs on the phone; first run asks for a model, then the phone's own tabs. */
    /** Leave a chat mid-turn and come back: the thinking, running step, approval and plan are there (owner report). */
    @Test fun reopenedChatShowsTheRunningTurn() {
        val url = agent.start()
        val app = AppState(ApplicationProvider.getApplicationContext())
        runBlocking {
            app.store.snapshot().first.forEach { app.store.remove(it.id) }
            app.store.upsert(ServerProfile(id = "s1", url = url, assistantName = "Jarvis"))
        }
        rule.setContent {
            CompositionLocalProvider(LocalApp provides app) {
                NammaTheme("default", "light") { NammaRoot(pairRequest = null, onPairConsumed = {}, openSession = "s9") }
            }
        }
        waitText("Checking the latest events")
        waitText("Using Web search")                 // the running tool step, restored
        waitText("Allow Run shell?")                 // the pending approval, restored
        waitText("Plan · 1/2 done")                  // the plan docks for the running prompt
        shot("30_reopened_running_turn")
        rule.onNodeWithContentDescription("Workspace", substring = true).performClick()
        waitText("Workspace"); waitText("Attention papers")
        shot("31_workspace_runs")
        rule.onNodeWithText("Plan 1").performClick()
        waitText("Summarise results"); shot("32_workspace_plan")
    }

    /** Phase 16.8: routine and watcher rows show how they're doing; History and a run's detail. */
    @Test fun automationRunHistory() {
        val url = agent.start()
        val app = AppState(ApplicationProvider.getApplicationContext())
        runBlocking {
            app.store.snapshot().first.forEach { app.store.remove(it.id) }
            app.store.upsert(ServerProfile(id = "s1", url = url, assistantName = "Jarvis"))
        }
        rule.setContent {
            CompositionLocalProvider(LocalApp provides app) {
                NammaTheme("default", "light") { NammaRoot(pairRequest = null, onPairConsumed = {}, openSession = null) }
            }
        }
        waitText("How transformers pay attention")
        tab("Settings"); waitText("Behavior")
        rule.onNode(hasScrollToNodeAction()).performScrollToNode(hasText("Routines & watchers"))
        // The row can end up under the floating tab bar after the scroll: click it by its action.
        rule.onNodeWithText("Routines & watchers").performSemanticsAction(SemanticsActions.OnClick)
        waitText("Morning brief")
        waitText("64% ok")                                   // the run line
        rule.onNodeWithContentDescription("Status: Paused").assertExists()   // Weekly review
        rule.onNodeWithContentDescription("Status: Failed").assertExists()   // Morning brief
        shot("40_automations_status")

        rule.onNodeWithText("Morning brief").performClick()
        waitText("401 invalid api key"); waitText("Two meetings, one moved")
        shot("41_automation_history")
        rule.onNodeWithText("Two meetings, one moved", substring = true).performClick()
        waitText("Delivery"); waitText("whatsapp — not ready")
        waitText("calendar_list"); waitText("9,340 tokens")
        rule.onNodeWithText("Open transcript").assertExists()
        rule.onNodeWithText("Retry").assertExists()
        shot("42_automation_run")
        back(); back()

        rule.onNodeWithText("All activity").performClick()
        waitText("Invoice PDFs"); waitText("Gate: only a temporary download file")
        shot("43_activity")

        val seen = synchronized(agent.requests) { agent.requests.toList() }
        assertTrue(seen.toString(), seen.any { it.endsWith("/api/automations/runs") })
        assertTrue(seen.toString(), seen.any { it.endsWith("/api/automations/runs/a2") })
    }

    @Test fun onDeviceMode() {
        val app = AppState(ApplicationProvider.getApplicationContext())
        runBlocking { app.store.snapshot().first.forEach { app.store.remove(it.id) } }   // DataStore outlives a test
        rule.setContent {
            CompositionLocalProvider(LocalApp provides app) {
                NammaTheme("default", "light") { NammaRoot(pairRequest = null, onPairConsumed = {}, openSession = null) }
            }
        }
        waitText("Run the agent on this phone")
        rule.onNodeWithText("Run the agent on this phone").performClick()
        waitText("a brain")
        shot("20_device_model_setup")
        rule.onNodeWithText("Later").performClick()
        waitText("Chats")
        tab("Settings"); waitText("Phone tools"); shot("21_device_settings")
        rule.onNodeWithText("Phone tools").performClick()
        waitText("Device info"); shot("22_device_tools")
        back()
        // The phone's list grew (This phone, Connectors, Rules): bring Voice out from under the nav bar.
        rule.onNode(hasScrollToNodeAction()).performScrollToNode(hasText("Versions"))
        rule.onNodeWithText("Voice").performClick()
        waitText("Read each language in its own voice"); shot("23_voice_settings")
        back()
        // Server-only places aren't offered on the phone.
        assertTrue(rule.onAllNodesWithContentDescription("Projects").fetchSemanticsNodes().isEmpty())
    }

    @Test fun allScreens() {
        val url = agent.start()
        val app = AppState(ApplicationProvider.getApplicationContext())
        var dark by mutableStateOf(false)
        var connect by mutableStateOf(true)
        rule.setContent {
            CompositionLocalProvider(LocalApp provides app) {
                NammaTheme("default", if (dark) "dark" else "light") {
                    if (connect) ConnectScreen(prefill = null, canCancel = false, onDone = {})
                    else NammaRoot(pairRequest = null, onPairConsumed = {}, openSession = null)
                }
            }
        }
        waitText("Connect to your agent")
        shot("01_connect")

        runBlocking { app.store.upsert(ServerProfile(id = "s1", url = url, assistantName = "Jarvis")) }
        connect = false
        waitText("How transformers pay attention")
        shot("02_chats")

        rule.onNodeWithText("How transformers pay attention").performClick()
        waitText("Attention in one picture")
        waitText("Which part of attention")
        // Sub-agents for this chat show above the composer (GET /api/runs).
        // The dock shows this prompt's work (the running sub-agent); every run is in the workspace sheet.
        waitText("Sub-agents · 1 working")
        shot("03_chat_lesson")
        rule.onNodeWithText("Sub-agents · 1 working").performClick()
        waitText("Attention papers")
        shot("03b_chat_subagents")
        back()

        tab("Projects"); waitText("Namma website"); shot("04_projects")
        rule.onNodeWithText("Namma website").performClick()
        waitText("Hero section copy"); shot("05_project_detail")
        back()

        tab("Learning"); waitText("Personal finance basics"); shot("06_learn")
        rule.onNodeWithText("How neural networks learn").performClick()
        waitText("Backpropagation"); shot("07_topic")
        back()

        tab("Memory"); waitText("Graph"); Thread.sleep(400); rule.waitForIdle(); shot("08_memory_graph")
        rule.onNodeWithText("Core memory").performClick()
        waitText("Prefers short answers"); shot("08b_memory_core")
        tab("Settings"); waitText("Behavior"); shot("09_settings")
        rule.onNodeWithText("Persona").performClick()
        waitText("Augustus"); shot("10_persona")
        back()
        rule.onNodeWithText("Model").performClick()
        waitText("Claude Opus 5.5"); shot("11_model")
        back()

        dark = true
        tab("Chats"); waitText("Trip plan"); shot("12_chats_dark")

        // The app talked to the agent through its real REST client + socket.
        val seen = synchronized(agent.requests) { agent.requests.toList() }
        assertTrue(seen.toString(), seen.any { it.endsWith("/api/sessions/s1") })
        assertTrue(seen.toString(), seen.any { it.endsWith("/ws") })
        assertTrue(seen.toString(), seen.any { it.endsWith("/api/runs") })
    }
}
