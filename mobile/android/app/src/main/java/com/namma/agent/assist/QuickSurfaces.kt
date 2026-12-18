package com.namma.agent.assist

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.StatusBarManager
import android.app.role.RoleManager
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.ShortcutInfo
import android.content.pm.ShortcutManager
import android.graphics.drawable.Icon
import android.os.Build
import android.provider.Settings
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.widget.RemoteViews
import com.namma.agent.R

/** Quick Settings tile: one tap opens the ask sheet over whatever is on screen. */
class AskTileService : TileService() {
    override fun onStartListening() {
        qsTile?.apply { state = Tile.STATE_INACTIVE; label = getString(R.string.quick_ask); updateTile() }
    }

    @SuppressLint("StartActivityAndCollapseDeprecated")
    override fun onClick() {
        val i = quickAskIntent(this)
        if (Build.VERSION.SDK_INT >= 34) {
            startActivityAndCollapse(PendingIntent.getActivity(this, 1, i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
        } else {
            @Suppress("DEPRECATION") startActivityAndCollapse(i)
        }
    }
}

/** Home-screen widget: "Ask" and a mic button. */
class AskWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        ids.forEach { manager.updateAppWidget(it, views(context)) }
    }

    companion object {
        fun views(ctx: Context): RemoteViews = RemoteViews(ctx.packageName, R.layout.widget_ask).apply {
            setOnClickPendingIntent(R.id.widget_ask, PendingIntent.getActivity(ctx, 2, quickAskIntent(ctx),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            setOnClickPendingIntent(R.id.widget_mic, PendingIntent.getActivity(ctx, 3,
                quickAskIntent(ctx).putExtra(QuickAskActivity.EXTRA_VOICE, true),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
        }
    }
}

fun quickAskIntent(ctx: Context): Intent = Intent(ctx, QuickAskActivity::class.java)
    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)

/** Settings → Assistant: become the default assistant, add the tile, the widget, a bubble. */
object QuickSurfaces {
    const val BUBBLE_CHANNEL = "quick_ask_bubble"
    private const val BUBBLE_SHORTCUT = "quick_ask"
    private const val BUBBLE_ID = 1904

    fun isDefaultAssistant(ctx: Context): Boolean = if (Build.VERSION.SDK_INT >= 29) {
        ctx.getSystemService(RoleManager::class.java)?.isRoleHeld(RoleManager.ROLE_ASSISTANT) == true
    } else {
        Settings.Secure.getString(ctx.contentResolver, "assistant").orEmpty().startsWith(ctx.packageName + "/")
    }

    /** The role request (Android 10+), when the system offers it for the assistant role. */
    fun roleRequest(ctx: Context): Intent? {
        if (Build.VERSION.SDK_INT < 29) return null
        val rm = ctx.getSystemService(RoleManager::class.java) ?: return null
        return if (rm.isRoleAvailable(RoleManager.ROLE_ASSISTANT) && !rm.isRoleHeld(RoleManager.ROLE_ASSISTANT))
            rm.createRequestRoleIntent(RoleManager.ROLE_ASSISTANT) else null
    }

    /** Android's "Default digital assistant app" page: always works, one more tap. */
    fun assistantSettings(): Intent = Intent(Settings.ACTION_VOICE_INPUT_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

    /** Ask the system to add the tile (Android 13+). Returns false where the user must add it by hand. */
    fun requestTile(ctx: Context, done: (Boolean) -> Unit): Boolean {
        if (Build.VERSION.SDK_INT < 33) return false
        val sbm = ctx.getSystemService(StatusBarManager::class.java) ?: return false
        sbm.requestAddTileService(ComponentName(ctx, AskTileService::class.java), ctx.getString(R.string.quick_ask),
            Icon.createWithResource(ctx, R.drawable.ic_quick_ask), ctx.mainExecutor) { result ->
            done(result == StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ADDED ||
                 result == StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ALREADY_ADDED)
        }
        return true
    }

    /** Ask the launcher to pin the widget. */
    fun requestWidget(ctx: Context): Boolean {
        val m = AppWidgetManager.getInstance(ctx) ?: return false
        if (!m.isRequestPinAppWidgetSupported) return false
        return m.requestPinAppWidget(ComponentName(ctx, AskWidget::class.java), null, null)
    }

    val bubblesSupported: Boolean get() = Build.VERSION.SDK_INT >= 30

    /** Post the floating bubble (Android 11+): a conversation notification whose bubble is the ask sheet. */
    fun showBubble(ctx: Context, name: String): Boolean {
        if (Build.VERSION.SDK_INT < 30) return false
        val nm = ctx.getSystemService(NotificationManager::class.java) ?: return false
        nm.createNotificationChannel(NotificationChannel(BUBBLE_CHANNEL, ctx.getString(R.string.quick_ask),
            NotificationManager.IMPORTANCE_DEFAULT).apply { setAllowBubbles(true); setSound(null, null) })
        val icon = Icon.createWithResource(ctx, R.mipmap.ic_launcher)
        val person = android.app.Person.Builder().setName(name).setIcon(icon).setBot(true).setImportant(true).build()
        val target = quickAskIntent(ctx).setAction(Intent.ACTION_VIEW)
        ctx.getSystemService(ShortcutManager::class.java)?.pushDynamicShortcut(
            ShortcutInfo.Builder(ctx, BUBBLE_SHORTCUT).setShortLabel(name).setLongLived(true).setIcon(icon)
                .setPerson(person).setIntent(target).build())
        val bubbleIntent = PendingIntent.getActivity(ctx, 4, Intent(ctx, QuickAskActivity::class.java),
            PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = Notification.Builder(ctx, BUBBLE_CHANNEL)
            .setSmallIcon(com.namma.agent.work.NudgeAlerts.SMALL_ICON).setColor(com.namma.agent.work.NudgeAlerts.accent(ctx))
            .setContentTitle(name).setContentText(ctx.getString(R.string.quick_ask_bubble_text))
            .setShortcutId(BUBBLE_SHORTCUT).addPerson(person)
            .setStyle(Notification.MessagingStyle(person).addMessage(ctx.getString(R.string.quick_ask_bubble_text), System.currentTimeMillis(), person))
            .setBubbleMetadata(Notification.BubbleMetadata.Builder(bubbleIntent, icon)
                .setDesiredHeight(560).setAutoExpandBubble(false).setSuppressNotification(true).build())
            .setContentIntent(bubbleIntent)
            .build()
        return runCatching { nm.notify(BUBBLE_ID, n); true }.getOrDefault(false)
    }
}
