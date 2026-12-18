package com.namma.agent.work

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.UiModeManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.media.AudioManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.namma.agent.R
import com.namma.agent.NammaApplication
import com.namma.agent.data.Api
import com.namma.agent.data.Nudges
import com.namma.agent.data.TokenVault
import com.namma.agent.data.jsonOf
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

/**
 * Phase 20 on the phone: the notification channels, Do Not Disturb reporting,
 * whether a spoken nudge would stay private, and the "Useful / Not useful"
 * buttons under a nudge.
 */
object NudgeAlerts {
    /** Every notification's small icon: the app's logo (the bust) as a white mask. */
    val SMALL_ICON = R.drawable.ic_stat_namma

    /** The logo's ink blue, tinting the small icon and the app name in the shade. */
    fun accent(ctx: Context): Int = ContextCompat.getColor(ctx, R.color.notification_accent)

    /** A notification builder with the app's logo and colour: use it for every notification. */
    fun builder(ctx: Context, channel: String): NotificationCompat.Builder =
        NotificationCompat.Builder(ctx, channel).setSmallIcon(SMALL_ICON).setColor(accent(ctx))

    fun createChannels(ctx: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = ctx.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(Nudges.CHANNEL_MESSAGES, "Messages from your agent", NotificationManager.IMPORTANCE_DEFAULT).apply {
                description = "Routines, watchers, briefs and nudges your agent sends you"
            }
        )
        nm.createNotificationChannel(
            NotificationChannel(Nudges.CHANNEL_TIME_SENSITIVE, "Time-sensitive", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "Reminders you set and urgent nudges — shown in full on the lock screen"
                lockscreenVisibility = android.app.Notification.VISIBILITY_PUBLIC
            }
        )
    }

    /** True when the phone is on Do Not Disturb (any filter but "all"). */
    fun dndOn(ctx: Context): Boolean =
        Nudges.isDnd(ctx.getSystemService(NotificationManager::class.java).currentInterruptionFilter)

    /** Tell a server whether the phone is on Do Not Disturb (it lapses there after 20 min). */
    suspend fun reportDnd(ctx: Context, api: Api) {
        runCatching { api.post("/api/proactivity/device", jsonOf("dnd" to dndOn(ctx))) }
    }

    fun privateAudio(ctx: Context): Boolean {
        val am = ctx.getSystemService(AudioManager::class.java) ?: return false
        return Nudges.isPrivateAudio(am.getDevices(AudioManager.GET_DEVICES_OUTPUTS).map { it.type })
    }

    fun inCar(ctx: Context): Boolean =
        ctx.getSystemService(UiModeManager::class.java)?.currentModeType == Configuration.UI_MODE_TYPE_CAR

    const val ACTION_FEEDBACK = "com.namma.agent.NUDGE_FEEDBACK"
    const val EXTRA_SERVER = "server_id"
    const val EXTRA_NUDGE = "nudge_id"
    const val EXTRA_OUTCOME = "outcome"
    const val EXTRA_NOTIFICATION = "notification_id"
}

/** "Useful" / "Not useful" under a nudge: sent to the server that sent it. */
class NudgeFeedbackReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != NudgeAlerts.ACTION_FEEDBACK) return
        val serverId = intent.getStringExtra(NudgeAlerts.EXTRA_SERVER).orEmpty()
        val nudgeId = intent.getStringExtra(NudgeAlerts.EXTRA_NUDGE).orEmpty()
        val outcome = intent.getStringExtra(NudgeAlerts.EXTRA_OUTCOME).orEmpty()
        val notification = intent.getIntExtra(NudgeAlerts.EXTRA_NOTIFICATION, 0)
        if (nudgeId.isBlank() || outcome !in setOf("acted", "not_useful", "opened")) return
        NotificationManagerCompat.from(context).cancel(notification)
        val pending = goAsync()
        val app = (context.applicationContext as NammaApplication).state
        CoroutineScope(Dispatchers.IO).launch {
            try {
                // 25.4: a nudge from the phone's own agent updates its own budget.
                if (serverId == com.namma.agent.device.DeviceNudges.SERVER_ID) { runCatching { app.device.proactive.feedback(nudgeId, outcome) }; return@launch }
                val (servers, _) = app.store.snapshot()
                val s = servers.firstOrNull { it.id == serverId && !it.isDevice } ?: return@launch
                runCatching {
                    Api(s.url, TokenVault.open(s.tokenEnc))
                        .post("/api/proactivity/nudges/$nudgeId/feedback", jsonOf("outcome" to outcome))
                }
            } finally {
                pending.finish()
            }
        }
    }
}
