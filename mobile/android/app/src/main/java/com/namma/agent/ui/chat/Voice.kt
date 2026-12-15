package com.namma.agent.ui.chat

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import java.util.Locale

/**
 * On-device speech-to-text with Android's own recogniser (Google's speech
 * services on most phones — free, no API key, works offline where the language
 * pack is installed). Partial results stream into the composer as you speak.
 */
class SpeechInput(private val context: Context) {
    private var recognizerEngine = Engine.Default

    enum class Engine { OnDevice, Default }

    companion object {
        private const val TAG = "NammaVoice"
        private const val PREFS = "namma_voice"
        private const val KEY_ENGINE = "engine"
        /** Language not supported / unavailable, or the engine itself failing: fall back for good. */
        private val ON_DEVICE_GIVE_UP = setOf(12, 13, SpeechRecognizer.ERROR_SERVER, SpeechRecognizer.ERROR_SERVER_DISCONNECTED)

        /**
         * Which recogniser to use. Android's on-device one (Android System Intelligence,
         * API 31+) first when the phone has it: on some phones (seen on a Redmi with
         * Android 16 and en-IN) the default service hears speech but returns no words.
         * [remembered] is "default" once the on-device one failed for this phone.
         */
        fun chooseEngine(sdk: Int, onDeviceAvailable: Boolean, remembered: String): Engine =
            if (sdk >= 31 && onDeviceAvailable && remembered != "default") Engine.OnDevice else Engine.Default
    }
    var listening by mutableStateOf(false)
        private set
    var level by mutableFloatStateOf(0f)          // 0..1 microphone level, for the pulse
        private set
    var error by mutableStateOf<String?>(null)

    private var recognizer: SpeechRecognizer? = null
    /** Bumped by [cancel] so a cancelled session's late callbacks are ignored. */
    private var session = 0
    private var stopRequested = false

    val available: Boolean get() = SpeechRecognizer.isRecognitionAvailable(context)

    fun hasPermission(): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    /** Start listening. [onText] receives the live transcript (partial, then final). */
    fun start(onText: (text: String, final: Boolean) -> Unit) {
        if (listening) return
        error = null
        stopRequested = false
        val mine = ++session
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val engine = chooseEngine(Build.VERSION.SDK_INT,
            Build.VERSION.SDK_INT >= 31 && SpeechRecognizer.isOnDeviceRecognitionAvailable(context),
            prefs.getString(KEY_ENGINE, "").orEmpty())
        val r = recognizer ?: (if (engine == Engine.OnDevice && Build.VERSION.SDK_INT >= 31)
            SpeechRecognizer.createOnDeviceSpeechRecognizer(context) else SpeechRecognizer.createSpeechRecognizer(context))
            .also { recognizer = it; recognizerEngine = engine }
        val usedEngine = recognizerEngine
        Log.i(TAG, "start engine=$usedEngine lang=${Locale.getDefault().toLanguageTag()}")
        r.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) { if (mine == session) listening = true }
            override fun onBeginningOfSpeech() { Log.i(TAG, "speech began") }
            override fun onRmsChanged(rmsdB: Float) { level = ((rmsdB + 2f) / 12f).coerceIn(0f, 1f) }
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() { level = 0f }
            override fun onError(code: Int) {
                Log.i(TAG, "error $code")
                if (mine != session) return
                listening = false; level = 0f
                // Stopping on purpose ends the recogniser with ERROR_CLIENT on some phones; not an error to show.
                if (stopRequested && code == SpeechRecognizer.ERROR_CLIENT) { error = null; return }
                // The on-device engine can't do this language (or failed to start): use the
                // phone's default recogniser from now on.
                if (usedEngine == Engine.OnDevice && code in ON_DEVICE_GIVE_UP) {
                    prefs.edit().putString(KEY_ENGINE, "default").apply()
                    recognizer?.destroy(); recognizer = null
                    error = "Switched to your phone's other speech engine — tap the mic and try again."
                    return
                }
                error = when (code) {
                    SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "Didn't catch that — tap the mic and try again."
                    SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Allow microphone access to dictate."
                    SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> "Speech recognition needs a connection (or an offline language pack)."
                    SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> "The recogniser is busy — try again in a moment."
                    else -> "Voice input stopped (error $code)."
                }
            }
            override fun onResults(results: Bundle?) {
                if (mine != session) return
                listening = false; level = 0f
                val got = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                Log.i(TAG, "results ${got?.size ?: 0}")
                got?.firstOrNull()?.let { onText(it, true) }
            }
            override fun onPartialResults(partial: Bundle?) {
                if (mine != session) return
                partial?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
                    ?.takeIf { it.isNotBlank() }?.let { onText(it, false) }
            }
            override fun onEvent(eventType: Int, params: Bundle?) {}
        })
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault().toLanguageTag())
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            .putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 1800L)
        listening = true
        r.startListening(intent)
    }

    fun stop() {
        stopRequested = true
        recognizer?.stopListening()
        listening = false
        level = 0f
    }

    /** Stop and drop what was heard (the user chose to type instead): no result, no error. */
    fun cancel() {
        session++
        recognizer?.cancel()
        listening = false
        level = 0f
        error = null
    }

    fun release() {
        recognizer?.destroy()
        recognizer = null
        listening = false
    }
}

@Composable
fun rememberSpeechInput(): SpeechInput {
    val ctx = LocalContext.current
    val s = remember { SpeechInput(ctx) }
    DisposableEffect(Unit) { onDispose { s.release() } }
    return s
}
