package com.namma.agent.flavor

import android.content.Context
import com.namma.agent.daily.SmsTools
import com.namma.agent.device.PhoneTool
import com.namma.agent.hands.HandsTools
import com.namma.agent.hands.RecorderTools
import com.namma.agent.hands.ShizukuTools

/** Phase 21.4: the tools only the `full` (sideload) build has. The `play` build's twin returns none. */
class FlavorTools(private val context: Context) {
    fun all(): List<PhoneTool> = HandsTools(context).all() + RecorderTools(context).all() + ShizukuTools(context).all() + SmsTools(context).all()

    companion object {
        const val FULL = true
    }
}
