package com.namma.agent.device

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.ForegroundInfo
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.namma.agent.R
import com.namma.agent.work.InboxWorker
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import java.util.concurrent.TimeUnit

/**
 * Phase 25.3: how Android wakes the phone's automations.
 *
 * - One alarm for the next reminder or routine. It is exact when Android allows it
 *   ("Alarms & reminders"); otherwise inexact, and the reply that set it says so.
 * - The alarm's receiver shows due reminders at once, then starts [AutomationWorker]
 *   (expedited) for routines, which can run for minutes.
 * - Watchers are checked by [WatcherWorker], periodic work every 15 minutes (Android's floor),
 *   only while at least one watcher is on.
 * - After a reboot, an app update or a clock change, the receiver sets the alarm again
 *   and the worker settles anything missed (catch-up).
 */
object AutomationWork {
    const val ACTION_WAKE = "com.namma.agent.AUTOMATION_WAKE"
    private const val REQUEST = 7301
    private const val WORK = "namma-automations"
    private const val WATCH = "namma-watchers"

    fun canExact(context: Context): Boolean =
        Build.VERSION.SDK_INT < 31 || context.getSystemService(AlarmManager::class.java)?.canScheduleExactAlarms() == true

    private fun wakeIntent(context: Context) = PendingIntent.getBroadcast(context, REQUEST,
        Intent(context, AutomationAlarmReceiver::class.java).setAction(ACTION_WAKE),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    /** Sets (or clears) the one wake-up alarm and the watcher worker from what's stored. */
    fun reschedule(context: Context, automations: Automations) {
        val am = context.getSystemService(AlarmManager::class.java) ?: return
        val pi = wakeIntent(context)
        val next = automations.nextWake()
        if (next == null) am.cancel(pi)
        else {
            val at = (next * 1000).toLong()
            if (canExact(context)) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi)
            else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi)
        }
        val wm = WorkManager.getInstance(context)
        if (automations.hasEnabledWatchers()) wm.enqueueUniquePeriodicWork(WATCH, ExistingPeriodicWorkPolicy.KEEP,
            PeriodicWorkRequestBuilder<WatcherWorker>(15, TimeUnit.MINUTES).build())
        else wm.cancelUniqueWork(WATCH)
    }

    /** Starts the worker now (it runs what is due, then sets the next alarm). */
    fun runNow(context: Context) {
        WorkManager.getInstance(context).enqueueUniqueWork(WORK, ExistingWorkPolicy.APPEND_OR_REPLACE,
            OneTimeWorkRequestBuilder<AutomationWorker>().setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST).build())
    }

    internal fun agent(context: Context): DeviceAgent? =
        (context.applicationContext as? com.namma.agent.NammaApplication)?.state?.device

    internal fun foreground(context: Context): ForegroundInfo {
        val n = NotificationCompat.Builder(context, InboxWorker.CHANNEL).setSmallIcon(R.drawable.ic_stat_namma)
            .setContentTitle("Running an automation").setOngoing(true).setSilent(true).build()
        // Only Android 11 and older run expedited work as a foreground service.
        return ForegroundInfo(REQUEST, n)
    }
}

/** The alarm, and reboot / update / clock changes: show due reminders now, then run the worker. */
class AutomationAlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val pending = goAsync()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                AutomationWork.agent(context)?.automations?.fireDueReminders()
                AutomationWork.runNow(context)
            } finally {
                pending.finish()
            }
        }
    }
}

/** Runs due routines and settles missed ones (Phase 25.3). */
class AutomationWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        AutomationWork.agent(applicationContext)?.automations?.tick() ?: return Result.success()
        return Result.success()
    }

    override suspend fun getForegroundInfo(): ForegroundInfo = AutomationWork.foreground(applicationContext)
}

/** Checks the watchers that are due (Phase 25.3). */
class WatcherWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        AutomationWork.agent(applicationContext)?.automations?.tickWatchers()
        return Result.success()
    }
}
