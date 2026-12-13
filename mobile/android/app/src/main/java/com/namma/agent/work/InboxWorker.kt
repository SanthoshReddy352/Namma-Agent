package com.namma.agent.work

import android.Manifest
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.namma.agent.MainActivity
import com.namma.agent.NammaApplication
import com.namma.agent.R
import com.namma.agent.data.Api
import com.namma.agent.data.NudgeMeta
import com.namma.agent.data.Nudges
import com.namma.agent.data.TokenVault
import com.namma.agent.data.l
import com.namma.agent.data.nudgeMeta
import com.namma.agent.data.objs
import com.namma.agent.data.s
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withContext

/**
 * Picks up proactive messages (routines, watchers, reminders, Phase 20 nudges
 * and briefs) queued for the app on every linked server and shows them as
 * notifications. Each run also tells the server whether the phone is on Do Not
 * Disturb, so its attention budget holds all but urgent nudges meanwhile.
 */
class InboxWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val app = (applicationContext as NammaApplication).state
        val (servers, _) = app.store.snapshot()
        val speak = app.store.speakNudges.first()
        for (s in servers) {
            if (s.isDevice) continue          // the on-device agent notifies directly
            try {
                val api = Api(s.url, TokenVault.open(s.tokenEnc))
                NudgeAlerts.reportDnd(applicationContext, api)
                val seen = app.store.inboxSeen(s.id)
                val items = api.get("/api/devices/inbox?after=$seen&limit=20").objs("notifications")
                if (items.isEmpty()) continue
                // First sync on a fresh install: don't flood with history.
                if (seen > 0) items.reversed().takeLast(5).forEach { n ->
                    val meta = nudgeMeta(n)
                    notify(s.id, s.displayName, n.s("title"), n.s("body"), n.l("id").toInt(), meta)
                    if (Nudges.shouldSpeak(meta, speak, NudgeAlerts.privateAudio(applicationContext),
                            NudgeAlerts.inCar(applicationContext))) {
                        withContext(Dispatchers.Main) {
                            app.voice.speak("nudge-${meta?.nudgeId}", Nudges.spokenText(n.s("title"), n.s("body")))
                        }
                    }
                }
                app.store.setInboxSeen(s.id, items.maxOf { it.l("id") })
            } catch (_: Exception) {
                // Server asleep / unreachable: try again next period.
            }
        }
        return Result.success()
    }

    private fun notify(serverId: String, server: String, title: String, body: String, id: Int, meta: NudgeMeta?) {
        val ctx = applicationContext
        if (android.os.Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        val openIntent = Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
            .putExtra(MainActivity.EXTRA_ROUTE, Nudges.routeFor(meta))
        if (meta != null) openIntent.putExtra(MainActivity.EXTRA_NUDGE, meta.nudgeId).putExtra(MainActivity.EXTRA_SERVER, serverId)
        val open = PendingIntent.getActivity(ctx, id, openIntent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val b = NotificationCompat.Builder(ctx, Nudges.channelFor(meta))
            .setSmallIcon(R.drawable.ic_stat_namma)
            .setContentTitle(title.ifBlank { server })
            .setContentText(body.take(200))
            .setStyle(NotificationCompat.BigTextStyle().bigText(body.take(1500)))
            .setSubText(server)
            .setContentIntent(open)
            .setAutoCancel(true)
        if (meta != null) {
            b.addAction(0, "Useful", feedback(serverId, meta.nudgeId, "acted", id))
            b.addAction(0, "Not useful", feedback(serverId, meta.nudgeId, "not_useful", id))
        }
        if (meta?.timeSensitive == true) {
            // Lock-screen card: heads-up, shown in full while locked, filed as a reminder.
            b.setPriority(NotificationCompat.PRIORITY_HIGH)
                .setCategory(if (meta.source == "reminder") NotificationCompat.CATEGORY_REMINDER else NotificationCompat.CATEGORY_EVENT)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
        }
        NotificationManagerCompat.from(ctx).notify(id, b.build())
    }

    private fun feedback(serverId: String, nudgeId: String, outcome: String, notificationId: Int): PendingIntent {
        val ctx = applicationContext
        val i = Intent(ctx, NudgeFeedbackReceiver::class.java).setAction(NudgeAlerts.ACTION_FEEDBACK)
            .putExtra(NudgeAlerts.EXTRA_SERVER, serverId).putExtra(NudgeAlerts.EXTRA_NUDGE, nudgeId)
            .putExtra(NudgeAlerts.EXTRA_OUTCOME, outcome).putExtra(NudgeAlerts.EXTRA_NOTIFICATION, notificationId)
        val code = (nudgeId + outcome).hashCode()
        return PendingIntent.getBroadcast(ctx, code, i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }

    companion object { const val CHANNEL = Nudges.CHANNEL_MESSAGES }
}
