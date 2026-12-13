package com.namma.agent

import android.app.Application
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import coil.ImageLoader
import coil.ImageLoaderFactory
import com.namma.agent.data.AppState
import com.namma.agent.work.InboxWorker
import java.util.concurrent.TimeUnit

class NammaApplication : Application(), ImageLoaderFactory {
    lateinit var state: AppState
        private set

    override fun onCreate() {
        super.onCreate()
        state = AppState(this)
        // Messages, plus a time-sensitive channel (heads-up, full on the lock screen).
        com.namma.agent.work.NudgeAlerts.createChannels(this)
        // Proactive messages (routines, watchers, reminders) are picked up in the
        // background every 15 minutes — Android's minimum for periodic work.
        WorkManager.getInstance(this).enqueueUniquePeriodicWork(
            "namma-inbox",
            ExistingPeriodicWorkPolicy.KEEP,
            PeriodicWorkRequestBuilder<InboxWorker>(15, TimeUnit.MINUTES)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .build(),
        )
    }

    /** Images from the agent (/api/media/…) need the device key — use the active link's client. */
    override fun newImageLoader(): ImageLoader =
        ImageLoader.Builder(this)
            .okHttpClient {
                // One client for every server: the active link's key is added per request.
                com.namma.agent.data.Api.shared.newBuilder().addInterceptor { chain ->
                    val req = chain.request()
                    val api = state.link.value?.api
                    if (api != null && api.token.isNotEmpty() && req.url.toString().startsWith(api.baseUrl)) {
                        chain.proceed(req.newBuilder().header("Authorization", "Bearer ${api.token}").build())
                    } else chain.proceed(req)
                }.build()
            }
            .crossfade(true)
            .build()
}
