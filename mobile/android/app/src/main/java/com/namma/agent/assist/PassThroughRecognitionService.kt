package com.namma.agent.assist

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognitionService
import android.speech.SpeechRecognizer

/**
 * Android requires a default assistant to name a speech recogniser, and choosing an
 * assistant also makes that recogniser the phone's voice input. So that picking
 * this app never breaks dictation elsewhere, this one passes every request to the
 * recogniser that was there before (Google's on most phones).
 */
class PassThroughRecognitionService : RecognitionService() {
    private var inner: SpeechRecognizer? = null

    override fun onStartListening(intent: Intent, callback: Callback) {
        val target = otherRecognizer(this)
        if (target == null) { runCatching { callback.error(SpeechRecognizer.ERROR_CLIENT) }; return }
        inner?.destroy()
        val r = SpeechRecognizer.createSpeechRecognizer(this, target).also { inner = it }
        r.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) { runCatching { callback.readyForSpeech(params ?: Bundle()) } }
            override fun onBeginningOfSpeech() { runCatching { callback.beginningOfSpeech() } }
            override fun onRmsChanged(rmsdB: Float) { runCatching { callback.rmsChanged(rmsdB) } }
            override fun onBufferReceived(buffer: ByteArray?) { buffer?.let { runCatching { callback.bufferReceived(it) } } }
            override fun onEndOfSpeech() { runCatching { callback.endOfSpeech() } }
            override fun onError(error: Int) { runCatching { callback.error(error) } }
            override fun onResults(results: Bundle?) { runCatching { callback.results(results ?: Bundle()) } }
            override fun onPartialResults(partialResults: Bundle?) { runCatching { callback.partialResults(partialResults ?: Bundle()) } }
            override fun onEvent(eventType: Int, params: Bundle?) {}
        })
        r.startListening(intent)
    }

    override fun onStopListening(callback: Callback) { inner?.stopListening() }
    override fun onCancel(callback: Callback) { inner?.cancel() }
    override fun onDestroy() { inner?.destroy(); inner = null; super.onDestroy() }

    companion object {
        /** The first installed recogniser that isn't this one (Google's first when present). */
        fun otherRecognizer(ctx: Context): ComponentName? {
            val found = ctx.packageManager.queryIntentServices(Intent(SERVICE_INTERFACE), 0)
                .map { ComponentName(it.serviceInfo.packageName, it.serviceInfo.name) }
                .filter { it.packageName != ctx.packageName }
            return pickRecognizer(found.map { it.flattenToString() })?.let { ComponentName.unflattenFromString(it) }
        }

        fun pickRecognizer(components: List<String>): String? =
            components.firstOrNull { it.startsWith("com.google.android.googlequicksearchbox/") }
                ?: components.firstOrNull { it.startsWith("com.google.android.tts/") }
                ?: components.firstOrNull()
    }
}
