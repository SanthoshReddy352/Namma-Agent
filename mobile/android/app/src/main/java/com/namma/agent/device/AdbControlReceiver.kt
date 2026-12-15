package com.namma.agent.device

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.namma.agent.R

/**
 * Phase 21.7, phone side: the desktop agent's ADB tools broadcast this before each
 * action. Only the shell can send it (the receiver needs android.permission.DUMP,
 * which apps can't hold), so it can't be faked by another app. It keeps an ongoing
 * "your computer is controlling this phone" notice up while actions keep coming.
 */
class AdbControlReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION) return
        val what = intent.getStringExtra("what").orEmpty().take(120)
        val nm = context.getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26) nm.createNotificationChannel(
            NotificationChannel(CHANNEL, "Computer control", NotificationManager.IMPORTANCE_LOW).apply {
                description = "Shown while the agent on your computer controls this phone over USB debugging"
            })
        val n = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_namma)
            .setContentTitle(title(what))
            .setContentText(body(what))
            .setStyle(NotificationCompat.BigTextStyle().bigText(body(what)))
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setTimeoutAfter(TIMEOUT_MS)
            .build()
        runCatching { NotificationManagerCompat.from(context).notify(ID, n) }
    }

    companion object {
        const val ACTION = "com.namma.agent.ADB_CONTROL"
        const val CHANNEL = "adb_control"
        const val ID = 7_217
        const val TIMEOUT_MS = 2 * 60_000L

        fun title(what: String) = "Your computer is controlling this phone"
        fun body(what: String) = (if (what.isBlank()) "" else "Now: $what. ") +
            "Unplug the cable or turn off USB debugging to stop it. This notice goes away 2 minutes after the last action."
    }
}
