package com.namma.agent.voice

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.google.android.gms.tasks.Tasks
import com.google.android.gms.tflite.java.TfLite
import org.tensorflow.lite.InterpreterApi
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** Debug only: loads the wake word's two TFLite models every way we might, logging each result. */
class WakeProbeReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val c = context.applicationContext
        val done = goAsync()
        Thread {
            try { probe(c) } catch (e: Throwable) { Log.w(TAG, "probe failed: $e") } finally { done.finish() }
        }.start()
    }

    private fun probe(c: Context) {
        Tasks.await(TfLite.initialize(c))
        Log.i(TAG, "runtime ready")
        fun model(name: String): ByteBuffer {
            val bytes = c.assets.open("wakeword/$name").use { it.readBytes() }
            return ByteBuffer.allocateDirect(bytes.size).order(ByteOrder.nativeOrder()).put(bytes).also { it.rewind() }
        }
        val tries = mapOf(
            "melspectrogram.tflite" to listOf(null, intArrayOf(1, RAW_KEEP), intArrayOf(1, 1280), intArrayOf(1, 16000)),
            "embedding_model.tflite" to listOf(null, intArrayOf(1, MEL_WINDOW, 32, 1)),
        )
        for ((name, shapes) in tries) for (xnn in listOf(true, false)) for (shape in shapes) {
            val opts = InterpreterApi.Options().setRuntime(InterpreterApi.Options.TfLiteRuntime.FROM_SYSTEM_ONLY).setUseXNNPACK(xnn)
            val it = try { InterpreterApi.create(model(name), opts) } catch (e: Exception) { Log.w(TAG, "$name create: $e"); continue }
            val tag = "$name xnn=$xnn resize=${shape?.contentToString() ?: "none"}"
            try {
                val inT = it.getInputTensor(0)
                Log.i(TAG, "$tag in=${inT.shape().contentToString()} sig=${inT.shapeSignature().contentToString()} " +
                    "type=${inT.dataType()} inputs=${it.inputTensorCount} outputs=${it.outputTensorCount}")
                if (shape != null) it.resizeInput(0, shape)
                it.allocateTensors()
                Log.i(TAG, "$tag OK out=${it.getOutputTensor(0).shape().contentToString()}")
            } catch (e: Exception) {
                Log.w(TAG, "$tag FAILED: ${e.message?.replace('\n', ' ')}")
            } finally { it.close() }
        }
        // Parity with the desktop (namma_agent/core/wakeword.py on ONNX): the real loader on a test tone.
        val f = TfliteWakeFeatures.load(c)
        val tone = FloatArray(RAW_KEEP) { (8000 * kotlin.math.sin(2 * Math.PI * 440 * it / 16000.0)).toFloat() }
        val mel = f.melspec(tone)
        Log.i(TAG, "parity mel frames=${mel.size} f0=${mel[0].take(4).joinToString { "%.4f".format(it) }} sum=${"%.4f".format(mel.sumOf { r -> r.sum().toDouble() })}")
        val emb = f.embed(Array(MEL_WINDOW) { mel[it % mel.size] })
        Log.i(TAG, "parity emb ${emb.take(4).joinToString { "%.4f".format(it) }} sum=${"%.4f".format(emb.sum())}")
        f.close()
        Log.i(TAG, "probe done")
    }

    private companion object { const val TAG = "NammaWakeProbe" }
}
