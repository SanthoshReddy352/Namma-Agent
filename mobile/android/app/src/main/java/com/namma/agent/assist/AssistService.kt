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
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.ViewCompositionStrategy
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
class NammaAssistService : VoiceInteractionService()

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
            w.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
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
                CompositionLocalProvider(LocalApp provides app) {
                    NammaTheme(theme, dark) {
                        AskSheet(
                            AskSheetModel(app.assistantName, st, online, onDevice, scr?.access ?: ScreenAccess.None,
                                scr?.app, c.openableInApp),
                            speech,
                            onAsk = { q, use -> c.ask(q, if (use) screen.value else null) },
                            onOpenInApp = { sid -> openInApp(sid) },
                            onStop = { c.stop() },
                            onNew = { c.reset() },
                            onDismiss = { hide() },
                        )
                    }
                }
            }
        }
    }

    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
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
        speech?.stop()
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
