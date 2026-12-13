package com.namma.agent

import com.namma.agent.data.JsonCodec
import com.namma.agent.data.SubRun
import com.namma.agent.data.obj
import com.namma.agent.data.parseRun
import com.namma.agent.data.runBudgetLine
import com.namma.agent.ui.chat.Msg
import com.namma.agent.ui.chat.fmtUsd
import com.namma.agent.ui.chat.phoneTtft
import com.namma.agent.ui.chat.resumePrompt
import com.namma.agent.ui.chat.setupSwitchSpec
import com.namma.agent.ui.chat.turnStats
import com.namma.agent.ui.chat.withLaterUsage
import com.namma.agent.ui.chat.withTurnStats
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Phase 15 on Android: the reply footer, sub-agent run cards and the Setup-mode card. */
class Phase15Test {
    private fun json(s: String) = JsonCodec.parseToJsonElement(s).obj()

    @Test fun laterUsageUpdatesTheFooterButKeepsTheTime() {
        val m = Msg("a", "assistant", "hi").withTurnStats(json(
            """{"ttft": 2.4, "tokens": 1100, "cost": 0.0042, "cost_inr": 0.36}"""))
            .withLaterUsage(json("""{"tokens": 1450, "cost": 0.0044, "cost_inr": 0.37,
               "by_kind": {"turn": {"tokens": 1100}, "memory": {"tokens": 350}}}"""))
        assertEquals("2.4s to first token · 1,450 tokens · $0.0044 (₹0.37)", turnStats(m, 0))
    }

    @Test fun phoneTtftLeavesOutTheApprovalWait() {
        assertEquals(2.0, phoneTtft(5_000_000_000L, 3.0), 1e-9)
        assertEquals(5.0, phoneTtft(5_000_000_000L, null), 1e-9)
        assertEquals(0.0, phoneTtft(1_000_000_000L, 3.0), 1e-9)
    }

    @Test fun footerShowsCostRupeesAndSubAgents() {
        val m = Msg("a", "assistant", "hi").withTurnStats(json(
            """{"ttft": 2.4, "tokens": 14621, "cost": 0.007947, "cost_inr": 0.68,
               "by_kind": {"turn": {"tokens": 10844}, "delegate": {"tokens": 3777}}}"""))
        assertEquals("2.4s to first token · 14,621 tokens · $0.0079 (₹0.68) · incl. sub-agents 3,777",
            turnStats(m, 0))
    }

    @Test fun thePhonesOwnTimeWinsOverTheServers() {
        val m = Msg("a", "assistant", "hi", tokens = 10, seconds = 1.0, clientSeconds = 1.6)
        assertTrue(turnStats(m, 0)!!.startsWith("1.6s to first token"))
    }

    @Test fun estimatedCountsAndPartialCostAreMarked() {
        val m = Msg("a", "assistant", "hi").withTurnStats(json(
            """{"tokens": 500, "estimated": true, "cost": 0.5, "cost_partial": true}"""))
        assertEquals("~500 tokens · ≥$0.500", turnStats(m, 0))
    }

    @Test fun unknownCostShowsNoDollarFigure() {
        val m = Msg("a", "assistant", "hi").withTurnStats(json("""{"tokens": 100, "cost": null}"""))
        assertEquals("100 tokens", turnStats(m, 0))
    }

    @Test fun dollarsAreFormattedLikeTheDesktop() {
        assertEquals("$0.0005", fmtUsd(0.000512))
        assertEquals("$0.046", fmtUsd(0.0456))
        assertEquals("$2.50", fmtUsd(2.5))
    }

    @Test fun runCardsShowRoundsAgainstTheLimitAndCost() {
        val r = parseRun(json(
            """{"id": "r9", "name": "Research", "status": "partial", "exit_reason": "step_limit",
               "meta": {"step_limit": 15, "resumed_from": "r1",
                        "stats": {"rounds": 15, "tokens": 42000, "cost": 0.021}}}""")) as SubRun
        assertEquals("step_limit", r.exitReason)
        assertEquals("15 / 15 rounds · 42.0K tokens · $0.021 · resumed · budget 15 rounds", runBudgetLine(r))
        assertEquals("Resume the sub-agent “Research” where it stopped (delegate_task with resume=\"r9\").",
            resumePrompt(r))
    }

    @Test fun setupSwitchCardReadsItsFence() {
        assertEquals("Telegram" to "set up Telegram",
            setupSwitchSpec("""{"service": "Telegram", "text": "set up Telegram"}"""))
        assertNull(setupSwitchSpec("not json"))
        assertNull(setupSwitchSpec("""{"service": "Telegram"}"""))
    }
}
