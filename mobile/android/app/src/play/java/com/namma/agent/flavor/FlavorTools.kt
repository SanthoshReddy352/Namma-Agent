package com.namma.agent.flavor

import android.content.Context
import com.namma.agent.device.PhoneTool

/**
 * Phase 21.4: the `play` build leaves out hands mode (accessibility), Shizuku and SMS /
 * call-log reading, which Play restricts. Same app id and keys as `full`.
 */
class FlavorTools(@Suppress("unused") private val context: Context) {
    fun all(): List<PhoneTool> = emptyList()

    companion object {
        const val FULL = false
    }
}
