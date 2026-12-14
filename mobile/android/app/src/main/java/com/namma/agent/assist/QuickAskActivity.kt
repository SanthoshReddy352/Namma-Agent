package com.namma.agent.assist

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.OpenableColumns
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.lifecycle.lifecycleScope
import com.namma.agent.LocalApp
import com.namma.agent.MainActivity
import com.namma.agent.NammaApplication
import com.namma.agent.ui.chat.rememberSpeechInput
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Phase 19.5: the ask sheet on its own, for the Quick Settings tile, the home-screen
 * widget, the bubble and the share sheet ("Share → Namma Agent"). No screen context
 * here: that comes only through the assistant gesture.
 */
class QuickAskActivity : ComponentActivity() {
    private lateinit var controller: AskController
    private val shared = mutableStateOf<Shared?>(null)
    private val sharedText = mutableStateOf("")
    private val listenNow = mutableStateOf(false)

    data class Shared(val uri: Uri, val name: String, val mime: String)

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        val app = (application as NammaApplication).state
        controller = AskController(app).also { it.open() }
        readIntent(intent)
        setContent {
            val theme by app.store.theme.collectAsState(initial = "dynamic")
            val dark by app.store.dark.collectAsState(initial = "system")
            val st by controller.state.collectAsState()
            val online by controller.online.collectAsState()
            val onDevice by controller.onDevice.collectAsState()
            val speech = rememberSpeechInput()
            val listen by app.store.askListens.collectAsState(initial = null)
            val autoListen = listen ?: return@setContent
            val file = shared.value
            LaunchedEffect(listenNow.value) {
                if (listenNow.value && speech.available && speech.hasPermission()) {
                    listenNow.value = false
                    speech.start { said, final -> if (final) controller.ask(said, null) }
                }
            }
            CompositionLocalProvider(LocalApp provides app) {
                NammaTheme(theme, dark) {
                    AskSheet(
                        AskSheetModel(app.assistantName, st, online, onDevice, ScreenAccess.None, null,
                            controller.openableInApp, initialText = sharedText.value, attachment = file?.name,
                            listenOnOpen = autoListen),
                        speech,
                        onAsk = { q, _ -> if (file != null) sendFile(file, q) else controller.ask(q, null) },
                        onOpenInApp = { sid ->
                            startActivity(Intent(this, MainActivity::class.java)
                                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
                                .putExtra(MainActivity.EXTRA_SESSION, sid))
                            finish()
                        },
                        onStop = { controller.stop() },
                        onNew = { controller.reset() },
                        onDismiss = { finish() },
                    )
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        readIntent(intent)
    }

    private fun readIntent(i: Intent?) {
        i ?: return
        if (i.getBooleanExtra(EXTRA_VOICE, false)) listenNow.value = true
        if (i.action != Intent.ACTION_SEND) return
        val text = listOfNotNull(i.getStringExtra(Intent.EXTRA_SUBJECT), i.getStringExtra(Intent.EXTRA_TEXT))
            .filter { it.isNotBlank() }.joinToString("\n")
        val uri: Uri? = if (Build.VERSION.SDK_INT >= 33) i.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
                        else @Suppress("DEPRECATION") i.getParcelableExtra(Intent.EXTRA_STREAM)
        if (uri != null) {
            var name = "shared"
            runCatching {
                contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
                    if (c.moveToFirst()) name = c.getString(0) ?: name
                }
            }
            shared.value = Shared(uri, name, contentResolver.getType(uri) ?: i.type ?: "application/octet-stream")
            sharedText.value = ""
        } else if (text.isNotBlank()) {
            sharedText.value = sharedTextPrompt(text)
        }
    }

    private fun sendFile(f: Shared, question: String) {
        lifecycleScope.launch {
            val bytes = withContext(Dispatchers.IO) {
                runCatching { contentResolver.openInputStream(f.uri)?.use { it.readBytes() } }.getOrNull()
            }
            if (bytes == null || bytes.isEmpty()) {
                controller.ask("(I tried to share ${f.name}, but it couldn't be read.) $question", null)
            } else {
                controller.askAboutFile(question, f.name, f.mime, bytes)
            }
            shared.value = null
        }
    }

    override fun onDestroy() {
        controller.close()
        super.onDestroy()
    }

    companion object {
        const val EXTRA_VOICE = "voice"
    }
}

/** Shared text becomes the start of the question; the user adds what they want done. */
fun sharedTextPrompt(text: String): String {
    val clean = text.trim().take(4000)
    return if (clean.startsWith("http://") || clean.startsWith("https://")) "$clean\n\n" else "\"$clean\"\n\n"
}
