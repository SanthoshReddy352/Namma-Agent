package com.namma.agent.device

import android.content.Context
import android.content.Intent
import android.content.IntentSender
import android.content.pm.PackageManager
import androidx.core.content.ContextCompat
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull

/**
 * How the on-device agent asks the user for something only a screen can give
 * (Phase 25.1): a runtime permission, or Google's consent sheet. A tool runs in a
 * coroutine with no Activity, so the app's main screen registers itself as the
 * [Host] while it is in front, and tools wait for the answer.
 *
 * With nothing in front (Quick Ask, a background run), [host] is null and the tool
 * says what to open instead of failing silently.
 */
object UiBridge {
    interface Host {
        /** Explain [why], then show the system prompt. True when every permission was granted. */
        suspend fun requestPermissions(permissions: Array<String>, why: String): Boolean

        /** Launch an IntentSender (Google's consent sheet) and return the result data, or null if cancelled. */
        suspend fun launch(sender: IntentSender): Intent?
    }

    @Volatile var host: Host? = null

    /** One prompt at a time: two tools asking at once would stack dialogs. */
    private val lock = Mutex()

    fun granted(context: Context, permissions: Array<String>): Boolean =
        permissions.all { ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED }

    /**
     * True when [permissions] are granted, asking first if the app is on screen.
     * Never asks from the background: the caller tells the user what to allow.
     */
    suspend fun ensure(context: Context, permissions: Array<String>, why: String): Boolean {
        if (granted(context, permissions)) return true
        val h = host ?: return false
        return lock.withLock {
            if (granted(context, permissions)) true
            else (withTimeoutOrNull(ANSWER_MS) { runCatching { h.requestPermissions(permissions, why) }.getOrDefault(false) } ?: false) &&
                granted(context, permissions)
        }
    }

    /** Launch [sender] on the main screen; null with no screen or when cancelled. */
    suspend fun launch(sender: IntentSender): Intent? {
        val h = host ?: return null
        return lock.withLock { withTimeoutOrNull(ANSWER_MS) { runCatching { h.launch(sender) }.getOrNull() } }
    }

    /** A prompt nobody answers (the screen was recreated, the phone put down) gives up after this. */
    private const val ANSWER_MS = 3 * 60_000L
}
