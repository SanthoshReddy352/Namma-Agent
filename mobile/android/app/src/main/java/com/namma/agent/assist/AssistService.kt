package com.namma.agent.assist

import android.app.assist.AssistContent
import android.app.assist.AssistStructure
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.os.Bundle
import android.service.voice.VoiceInteractionService
import android.service.voice.VoiceInteractionSession
import android.service.voice.VoiceInteractionSessionService
import android.view.View
import android.view.WindowManager
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.ViewCompositionStrategy
import androidx.core.view.WindowCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.ViewModelStoreOwner
import androidx.lifecycle.setViewTreeLifecycleOwner
import androidx.lifecycle.setViewTreeViewModelStoreOwner
import androidx.savedstate.SavedStateRegistry
import androidx.savedstate.SavedStateRegistryController
import androidx.savedstate.SavedStateRegistryOwner
import androidx.savedstate.setViewTreeSavedStateRegistryOwner
import com.namma.agent.LocalApp
import com.namma.agent.MainActivity
import com.namma.agent.NammaApplication
import com.namma.agent.ui.chat.SpeechInput
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.flow.MutableStateFlow

/**
 * Phase 19.4: the app as Android's default digital assistant (long-press home, the
 * assist gesture, or "Hey Google"-style hardware keys). The system binds this
 * service; each invocation opens a [NammaAssistSession].
 */
class NammaAssistService : VoiceInteractionService() {
    // Phase 22.2: the wake word opens a session through the running assistant service,
    // which Android allows from the background (a plain activity start isn't).
    override fun onReady() { super.onReady(); current = this }
    override fun onShutdown() { if (current === this) current = null; super.onShutdown() }

    companion object {
        @Volatile var current: NammaAssistService? = null
            private set
        const val EXTRA_WAKE = "wake"
    }
}

class NammaAssistSessionService : VoiceInteractionSessionService() {
    override fun onNewSession(args: Bundle?): VoiceInteractionSession = NammaAssistSession(this)
}

/**
 * The half-sheet over whatever app the user was in. The screen (its text, and a
 * screenshot when Android's assist settings allow it) arrives here; it stays in
 * memory and is sent only if the user taps "Use screen". Apps that set
 * FLAG_SECURE give no screenshot and no text, and the sheet says so.
 */
