package com.namma.agent.ui.screens

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.namma.agent.LocalApp
import com.namma.agent.assist.QuickSurfaces
import com.namma.agent.ui.Nav
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.launch
import com.namma.agent.ui.components.ListRow
import com.namma.agent.ui.components.RowGroup
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.components.T
import com.namma.agent.ui.theme.NammaTheme
import com.namma.agent.voice.WakeOptions
import com.namma.agent.voice.WakePrefs
import com.namma.agent.voice.WakeWordService
import com.namma.agent.voice.cleanSsid
import com.namma.agent.voice.wakePhrase

/**
 * Phase 19.4/19.5: Settings → Assistant. Make the app the phone's default digital
 * assistant, and add the quicker ways in: the Quick Settings tile, the home-screen
 * widget, a floating bubble, and the share sheet.
 */
@Composable
internal fun AssistantSettings(nav: Nav) {
    val ctx = LocalContext.current
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val name = app.assistantName
    var isDefault by remember { mutableStateOf(QuickSurfaces.isDefaultAssistant(ctx)) }
    var note by remember { mutableStateOf<String?>(null) }

    // Back from Android's settings: read the role again.
    val owner = androidx.compose.ui.platform.LocalLifecycleOwner.current
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e -> if (e == Lifecycle.Event.ON_RESUME) isDefault = QuickSurfaces.isDefaultAssistant(ctx) }
        owner.lifecycle.addObserver(obs)
        onDispose { owner.lifecycle.removeObserver(obs) }
    }
    val openSettings = {
        runCatching { ctx.startActivity(QuickSurfaces.assistantSettings()) }
            .onFailure { note = "Open Android Settings, Apps, Default apps, Digital assistant app, and pick this app." }
    }
    val role = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { res ->
        isDefault = QuickSurfaces.isDefaultAssistant(ctx)
        // Many phones don't offer the assistant role as a prompt: use Android's own page.
        if (res.resultCode != Activity.RESULT_OK && !isDefault) openSettings()
    }
    val notify = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        note = if (ok && QuickSurfaces.showBubble(ctx, name)) "The bubble is on your screen. Drag it to the bottom to remove it."
               else "Allow notifications for this app to use the bubble."
    }

    val scope = rememberCoroutineScope()
    val listens by app.store.askListens.collectAsState(initial = true)
    var micOk by remember { mutableStateOf(ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) }
    val mic = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        micOk = ok
        if (!ok) note = "Without the microphone, Quick Ask opens with the keyboard instead."
    }

    SubScreen("Assistant", nav) {
        LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
            item {
                Hint("Long-press the home button (or swipe up from a bottom corner) to ask $name over any app. " +
                    "It sees what's on your screen only when you tap Use screen; apps that protect their screen are never shared.")
            }
            item {
                RowGroup {
                    ListRow("Default assistant",
                        if (isDefault) "$name answers when you long-press home" else "Not set. Android's own assistant answers now",
                        T.Sparkles,
                        trailing = {
                            if (isDefault) Icon(T.CircleCheck, "Set", tint = MaterialTheme.colorScheme.primary)
                            else TextButton(onClick = {
                                val req = QuickSurfaces.roleRequest(ctx)
                                if (req != null) role.launch(req) else openSettings()
                            }) { Text("Make default") }
                        },
                        onClick = { openSettings() }, onClickLabel = "Open Android's assistant settings")
                }
            }
            item { SectionLabel("Quick Ask") }
            item {
                RowGroup {
                    ToggleRow("Start listening when it opens", listens,
                        if (listens && !micOk) "Needs the microphone: tap to allow" else "Speak right away; tap the text box to type instead. Share always opens with the keyboard.") { v ->
                        scope.launch { app.store.setAskListens(v) }
                        if (v && !micOk) mic.launch(Manifest.permission.RECORD_AUDIO)
                    }
                    if (listens && !micOk) {
                        HorizontalDivider(Modifier.padding(start = 20.dp), color = t.borderSoft)
                        ListRow("Allow the microphone", "So Quick Ask can listen as it opens", T.Microphone,
                            onClick = { mic.launch(Manifest.permission.RECORD_AUDIO) })
                    }
                }
            }
            item { SectionLabel("Wake word") }
            item { WakeWordRows(name, isDefault, micOk, onNeedMic = { mic.launch(Manifest.permission.RECORD_AUDIO) }) }
            item { SectionLabel("Quicker ways in") }
            item {
                RowGroup {
                    ListRow("Quick Settings tile", "Swipe down, tap Quick Ask", T.LayoutGrid, onClick = {
                        val asked = QuickSurfaces.requestTile(ctx) { added -> note = if (added) "Quick Ask is in your Quick Settings." else null }
                        if (!asked) note = "Swipe down twice, tap the pencil, and drag Quick Ask into your tiles."
                    })
                    HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                    ListRow("Home-screen widget", "An ask box and a mic on your home screen", T.DeviceMobile, onClick = {
                        note = if (QuickSurfaces.requestWidget(ctx)) null
                               else "Long-press your home screen, tap Widgets, and add Quick Ask."
                    })
                    if (QuickSurfaces.bubblesSupported) {
                        HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                        ListRow("Floating bubble", "A bubble that opens Quick Ask over any app", T.MessageCircle, onClick = {
                            val needs = Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(ctx,
                                Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
                            if (needs) notify.launch(Manifest.permission.POST_NOTIFICATIONS)
                            else note = if (QuickSurfaces.showBubble(ctx, name)) "The bubble is on your screen. Drag it to the bottom to remove it."
                                        else "Bubbles are off for this app. Turn them on in its notification settings."
                        })
                    }
                    HorizontalDivider(Modifier.padding(start = 66.dp), color = t.borderSoft)
                    ListRow("Share to $name", "In any app, tap Share and pick Ask Namma Agent: text, links, images and PDFs", T.Share)
                }
            }
            note?.let { msg ->
                item {
                    Text(msg, style = MaterialTheme.typography.bodyMedium, color = t.fgMuted,
                        modifier = Modifier.padding(horizontal = 20.dp, vertical = 12.dp).semantics { liveRegion = LiveRegionMode.Polite })
                }
            }
        }
    }
}

