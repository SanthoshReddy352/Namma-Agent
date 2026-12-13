package com.namma.agent

import com.namma.agent.data.jsonOf
import com.namma.agent.ui.screens.connectedIdentity
import com.namma.agent.ui.screens.connectorAccountLine
import com.namma.agent.ui.screens.signinReport
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** Phase 18: the account line Settings → Connectors shows (never a token). */
class ConnectorScreensTest {
    @Test fun accountLineShowsLabelIdentityDefaultAndHealth() {
        assertEquals("Work · octo@example.com · default · working",
            connectorAccountLine(jsonOf("label" to "Work", "identity" to "octo@example.com", "default" to true,
                "health" to mapOf("ok" to true, "detail" to "HTTP 200"))))
        assertEquals("Personal · failing: HTTP 401",
            connectorAccountLine(jsonOf("label" to "Personal", "identity" to "Personal", "default" to false,
                "health" to mapOf("ok" to false, "detail" to "HTTP 401"))))
        assertEquals("Main · default · untested",
            connectorAccountLine(jsonOf("label" to "Main", "identity" to "", "default" to true)))
    }

    /** Phase 18.12: the chat sign-in card's live status and its one report to the agent. */
    @Test fun chatCardSeesTheAccountOnceTheSignInLands() {
        val before = jsonOf("connectors" to listOf(mapOf("id" to "notion", "accounts" to emptyList<Any>())))
        assertNull(connectedIdentity(before, "notion"))
        assertNull(connectedIdentity(before, "google"))
        val after = jsonOf("connectors" to listOf(mapOf("id" to "notion", "accounts" to listOf(
            mapOf("id" to "a1", "label" to "Work", "identity" to "", "default" to false),
            mapOf("id" to "a2", "label" to "Home", "identity" to "me@example.com", "default" to true)))))
        assertEquals("me@example.com", connectedIdentity(after, "notion"))
        assertEquals("[setup] signed in to Notion as me@example.com.", signinReport("Notion", "me@example.com", null))
        assertEquals("[setup] signed in to Notion.", signinReport("Notion", null, null))
        assertEquals("[setup] Notion sign-in failed: access_denied", signinReport("Notion", null, "access_denied"))
    }
}
