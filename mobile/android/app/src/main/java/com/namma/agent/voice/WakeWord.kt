package com.namma.agent.voice

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.float
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.math.exp
import kotlin.math.max

/**
 * Phase 22.2: the "Hey <name>" wake word on the phone, the same model as the desktop.
 *
 * Audio (16 kHz mono) goes through openWakeWord's frozen melspectrogram and embedding
 * models (TFLite through Google Play services, [TfliteWakeFeatures]); the last 16
 * embeddings (1.28 s) go through a small network trained by scripts/train_wakeword.py
 * and shipped as JSON in assets/wakeword/. This file is the pure part (no Android), so
 * it is tested on the JVM against the Python implementation's numbers.
 */
const val WAKE_RATE = 16000
const val WAKE_CHUNK = 1280            // 80 ms: one embedding per chunk
const val MEL_WINDOW = 76
const val MEL_STEP = 8
const val EMB_WINDOW = 16
const val EMB_DIM = 96
const val RAW_KEEP = WAKE_CHUNK + 480  // the mel model's context for each new chunk

fun wakePhrase(name: String): String {
    val clean = name.replace(Regex("[^\\p{L}\\p{N}\\s'_-]"), " ").replace(Regex("\\s+"), " ").trim()
    return if (clean.isEmpty()) "Hey Namma" else "Hey $clean"
}

fun wakeSlug(phrase: String): String =
    phrase.lowercase().replace(Regex("[^a-z0-9]+"), "_").trim('_').ifEmpty { "wake" }

/**
 * Which shipped model to use, as (slug, phrase): the assistant's own phrase when a model was
 * trained for it, else the only model the app ships (a phone with no server link calls the
 * assistant "Assistant", and "Hey Assistant" has no model), else none. [shipped] maps slug
 * to the phrase written in that model.
 */
fun pickWakeModel(name: String, shipped: Map<String, String>): Pair<String, String>? {
    val own = wakePhrase(name)
    val slug = wakeSlug(own)
    if (slug in shipped) return slug to own
    return shipped.entries.singleOrNull()?.let { it.key to it.value }
}

/** The "phrase" field near the start of a model file, without parsing its 1.5 MB of weights. */
fun wakeModelPhrase(head: String): String? =
    Regex("\"phrase\"\\s*:\\s*\"([^\"]*)\"").find(head)?.groupValues?.get(1)

/** The trained head: dense ReLU layers, then one sigmoid output. */
class WakeHead(val layers: List<Pair<Array<FloatArray>, FloatArray>>, val threshold: Float, val phrase: String,
               val falseAcceptsPer10h: Double?) {

    /** One window of [EMB_WINDOW]×[EMB_DIM] embeddings, row-major → probability. */
    fun score(window: FloatArray): Float {
        var x = window
        layers.forEachIndexed { i, (w, b) ->
            val out = b.copyOf()
            for (r in x.indices) {
                val xv = x[r]
                if (xv == 0f) continue
                val row = w[r]
                for (c in out.indices) out[c] += xv * row[c]
            }
            if (i < layers.size - 1) for (c in out.indices) out[c] = max(0f, out[c])
            x = out
        }
        val z = x[0].coerceIn(-40f, 40f)
        return (1.0 / (1.0 + exp(-z.toDouble()))).toFloat()
    }

    companion object {
        fun parse(text: String): WakeHead {
            val o = Json.parseToJsonElement(text).jsonObject
            val layers = o["layers"]!!.jsonArray.map { l ->
                val lo = l.jsonObject
                val w = lo["W"]!!.jsonArray.map { row -> row.jsonArray.map { it.jsonPrimitive.float }.toFloatArray() }.toTypedArray()
                val b = lo["b"]!!.jsonArray.map { it.jsonPrimitive.float }.toFloatArray()
                w to b
            }
            val meta = o["meta"] as? JsonObject
            return WakeHead(layers, o["threshold"]!!.jsonPrimitive.float, o["phrase"]!!.jsonPrimitive.content,
                meta?.get("false_accepts_per_10h")?.jsonPrimitive?.content?.toDoubleOrNull())
        }
    }
}

/** The frozen feature models. [melspec] returns frames×32 already scaled (x/10 + 2). */
interface WakeFeatures {
    fun melspec(raw: FloatArray): Array<FloatArray>
    fun embed(mel: Array<FloatArray>): FloatArray
    fun close() {}
}

/**
 * Feed 16 kHz PCM16; true once per detection. Mirrors namma_agent/core/wakeword.py
 * StreamingDetector step for step (same buffers, same warm-up, same refractory), so the
 * thresholds measured in Python hold here. Every buffer is a fixed array in memory.
 */