class NammaAssistSession(context: Context) : VoiceInteractionSession(context),
    LifecycleOwner, SavedStateRegistryOwner, ViewModelStoreOwner {

    private val lifecycleRegistry = LifecycleRegistry(this)
    private val savedState = SavedStateRegistryController.create(this)
    private val store = ViewModelStore()
    override val lifecycle: Lifecycle get() = lifecycleRegistry
    override val savedStateRegistry: SavedStateRegistry get() = savedState.savedStateRegistry
    override val viewModelStore: ViewModelStore get() = store

    private val screen = MutableStateFlow<ScreenContext?>(null)
    private var screenText: String = ""
    private var screenApp: String? = null
    private var screenshot: Bitmap? = null
    private var wantedScreenshot = false
    private var controller: AskController? = null
    private var speech: SpeechInput? = null

    override fun onCreate() {
        super.onCreate()
        savedState.performRestore(null)
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_CREATE)
        window?.window?.let { w ->
            w.setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
            keyboardOnlyThroughCompose(w)
            w.decorView.setViewTreeLifecycleOwner(this)
            w.decorView.setViewTreeSavedStateRegistryOwner(this)
            w.decorView.setViewTreeViewModelStoreOwner(this)
        }
    }

    override fun onCreateContentView(): View {
        val app = (context.applicationContext as NammaApplication).state
        return ComposeView(context).apply {
            setViewTreeLifecycleOwner(this@NammaAssistSession)
            setViewTreeSavedStateRegistryOwner(this@NammaAssistSession)
            setViewTreeViewModelStoreOwner(this@NammaAssistSession)
            setViewCompositionStrategy(ViewCompositionStrategy.DisposeOnLifecycleDestroyed(this@NammaAssistSession))
            setContent {
                val c = controller ?: return@setContent
                val theme by app.store.theme.collectAsState(initial = "dynamic")
                val dark by app.store.dark.collectAsState(initial = "system")
                val st by c.state.collectAsState()
                val online by c.online.collectAsState()
                val onDevice by c.onDevice.collectAsState()
                val scr by screen.collectAsState()
                val listen by app.store.askListens.collectAsState(initial = null)
                val woke by wake.collectAsState()
                val autoListen = (listen ?: return@setContent) || woke
                val shown by shows.collectAsState()
                val pan by panned.collectAsState()
                CompositionLocalProvider(LocalApp provides app) {
                    NammaTheme(theme, dark) {
                        key(shown) { AskSheet(
                            AskSheetModel(app.assistantName, st, online, onDevice, scr?.access ?: ScreenAccess.None,
                                scr?.app, c.openableInApp, listenOnOpen = autoListen, liftForKeyboard = !pan),
                            speech,
                            onAsk = { q, use -> c.ask(q, if (use) screen.value else null) },
                            onOpenInApp = { sid -> openInApp(sid) },
                            onStop = { c.stop() },
                            onNew = { c.reset() },
                            onDismiss = { hide() },
                        ) }
                    }
                }
            }
        }
    }

    /**
     * Compose places the sheet above the keyboard (imePadding). If Android also resized
     * or panned the window for the keyboard, the sheet moved up twice and sat at the top
     * of the screen (BUG-33) — so the window ignores the keyboard and only Compose moves.
     * Android sets the assistant window back to "pan" as it shows it (seen on HyperOS /
     * Android 16), so this runs again after showing, and if pan still wins the sheet
     * stops lifting itself ([panned]) and the pan alone places it.
     */
    private fun keyboardOnlyThroughCompose(w: android.view.Window) {
        WindowCompat.setDecorFitsSystemWindows(w, false)
        w.setSoftInputMode(if (android.os.Build.VERSION.SDK_INT >= 30) WindowManager.LayoutParams.SOFT_INPUT_ADJUST_NOTHING
                           else WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        w.decorView.post { panned.value = isPan(w.attributes.softInputMode); android.util.Log.d("NammaAssist", "softInputMode=${w.attributes.softInputMode} pan=${panned.value}") }
    }

    private val panned = MutableStateFlow(false)

    /** Each long-press is a fresh sheet: last answer cleared (unless still running), mic started again. */
    private val shows = MutableStateFlow(0)
    /** Opened by "Hey <name>" (Phase 22.2): always start listening, whatever the setting. */
    private val wake = MutableStateFlow(false)

    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
        wake.value = args?.getBoolean(NammaAssistService.EXTRA_WAKE) == true
        window?.window?.let { w -> keyboardOnlyThroughCompose(w); w.decorView.post { keyboardOnlyThroughCompose(w) } }
        controller?.let { if (!it.state.value.busy) it.reset() }
        shows.value++
        wantedScreenshot = showFlags and SHOW_WITH_SCREENSHOT != 0
        val app = (context.applicationContext as NammaApplication).state
        if (controller == null) controller = AskController(app).also { it.open() }
        if (speech == null) speech = SpeechInput(context)
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_START)
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_RESUME)
    }

    @Deprecated("Deprecated in Java")
    @Suppress("DEPRECATION")
    override fun onHandleAssist(data: Bundle?, structure: AssistStructure?, content: AssistContent?) {
        screenApp = structure?.activityComponent?.let { appLabel(it) }
        screenText = structure?.let { s ->
            screenText((0 until s.windowNodeCount).map { toNode(s.getWindowNodeAt(it).rootViewNode, 0) })
        }.orEmpty()
        publish()
    }

    override fun onHandleScreenshot(screenshot: Bitmap?) {
        this.screenshot = screenshot
        publish()
    }

    private fun publish() {
        val protected = wantedScreenshot && screenshot == null && screenText.isBlank()
        screen.value = ScreenContext(screenApp, screenText, screenshot, protected)
    }

    private fun toNode(v: AssistStructure.ViewNode, depth: Int): ScreenNode {
        val kids = if (depth > 60) emptyList() else (0 until v.childCount).map { toNode(v.getChildAt(it), depth + 1) }
        val own = v.text?.toString() ?: v.contentDescription?.toString()
        return ScreenNode(own, kids)
    }

    private fun appLabel(cn: ComponentName): String? = runCatching {
        val pm = context.packageManager
        pm.getApplicationLabel(pm.getApplicationInfo(cn.packageName, 0)).toString()
    }.getOrNull()

    private fun openInApp(sessionId: String) {
        val i = Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            .putExtra(MainActivity.EXTRA_SESSION, sessionId)
        runCatching { context.startActivity(i) }
        hide()
    }

    override fun onHide() {
        super.onHide()
        // What was on screen goes when the sheet does.
        screen.value = null; screenText = ""; screenApp = null; screenshot = null
        speech?.cancel()   // what was half-said goes with the sheet
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_PAUSE)
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_STOP)
    }

    override fun onDestroy() {
        super.onDestroy()
        controller?.close(); controller = null
        speech?.release(); speech = null
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_DESTROY)
        store.clear()
    }
}