/**
 * Phase 22.2: "Hey <name>". The switch starts a microphone service from this screen
 * (Android allows that only from a visible screen) with a notification while it runs;
 * the conditions pause it without stopping it.
 */
@Composable
private fun WakeWordRows(name: String, isDefault: Boolean, micOk: Boolean, onNeedMic: () -> Unit) {
    val ctx = LocalContext.current
    val t = NammaTheme.tokens
    val model = remember(name) { WakeWordService.resolve(ctx, name) }
    val own = wakePhrase(name)
    val phrase = model?.second ?: own
    val stand = if (model != null && model.second != own) " There's no model for “$own” yet, so it listens for “$phrase”." else ""
    var on by remember { mutableStateOf(WakePrefs.enabled(ctx)) }
    var opts by remember { mutableStateOf(WakePrefs.options(ctx)) }
    val state by WakeWordService.state.collectAsState()
    fun save(o: WakeOptions) { opts = o; WakePrefs.setOptions(ctx, o) }
    val notify = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { _ ->
        WakeWordService.start(ctx); on = true
    }
    val loc = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) currentSsid(ctx)?.let { save(opts.copy(onlyHomeWifi = true, homeSsid = it)) }
    }
    val status = when {
        model == null -> "No wake-word model for “$own” yet."
        !on -> "Off. When on, a notification shows while it listens; audio is never saved.$stand"
        state.first == "listening" -> "Listening. Say “$phrase” to open the assistant by voice.$stand"
        state.second.isNotBlank() -> state.second
        else -> "Starting…"
    }
    androidx.compose.foundation.layout.Column {
    RowGroup {
        ToggleRow("Listen for “$phrase”", on, status) { v ->
            if (v) {
                if (model == null) return@ToggleRow
                if (!micOk) { onNeedMic(); return@ToggleRow }
                val needsNote = Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(ctx,
                    Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
                if (needsNote) notify.launch(Manifest.permission.POST_NOTIFICATIONS)
                else { WakeWordService.start(ctx); on = true }
            } else { WakeWordService.stop(ctx); on = false }
        }
        HorizontalDivider(Modifier.padding(start = 20.dp), color = t.borderSoft)
        ToggleRow("Only while charging", opts.onlyCharging) { save(opts.copy(onlyCharging = it)) }
        HorizontalDivider(Modifier.padding(start = 20.dp), color = t.borderSoft)
        ToggleRow("Only on home Wi-Fi", opts.onlyHomeWifi,
            if (opts.homeSsid.isBlank()) "Uses the Wi-Fi you're on now as home (needs location access to read its name)"
            else "Home Wi-Fi: ${opts.homeSsid}") { v ->
            if (!v) save(opts.copy(onlyHomeWifi = false))
            else if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED) {
                val ssid = currentSsid(ctx)
                save(opts.copy(onlyHomeWifi = ssid != null, homeSsid = ssid ?: opts.homeSsid))
            } else loc.launch(Manifest.permission.ACCESS_FINE_LOCATION)
        }
        HorizontalDivider(Modifier.padding(start = 20.dp), color = t.borderSoft)
        ToggleRow("Pause when the battery is low", opts.pauseLowBattery,
            "Below ${opts.lowBatteryPercent}% and not charging") { save(opts.copy(pauseLowBattery = it)) }
    }
    if (on && !isDefault) {
        Text("To open over any app by voice, make $name the default assistant above. Otherwise a “Tap to talk” notification appears.",
            style = MaterialTheme.typography.bodySmall, color = t.fgMuted, modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
    }
    }
}

@Suppress("DEPRECATION")
private fun currentSsid(ctx: android.content.Context): String? = runCatching {
    cleanSsid((ctx.applicationContext.getSystemService(android.content.Context.WIFI_SERVICE) as android.net.wifi.WifiManager).connectionInfo?.ssid)
}.getOrNull()
