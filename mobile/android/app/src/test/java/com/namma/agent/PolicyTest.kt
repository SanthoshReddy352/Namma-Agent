package com.namma.agent

import com.namma.agent.data.JsonCodec
import com.namma.agent.data.decisionWhy
import com.namma.agent.data.obj
import com.namma.agent.data.ruleSummary
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Phase 17.7: the phone's "Why?" text for a tool step and its rule lines (Policy.kt). */
class PolicyTest {
    private fun json(s: String) = JsonCodec.parseToJsonElement(s).obj()

    @Test fun aTaintedDeclineSaysWhereTheTargetCameFrom() {
        val why = decisionWhy(json("""{"outcome":"ask","level":"ask","asked":true,"approved":false,
            "reason":"Asked: x@evil.com came from gmail_read (untrusted content), not from you.",
            "taint":[{"kind":"recipient","value":"x@evil.com","source":"gmail_read"}],
            "rule":{"id":"default-destructive","builtin":true}}"""))!!
        assertEquals("You declined it", why.headline)
        assertTrue(why.body.contains("x@evil.com (recipient, from gmail_read)"))
        assertTrue(why.body.contains("Rule: default-destructive (built-in)"))
        assertTrue(why.notable)
    }

    @Test fun aQuoteBackedRunIsNotableAndAPlainOneIsNot() {
        val quoted = decisionWhy(json("""{"outcome":"allow","level":"ask","quote":"email a@b.com the notes"}"""))!!
        assertEquals("Allowed", quoted.headline)
        assertTrue(quoted.body.contains("“email a@b.com the notes”"))
        assertTrue(quoted.notable)
        assertFalse(decisionWhy(json("""{"outcome":"allow","level":"auto","rule":{"id":"default","builtin":true}}"""))!!.notable)
        assertNull(decisionWhy(null))
    }

    @Test fun blocksAndUnaskedDeclinesHaveTheirOwnHeadlines() {
        assertEquals("Blocked: always handed to you",
            decisionWhy(json("""{"outcome":"block","level":"never","hard_block":"trade"}"""))!!.headline)
        assertEquals("Blocked: security marker in the call",
            decisionWhy(json("""{"outcome":"block","level":"never","canary":true}"""))!!.headline)
        assertEquals("Not run: needed your OK", decisionWhy(json("""{"outcome":"ask","level":"ask"}"""))!!.headline)
    }

    @Test fun ruleSummaryReadsLikeTheMatch() {
        assertEquals("gmail_send · to *@family.example · up to 500",
            ruleSummary(json("""{"tool":"gmail_send","recipient":"*@family.example","amount_max":500}""")))
        assertEquals("connector github", ruleSummary(json("""{"connector":"github"}""")))
    }
}
