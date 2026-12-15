package com.namma.agent.daily

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.provider.Telephony
import java.time.LocalDate

/**
 * Phase 21.9 (`full` build): a new SMS that is a train or flight ticket for today or
 * tomorrow is pinned on the lock screen at once. Nothing is stored and nothing leaves
 * the phone; the other trackers read the inbox only when asked.
 */
class SmsReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) return
        if (!com.namma.agent.hands.HandsPrefs(context).smsConsented) return
        val body = runCatching { Telephony.Sms.Intents.getMessagesFromIntent(intent).joinToString("") { it.messageBody.orEmpty() } }.getOrNull() ?: return
        val today = LocalDate.now()
        val pass = DailyParsers.travel(body, today) ?: return
        val d = pass.date ?: return
        if (!d.isBefore(today) && !d.isAfter(today.plusDays(1))) Passes.pin(context, pass)
    }
}
