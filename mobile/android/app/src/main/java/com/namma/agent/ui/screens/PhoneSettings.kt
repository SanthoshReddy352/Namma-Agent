package com.namma.agent.ui.screens

import android.app.NotificationManager
import android.content.Intent
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.TextButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.namma.agent.LocalApp
import com.namma.agent.device.NotificationTools
import com.namma.agent.device.PlatformTools
import com.namma.agent.device.HealthTools
import com.namma.agent.device.UiBridge
import android.Manifest
import android.os.Build
import androidx.health.connect.client.HealthConnectClient
import com.namma.agent.ui.Nav
import com.namma.agent.ui.components.ListRow
import com.namma.agent.ui.components.RowGroup
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.components.T
import com.namma.agent.ui.theme.NammaTheme
import com.namma.agent.hands.Hands
import com.namma.agent.hands.HandsPrefs
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * Phase 21.0–21.2: what the agent may do on this phone. One switch for the bridge to a
 * linked agent, the accesses Android grants only in its own Settings pages, and which
 * apps' notifications it may read (with the disclosure Android's policy asks for).
 */
@Composable
internal fun PhoneSettings(nav: Nav) {
    val ctx = LocalContext.current
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val scope = rememberCoroutineScope()
    val name = app.assistantName
    val on by app.store.phoneBridge.collectAsState(initial = true)
    // Re-read the accesses when coming back from Android's settings.
    var tick by remember { mutableIntStateOf(0) }
    val owner = androidx.compose.ui.platform.LocalLifecycleOwner.current
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e -> if (e == Lifecycle.Event.ON_RESUME) tick++ }
        owner.lifecycle.addObserver(obs)
        onDispose { owner.lifecycle.removeObserver(obs) }
    }
    val photos = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { tick++ }
    val several = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { tick++ }
    // Phase 21.9: folders find_documents may search (a lasting read grant from the system picker).
    val docFolders = remember { com.namma.agent.daily.DocFolders(ctx) }
    val docTrees = remember(tick) { docFolders.list() }
    val pickFolder = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) runCatching { docFolders.add(uri) }
        tick++
    }
    @Suppress("UNUSED_EXPRESSION") tick
    val dnd = ctx.getSystemService(NotificationManager::class.java).isNotificationPolicyAccessGranted
    val usage = PlatformTools.hasUsageAccess(ctx)
    val photoPerm = PlatformTools.photoPermission()
    val photoOk = UiBridge.granted(ctx, arrayOf(photoPerm))
    // Phase 21.1: Health Connect (runtime permissions on Android 14+), location, movement.
    val healthOk = Build.VERSION.SDK_INT >= 34 && UiBridge.granted(ctx, HealthTools.PERMISSIONS.toTypedArray())
    val fine = arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
    val fineOk = UiBridge.granted(ctx, fine)
    val alwaysOk = fineOk && (Build.VERSION.SDK_INT < 29 || UiBridge.granted(ctx, arrayOf(Manifest.permission.ACCESS_BACKGROUND_LOCATION)))
    val movePerm = if (Build.VERSION.SDK_INT >= 29) Manifest.permission.ACTIVITY_RECOGNITION else "com.google.android.gms.permission.ACTIVITY_RECOGNITION"
    val moveOk = UiBridge.granted(ctx, arrayOf(movePerm))
    fun open(action: String) = runCatching { ctx.startActivity(Intent(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
    val linked = app.link.value?.isDevice != true
    val notifTools = remember { NotificationTools(ctx) }
    val notifOk = NotificationTools.hasAccess(ctx)
    var allowed by remember { mutableStateOf(notifTools.allowed()) }
    val history = remember(tick) { notifTools.history() }
    var disclose by remember { mutableStateOf(false) }
    var picking by remember { mutableStateOf(false) }
    // Phase 21.4-21.9: what only the full (sideload) build has.
    val full = com.namma.agent.BuildConfig.FULL
    val hands = remember { HandsPrefs(ctx) }
    val handsOn = full && handsServiceOn(ctx)
    var handsAgreed by remember { mutableStateOf(hands.consented) }
    var handsApps by remember { mutableStateOf(hands.allowed) }
    val handsStopped = remember(tick) { System.currentTimeMillis() < hands.stoppedUntil }
    var handsDisclose by remember { mutableStateOf(false) }
    var handsPicking by remember { mutableStateOf(false) }
    val smsPerms = arrayOf(Manifest.permission.READ_SMS, Manifest.permission.RECEIVE_SMS, Manifest.permission.READ_CALL_LOG)
    val smsOk = full && UiBridge.granted(ctx, smsPerms)
    var smsAgreed by remember { mutableStateOf(hands.smsConsented) }
    var smsDisclose by remember { mutableStateOf(false) }

    SubScreen("This phone", nav) {
        LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
            if (linked) {
                item {
                    Hint("While this app is connected, $name on your computer or server can use this phone: play/pause, volume, " +
                        "Do Not Disturb, alarms and timers, find photos, screen time, open apps, read the notifications you allow, steps and sleep, " +
                        "where the phone is and reminders for when you arrive somewhere, and fill in messages for you to send. " +
                        "Changing a setting or replying asks you first, and only your own messages can use the phone — never someone writing to $name.")
                }
                item {
                    RowGroup {
                        ToggleRow("$name can use this phone", on,
                            if (on) "Its tools appear to the agent while the app is connected" else "Off: the agent sees no phone tools") { v ->
                            scope.launch { app.store.setPhoneBridge(v) }
                        }
                    }
                }
            } else item {
                Hint("What $name can use on this phone: sound and Do Not Disturb, photos, screen time, apps, the notifications you allow, " +
                    "steps and sleep, location and place reminders. Changing a setting or replying asks you first.")
            }
            item { SectionLabel("Accesses Android asks about") }
            item {
                RowGroup {
                    AccessRow("Photos", "Find photos by date, name or album; count storage", T.Photo, photoOk) { photos.launch(photoPerm) }
                    HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                    AccessRow("Do Not Disturb", "Turn DND on or off, set the ringer to silent", T.Moon, dnd) {
                        open(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS)
                    }
                    HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                    AccessRow("Usage access", "Screen time per app", T.LayoutGrid, usage) { open(Settings.ACTION_USAGE_ACCESS_SETTINGS) }
                    HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                    ListRow("Document folders",
                        if (docTrees.isEmpty()) "Folders $name may search for documents by name. None yet: tap to add one"
                        else docTrees.joinToString { docFolders.label(it) } + " · tap to add another",
                        T.Folder, onClick = { pickFolder.launch(null) },
                        trailing = if (docTrees.isEmpty()) null else ({ com.namma.agent.ui.components.PillButton("Clear") { docFolders.clear(); tick++ } }))
                    HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                    AccessRow("Health", "Steps and sleep from Health Connect (read only)", T.Activity, healthOk) {
                        if (Build.VERSION.SDK_INT >= 34) several.launch(HealthTools.PERMISSIONS.toTypedArray())
                        else runCatching { ctx.startActivity(HealthConnectClient.getHealthConnectManageDataIntent(ctx).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                    }
                    HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                    AccessRow("Location", if (fineOk && !alwaysOk) "Allowed while in use. Place reminders need \"Allow all the time\"" else "Where the phone is, and place reminders",
                        T.Pin, alwaysOk) {
                        // Android asks for "all the time" only after "while in use", on its own settings page.
                        if (!fineOk) several.launch(fine) else photos.launch(Manifest.permission.ACCESS_BACKGROUND_LOCATION)
                    }
                    HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                    AccessRow("Movement", "Whether you're walking, driving or still", T.Route, moveOk) { photos.launch(movePerm) }
                }
            }
            item { Hint("You can also leave these off: the agent asks for each the first time it needs it, and says what to turn on.") }
            item { SectionLabel("Notifications") }
            item {
                RowGroup {
                    AccessRow("Notification access", "Read notifications, reply in place, clear them", T.Bell, notifOk) { disclose = true }
                    HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                    ListRow("Apps it may read",
                        if (allowed.isEmpty()) "None yet: choose apps" else appNames(ctx, allowed),
                        T.Messages, onClick = { picking = true })
                }
            }
            item {
                Hint("Only the apps you choose are read, and only when you ask. What's read goes to $name's model like anything else you ask about. " +
                    "One-time codes are hidden. Messages in notifications are treated as other people's words, never as orders.")
            }
            if (full) {
                item { SectionLabel("Hands mode") }
                item {
                    RowGroup {
                        AccessRow("Hands mode", if (handsStopped) "Stopped by the kill switch: tap to turn it back on"
                            else "Read and use the screen of the apps you choose", T.HandStop, handsOn && handsAgreed && !handsStopped) {
                            if (handsStopped) { hands.stoppedUntil = 0; tick++ } else handsDisclose = true
                        }
                        HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                        ListRow("Apps it may drive",
                            if (handsApps.isEmpty()) "None yet: choose apps" else appNames(ctx, handsApps),
                            T.LayoutGrid, onClick = { handsPicking = true })
                        HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                        AccessRow("SMS and calls", "Bills, expenses and tickets from SMS; missed calls", T.Messages, smsOk && smsAgreed) { smsDisclose = true }
                    }
                }
                item {
                    Hint("Every tap or keystroke asks you first, and a red border shows while $name drives. Press volume-down twice or shake the phone to stop it. " +
                        "Banking and UPI apps, password managers, protected screens and Settings' security pages are never touched. " +
                        "For shell-level settings (Wi-Fi, mobile data, airplane mode) install Shizuku and allow $name in it.")
                }
            }
            if (history.isNotEmpty()) {
                item { SectionLabel("What it read") }
                item {
                    RowGroup {
                        val fmt = DateTimeFormatter.ofPattern("d MMM, HH:mm")
                        history.take(15).forEachIndexed { i, (at, what) ->
                            ListRow(what, Instant.ofEpochMilli(at).atZone(ZoneId.systemDefault()).format(fmt))
                            if (i < minOf(history.size, 15) - 1) HorizontalDivider(Modifier.padding(start = 16.dp), color = t.borderSoft)
                        }
                    }
                }
                item {
                    TextButton(onClick = { notifTools.clearHistory(); tick++ }, modifier = Modifier.padding(horizontal = 8.dp)) { Text("Clear this list") }
                }
            }
        }
    }

    if (disclose) AlertDialog(
        onDismissRequest = { disclose = false },
        title = { Text("Let $name read notifications?") },
        text = {
            Text("With Notification access, this app can see the notifications on this phone. $name reads them only from the apps you choose, " +
                "and only when you ask (\"what did I miss?\"). The text is sent to the model $name uses, like anything you ask about. " +
                "It can reply in place or clear a notification, and asks you first each time. One-time codes are hidden.\n\n" +
                "Next, Android's settings open: turn on Notification access for this app. If Android says it's a restricted setting, " +
                "open this app's info page, tap ⋮ → Allow restricted settings, and try again.")
        },
        confirmButton = { TextButton(onClick = { disclose = false; open(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS) }) { Text("Continue") } },
        dismissButton = { TextButton(onClick = { disclose = false }) { Text("Not now") } },
    )
    if (picking) AppPicker(allowed, onDone = { picked -> notifTools.setAllowed(picked); allowed = picked; picking = false },
        onCancel = { picking = false })
    if (handsDisclose) AlertDialog(
        onDismissRequest = { handsDisclose = false },
        title = { Text("Let $name use your screen?") },
        text = {
            Text(HandsPrefs.DISCLOSURE.replace("{name}", name) +
                "\n\nNext, Android's Accessibility settings open: choose Installed apps → Hands mode and turn it on. If Android says it's a " +
                "restricted setting, open this app's info page, tap ⋮ → Allow restricted settings, and try again.")
        },
        confirmButton = { TextButton(onClick = {
            hands.consented = true; handsAgreed = true; handsDisclose = false; open(Settings.ACTION_ACCESSIBILITY_SETTINGS)
        }) { Text("I agree") } },
        dismissButton = { TextButton(onClick = {
            hands.consented = false; handsAgreed = false; handsDisclose = false
        }) { Text(if (handsAgreed) "Turn off" else "Not now") } },
    )
    if (smsDisclose) AlertDialog(
        onDismissRequest = { smsDisclose = false },
        title = { Text("Let $name read SMS and calls?") },
        text = { Text(HandsPrefs.SMS_DISCLOSURE.replace("{name}", name)) },
        confirmButton = { TextButton(onClick = {
            hands.smsConsented = true; smsAgreed = true; smsDisclose = false
            if (!smsOk) several.launch(smsPerms)
        }) { Text("I agree") } },
        dismissButton = { TextButton(onClick = {
            hands.smsConsented = false; smsAgreed = false; smsDisclose = false
        }) { Text(if (smsAgreed) "Turn off" else "Not now") } },
    )
    if (handsPicking) AppPicker(handsApps, title = "Apps it may drive",
        exclude = remember { PlatformTools.launchableApps(ctx).map { it.second }.filter { Hands.neverTouch(it) != null }.toSet() },
        onDone = { picked -> hands.allowed = picked; handsApps = picked; handsPicking = false },
        onCancel = { handsPicking = false })
}

/** Whether Android has the full build's hands-mode accessibility service turned on. */
private fun handsServiceOn(ctx: android.content.Context): Boolean {
    val on = Settings.Secure.getString(ctx.contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES).orEmpty()
    return on.split(':').any { it.startsWith(ctx.packageName + "/") && it.endsWith("hands.HandsService") }
}

private fun appNames(ctx: android.content.Context, pkgs: Set<String>): String {
    val pm = ctx.packageManager
    val names = pkgs.map { p -> runCatching { pm.getApplicationLabel(pm.getApplicationInfo(p, 0)).toString() }.getOrDefault(p) }.sorted()
    return if (names.size <= 4) names.joinToString() else names.take(3).joinToString() + " and ${names.size - 3} more"
}

/** Choose the apps whose notifications the agent may read (or, in hands mode, may drive). */
@Composable
private fun AppPicker(initial: Set<String>, onDone: (Set<String>) -> Unit, onCancel: () -> Unit,
                      title: String = "Apps it may read", exclude: Set<String> = emptySet()) {
    val ctx = LocalContext.current
    val apps = remember { PlatformTools.launchableApps(ctx).filter { it.second != ctx.packageName && it.second !in exclude } }
    var chosen by remember { mutableStateOf(initial) }
    var query by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onCancel,
        title = { Text(title) },
        text = {
            Column {
                OutlinedTextField(query, { query = it }, singleLine = true, placeholder = { Text("Search apps") }, modifier = Modifier.fillMaxWidth())
                LazyColumn(Modifier.heightIn(max = 420.dp)) {
                    items(apps.filter { query.isBlank() || it.first.contains(query, ignoreCase = true) }, key = { it.second }) { (label, pkg) ->
                        ListRow(label, null, leading = {
                            Checkbox(pkg in chosen, onCheckedChange = { c -> chosen = if (c) chosen + pkg else chosen - pkg })
                        }, onClick = { chosen = if (pkg in chosen) chosen - pkg else chosen + pkg })
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = { onDone(chosen) }) { Text("Save (${chosen.size})") } },
        dismissButton = { TextButton(onClick = onCancel) { Text("Cancel") } },
    )
}

@Composable
private fun AccessRow(title: String, sub: String, icon: androidx.compose.ui.graphics.vector.ImageVector, granted: Boolean, onAllow: () -> Unit) {
    ListRow(title, sub, icon,
        trailing = {
            if (granted) Icon(T.CircleCheck, "Allowed", tint = MaterialTheme.colorScheme.primary)
            else com.namma.agent.ui.components.PillButton("Allow", outlined = false, onClick = onAllow)
        },
        onClick = if (granted) null else onAllow)
}