class WakeDetector(private val head: WakeHead, private val features: WakeFeatures,
                   refractorySeconds: Double = 2.0, patience: Int = 1) {
    private val patience = max(1, patience)
    private val refractory = Math.round(refractorySeconds * WAKE_RATE / WAKE_CHUNK).toInt()
    private val raw = FloatArray(RAW_KEEP)
    private val pending = ShortArray(WAKE_CHUNK)
    private var pendingN = 0
    private val mel = Array(MEL_WINDOW) { FloatArray(32) { 1f } }
    private val emb = Array(EMB_WINDOW) { FloatArray(EMB_DIM) }
    private var filled = 0
    private var above = 0
    private var cool = 0
    var lastScore = 0f
        private set

    fun reset() {
        raw.fill(0f); pending.fill(0); pendingN = 0
        mel.forEach { it.fill(1f) }; emb.forEach { it.fill(0f) }
        filled = 0; above = 0; cool = 0; lastScore = 0f
    }

    fun feed(samples: ShortArray, count: Int = samples.size): Boolean {
        var hit = false
        var i = 0
        while (i < count) {
            val take = minOf(WAKE_CHUNK - pendingN, count - i)
            System.arraycopy(samples, i, pending, pendingN, take)
            pendingN += take; i += take
            if (pendingN == WAKE_CHUNK) {
                hit = step(pending) || hit
                pendingN = 0
            }
        }
        return hit
    }

    private fun step(chunk: ShortArray): Boolean {
        System.arraycopy(raw, WAKE_CHUNK, raw, 0, RAW_KEEP - WAKE_CHUNK)
        for (k in 0 until WAKE_CHUNK) raw[RAW_KEEP - WAKE_CHUNK + k] = chunk[k].toFloat()
        val frames = features.melspec(raw)
        for (k in 0 until MEL_WINDOW - MEL_STEP) System.arraycopy(mel[k + MEL_STEP], 0, mel[k], 0, 32)
        for (k in 0 until MEL_STEP) {
            val src = frames[frames.size - MEL_STEP + k]
            System.arraycopy(src, 0, mel[MEL_WINDOW - MEL_STEP + k], 0, 32)
        }
        val e = features.embed(mel)
        for (k in 0 until EMB_WINDOW - 1) System.arraycopy(emb[k + 1], 0, emb[k], 0, EMB_DIM)
        System.arraycopy(e, 0, emb[EMB_WINDOW - 1], 0, EMB_DIM)
        filled = minOf(filled + 1, EMB_WINDOW)
        if (cool > 0) { cool--; lastScore = 0f; return false }
        if (filled < EMB_WINDOW) return false
        val window = FloatArray(EMB_WINDOW * EMB_DIM)
        for (k in 0 until EMB_WINDOW) System.arraycopy(emb[k], 0, window, k * EMB_DIM, EMB_DIM)
        lastScore = head.score(window)
        above = if (lastScore >= head.threshold) above + 1 else 0
        if (above >= patience) { above = 0; cool = refractory; return true }
        return false
    }
}

/** The owner's conditions for listening (Settings → Assistant → Wake word). */
data class WakeOptions(
    val onlyCharging: Boolean = false,
    val onlyHomeWifi: Boolean = false,
    val homeSsid: String = "",
    val pauseLowBattery: Boolean = true,
    val lowBatteryPercent: Int = 20,
)

/** What the phone is doing now. [wifiSsid] is null when unknown (no Wi-Fi, or no location access). */
data class PhoneNow(val charging: Boolean, val batteryPercent: Int, val wifiSsid: String?)

/** Null when the wake word may listen; otherwise why it is paused, for the notification. */
fun wakePauseReason(o: WakeOptions, now: PhoneNow): String? {
    if (o.onlyCharging && !now.charging) return "Paused: not charging"
    if (o.onlyHomeWifi) {
        if (o.homeSsid.isBlank()) return "Paused: no home Wi-Fi set"
        if (now.wifiSsid == null || cleanSsid(now.wifiSsid) != cleanSsid(o.homeSsid)) return "Paused: not on home Wi-Fi"
    }
    if (o.pauseLowBattery && !now.charging && now.batteryPercent in 0..o.lowBatteryPercent)
        return "Paused: battery at ${now.batteryPercent}%"
    return null
}

/** Android reports SSIDs in quotes, or "<unknown ssid>" without location access. */
fun cleanSsid(s: String?): String? {
    val t = s?.trim()?.removeSurrounding("\"") ?: return null
    return if (t.isEmpty() || t == "<unknown ssid>") null else t
}
