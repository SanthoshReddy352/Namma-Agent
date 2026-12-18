package com.namma.agent

import android.app.Notification
import android.graphics.Bitmap
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.test.core.app.ApplicationProvider
import com.namma.agent.data.BriefFormat
import com.namma.agent.device.ProactiveText
import com.namma.agent.ui.components.BriefBody
import com.namma.agent.ui.components.BriefTitle
import com.namma.agent.ui.theme.NammaTheme
import com.namma.agent.work.NudgeAlerts
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/**
 * Owner report 2026-12-17: the brief read as a wall of "- " lines on the phone, and
 * notifications didn't carry the app's logo. The brief is now laid out in sections
 * (BriefFormat + BriefBody), and every notification uses the traced logo.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], qualifiers = "w411dp-h891dp-xxhdpi", application = android.app.Application::class)
class BriefViewTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()

    private val body = listOf(
        "📅 Today", "- 10:00–10:30 Standup", "- 15:00–17:30 Movie (City Cinemas, MG Road)",
        "🚗 Leave by 14:20 for Movie (15:00, City Cinemas) — about 30 min by road.",
        "✅ Tasks", "- #1 ↩️ Follow up: info@shop.example: (no subject) · overdue", "- #2 Renew passport · due today",
        "💳 Bills due", "- Airtel: bill · ₹1,299 · due Thu 17 Dec",
        "🔔 Held for you (1)", "- No reply: (no subject): info@shop.example hasn't replied since Fri 11 Dec.",
        "🌦 Sunny, 31°",
    ).joinToString("\n")

    @Test fun parsesSectionsItemsAndNotes() {
        val s = BriefFormat.parse(body)
        assertEquals(listOf("Today", "Leave by 14:20 for Movie (15:00, City Cinemas) — about 30 min by road.", "Tasks",
            "Bills due", "Held for you (1)", "Sunny, 31°"), s.map { it.heading })
        assertEquals(listOf("📅", "🚗", "✅", "💳", "🔔", "🌦"), s.map { it.icon })
        assertEquals(2, s[0].items.size)
        assertTrue(s[1].isNote)
        assertTrue(BriefFormat.isTimed(s[0]))
        assertFalse(BriefFormat.isTimed(s[2]))
        // Markdown-style headings and bullets read the same.
        assertEquals(listOf(BriefFormat.Section("📬", "Mail", listOf("Ravi: Lunch?"))), BriefFormat.parse("### 📬 Mail\n* Ravi: Lunch?"))
        assertEquals("", BriefFormat.leadingIcon("Nothing needs you right now."))
        assertEquals("✍️", BriefFormat.leadingIcon("✍️ Draft"))
    }

    @Test fun splitsItemsAndCollapses() {
        assertEquals(BriefFormat.Item("", "1", "↩️ Follow up: x", listOf("overdue")), BriefFormat.item("#1 ↩️ Follow up: x · overdue"))
        assertEquals(BriefFormat.Item("10:00–10:30", "", "Standup", emptyList()), BriefFormat.item("10:00 - 10:30 Standup"))
        assertEquals("all day", BriefFormat.item("all day · Holiday").time)
        assertEquals("Holiday", BriefFormat.item("all day · Holiday").main)
        val all = BriefFormat.parse(body)
        val (shown, hidden) = BriefFormat.collapse(all)
        assertEquals(listOf("Today", "Leave by 14:20 for Movie (15:00, City Cinemas) — about 30 min by road.", "Tasks"),
            shown.map { it.heading })
        assertEquals(BriefFormat.rows(all) - BriefFormat.rows(shown), hidden)
        assertEquals(0, BriefFormat.collapse(BriefFormat.parse("🌦 Sunny")).second)
        assertEquals("Today 2 · Tasks 2 · Bills due 1 · Held for you 1", BriefFormat.summary(body))
    }

    @Test fun briefTextIsClippedAtWordsAndMailDatesAreShort() {
        assertEquals("one two…", ProactiveText.clip("one two three four", 10))
        assertEquals("short", ProactiveText.clip("  short ", 10))
        assertEquals("Fri 11 Dec", ProactiveText.mailDay("Fri, 11 Dec 2026 15:11:15 +0530"))
        assertEquals("Fri 11 Dec", ProactiveText.mailDay("Fri, 11 Dec 2026 15:11:15 +0530 (IST)"))
        assertEquals("Mon", ProactiveText.mailDay("Mon"))
    }

    @Test fun rendersTheBriefInSections() {
        rule.setContent {
            NammaTheme(darkMode = "light") {
                Surface(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(16.dp)) {
                        Surface(color = MaterialTheme.colorScheme.secondaryContainer, shape = MaterialTheme.shapes.large) {
                            Column(Modifier.padding(16.dp).fillMaxWidth()) {
                                BriefTitle("Morning brief — Thu 17 Dec")
                                Spacer(Modifier.size(12.dp))
                                BriefBody(body)
                            }
                        }
                    }
                }
            }
        }
        rule.waitForIdle()
        rule.onNodeWithText("Morning brief").assertExists()
        rule.onNodeWithText("  Thu 17 Dec").assertExists()
        rule.onNodeWithText("Today").assertExists()
        rule.onNodeWithText("10:00–10:30").assertExists()
        rule.onNodeWithText("Standup").assertExists()
        rule.onNodeWithText("overdue").assertExists()
        rule.onNodeWithText("₹1,299").assertExists()
        assertEquals(0, rule.onAllNodesWithText("- ", substring = true).fetchSemanticsNodes().size)   // no raw bullets
        // The time column lines up: both event titles start at the same x.
        val lefts = listOf("Standup", "Movie (City Cinemas, MG Road)").map {
            rule.onAllNodesWithText(it).fetchSemanticsNodes().first().boundsInRoot.left
        }
        assertEquals(1, lefts.distinct().size)
        var bmp: Bitmap? = null
        rule.runOnUiThread {
            val v = rule.activity.window.decorView
            bmp = Bitmap.createBitmap(v.width, v.height, Bitmap.Config.ARGB_8888).also { v.draw(android.graphics.Canvas(it)) }
        }
        File("build/screenshots").mkdirs()
        File("build/screenshots/30_brief.png").outputStream().use { bmp!!.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    @Test fun everyNotificationUsesTheLogoAndAccent() {
        val ctx = ApplicationProvider.getApplicationContext<android.content.Context>()
        val n: Notification = NudgeAlerts.builder(ctx, "test").setContentTitle("x").build()
        assertEquals(R.drawable.ic_stat_namma, n.smallIcon.resId)
        assertEquals(ContextCompat.getColor(ctx, R.color.notification_accent), n.color)
        // The small icon is a mask: white only, one even-odd path traced from the logo.
        val xml = File("src/main/res/drawable/ic_stat_namma.xml").readText()
        val fills = Regex("fillColor=\"([^\"]+)\"").findAll(xml).map { it.groupValues[1].uppercase() }.toSet()
        assertEquals(setOf("#FFFFFFFF"), fills)
        assertTrue(xml.contains("evenOdd") && xml.contains("make_stat_icon.py"))
        // No notification is built anywhere else with its own icon.
        val others = File("src/main/java").walkTopDown().filter { it.extension == "kt" }
            .filter { f -> f.readText().contains(".setSmallIcon(") && f.name != "NudgeAlerts.kt" }
            .filter { f -> !f.readText().contains(".setSmallIcon(com.namma.agent.work.NudgeAlerts.SMALL_ICON)") }
            .map { it.name }.toList()
        assertEquals(emptyList<String>(), others)
    }
}
