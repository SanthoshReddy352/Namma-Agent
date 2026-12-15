package com.namma.agent.voice

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.net.wifi.WifiManager
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.google.android.gms.tasks.Tasks
import com.google.android.gms.tflite.java.TfLite
import com.namma.agent.NammaApplication
import com.namma.agent.R
import com.namma.agent.assist.NammaAssistService
import com.namma.agent.assist.QuickAskActivity
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.tensorflow.lite.InterpreterApi
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** The wake word's on/off and conditions; plain SharedPreferences so the service reads them at once. */
object WakePrefs {
    private fun sp(c: Context) = c.getSharedPreferences("wake_word", Context.MODE_PRIVATE)
    fun enabled(c: Context) = sp(c).getBoolean("enabled", false)
    fun setEnabled(c: Context, on: Boolean) = sp(c).edit().putBoolean("enabled", on).apply()
    fun options(c: Context) = sp(c).let {
        WakeOptions(it.getBoolean("charging", false), it.getBoolean("home_wifi", false), it.getString("home_ssid", "") ?: "",
            it.getBoolean("low_battery", true), it.getInt("low_battery_pct", 20))
    }
    fun setOptions(c: Context, o: WakeOptions) = sp(c).edit().putBoolean("charging", o.onlyCharging)
        .putBoolean("home_wifi", o.onlyHomeWifi).putString("home_ssid", o.homeSsid)
        .putBoolean("low_battery", o.pauseLowBattery).putInt("low_battery_pct", o.lowBatteryPercent).apply()
}

/** openWakeWord's melspectrogram and embedding models on TFLite from Google Play services (unbundled). */
class TfliteWakeFeatures private constructor(private val melModel: InterpreterApi, private val embModel: InterpreterApi) : WakeFeatures {
    private val melIn = ByteBuffer.allocateDirect(4 * RAW_KEEP).order(ByteOrder.nativeOrder())
    private val embIn = ByteBuffer.allocateDirect(4 * MEL_WINDOW * 32).order(ByteOrder.nativeOrder())
    private val embOut = ByteBuffer.allocateDirect(4 * EMB_DIM).order(ByteOrder.nativeOrder())
    private val melOut: ByteBuffer

    init {
        melModel.resizeInput(0, intArrayOf(1, RAW_KEEP))
        melModel.allocateTensors()
        melOut = ByteBuffer.allocateDirect(melModel.getOutputTensor(0).numBytes()).order(ByteOrder.nativeOrder())
        embModel.resizeInput(0, intArrayOf(1, MEL_WINDOW, 32, 1))
        embModel.allocateTensors()
    }

    override fun melspec(raw: FloatArray): Array<FloatArray> {
        melIn.clear(); raw.forEach { melIn.putFloat(it) }; melIn.rewind()
        melOut.clear()
        melModel.run(melIn, melOut)
        melOut.rewind()
        val frames = melOut.capacity() / 4 / 32
        return Array(frames) { FloatArray(32) { melOut.float / 10f + 2f } }
    }

    override fun embed(mel: Array<FloatArray>): FloatArray {
        embIn.clear(); mel.forEach { row -> row.forEach { embIn.putFloat(it) } }; embIn.rewind()
        embOut.clear()
        embModel.run(embIn, embOut)
        embOut.rewind()
        return FloatArray(EMB_DIM) { embOut.float }
    }

    override fun close() { melModel.close(); embModel.close() }

    companion object {
        /** Blocking (Play services may download the runtime once); call off the main thread. */
        fun load(c: Context): TfliteWakeFeatures {
            try { Tasks.await(TfLite.initialize(c)) } catch (e: Exception) { throw NoRuntime(e) }
            fun model(name: String): ByteBuffer {
                val bytes = c.assets.open("wakeword/$name").use { it.readBytes() }
                return ByteBuffer.allocateDirect(bytes.size).order(ByteOrder.nativeOrder()).put(bytes).also { it.rewind() }
            }
            fun build(xnnpack: Boolean): TfliteWakeFeatures {
                val opts = InterpreterApi.Options().setRuntime(InterpreterApi.Options.TfLiteRuntime.FROM_SYSTEM_ONLY)
                    .setUseXNNPACK(xnnpack)
                val mel = InterpreterApi.create(model("melspectrogram.tflite"), opts)
                val emb = try { InterpreterApi.create(model("embedding_model.tflite"), opts) } catch (e: Exception) { mel.close(); throw e }
                return try { TfliteWakeFeatures(mel, emb) } catch (e: Exception) { mel.close(); emb.close(); throw e }
            }
            // XNNPack can fail to reshape the mel model to our chunk size ("XNNPack delegate failed
            // to reshape runtime", seen on a Redmi with Play services TFLite): then run without it.
            return try { build(true) } catch (e: Exception) {
                Log.i("NammaWake", "XNNPack unavailable for the wake word, running without: ${e.message}")
                build(false)
            }
        }

        /** Play services couldn't provide the TFLite runtime at all. */
        class NoRuntime(cause: Exception) : Exception(cause.message, cause)
    }
}

/**
 * Phase 22.2: listens for "Hey <name>" as a foreground service of type microphone. It is
 * started only from a visible screen (Settings → Assistant), shows a notification the
 * whole time, and closes the microphone while its conditions say pause (not charging, not
 * on home Wi-Fi, low battery). Audio stays in a fixed buffer in memory and is never saved.
 * A detection opens the assistant sheet in voice mode.
 */
class WakeWordService : Service() {
    @Volatile private var running = false
    private var worker: Thread? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            WakePrefs.setEnabled(this, false)
            stopSelf()
            return START_NOT_STICKY
        }
        val ok = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        if (!ok) { Log.w(TAG, "no microphone permission"); publish("off", "Needs the microphone"); stopSelf(); return START_NOT_STICKY }
        val n = notification(getString(R.string.wake_listening, phrase()))
        try {
            if (Build.VERSION.SDK_INT >= 29) startForeground(NOTE_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
            else startForeground(NOTE_ID, n)
        } catch (e: Exception) {          // started from the background: Android refuses a mic service
            Log.w(TAG, "can't start the wake word now: ${e.message}")
            publish("off", "Open the app to turn the wake word back on")
            stopSelf()
            return START_NOT_STICKY
        }
        if (!running) {
            running = true
            worker = Thread({ loop() }, "wake-word").also { it.start() }
        }
        return START_NOT_STICKY            // a restart from the background couldn't use the mic anyway
    }

    override fun onDestroy() {
        running = false
        worker?.interrupt()
        // Keep why it stopped (no model, no TFLite, no mic) on the Settings row; a plain stop clears it.
        val (s, detail) = _state.value
        if (s == "listening" || s == "paused" || detail.isBlank()) publish("off", "")
        else if (s != "off") publish("off", detail)
        super.onDestroy()
    }

    private fun app() = (applicationContext as NammaApplication).state
    private fun model() = resolve(this, app().assistantName)
    private fun phrase() = model()?.second ?: wakePhrase(app().assistantName)

    @SuppressLint("MissingPermission")
    private fun loop() {
        val slug = model()?.first
        val head = slug?.let { s ->
            runCatching { WakeHead.parse(assets.open("wakeword/$s.json").bufferedReader().use { it.readText() }) }
                .onFailure { Log.w(TAG, "can't read the wake-word model $s: ${it.message}") }.getOrNull()
        }
        if (head == null) {
            Log.w(TAG, "no wake-word model for \"${phrase()}\"")
            publish("no_model", "No wake-word model for “${phrase()}” yet"); stopSelf(); return
        }
        val features = try { TfliteWakeFeatures.load(this) } catch (e: Exception) {
            Log.w(TAG, "TFLite unavailable: ${e.message}")
            publish("unavailable", if (e is TfliteWakeFeatures.Companion.NoRuntime) "Google Play services can't run the wake word on this phone"
                else "The wake word's speech models wouldn't load on this phone")
            stopSelf(); return
        }
        val detector = WakeDetector(head, features)
        val buf = ShortArray(WAKE_CHUNK)
        var rec: AudioRecord? = null
        var lastCheck = 0L
        var reason: String? = "starting"
        try {
            while (running) {
                val now = System.currentTimeMillis()
                if (now - lastCheck > 5000 || rec == null) {
                    lastCheck = now
                    val why = wakePauseReason(WakePrefs.options(this), phoneNow())
                    if (why != reason) {
                        reason = why
                        updateNote(why ?: getString(R.string.wake_listening, phrase()))
                        publish(if (why == null) "listening" else "paused", why ?: "")
                    }
                    if (why != null) {
                        rec?.let { it.stop(); it.release() }; rec = null
                        detector.reset()
                        Thread.sleep(5000)
                        continue
                    }
                }
                if (rec == null) {
                    val min = AudioRecord.getMinBufferSize(WAKE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
                    rec = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, WAKE_RATE, AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT, maxOf(min, WAKE_CHUNK * 4))
                    if (rec.state != AudioRecord.STATE_INITIALIZED) {
                        rec.release(); rec = null
                        publish("unavailable", "The microphone is busy"); Thread.sleep(5000); continue
                    }
                    rec.startRecording()
                }
                val n = rec.read(buf, 0, buf.size)
                if (n <= 0) continue
                if (detector.feed(buf, n)) {
                    Log.i(TAG, "heard the wake word (score ${detector.lastScore})")
                    // Hand the microphone to the sheet, then listen again.
                    rec.stop(); rec.release(); rec = null
                    detector.reset()
                    openVoice(this)
                    Thread.sleep(RESUME_AFTER_MS)
                }
            }
        } catch (_: InterruptedException) {
        } finally {
            rec?.let { runCatching { it.stop() }; it.release() }
            buf.fill(0)
            detector.reset()
            features.close()
        }
    }

    @Suppress("DEPRECATION")
    private fun phoneNow(): PhoneNow {
        val bat = registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = bat?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = bat?.getIntExtra(BatteryManager.EXTRA_SCALE, 100) ?: 100
        val plugged = (bat?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0) != 0
        val ssid = runCatching { (applicationContext.getSystemService(WIFI_SERVICE) as WifiManager).connectionInfo?.ssid }.getOrNull()
        return PhoneNow(plugged, if (level >= 0 && scale > 0) level * 100 / scale else -1, cleanSsid(ssid))
    }

    private fun notification(text: String): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26 && nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL, getString(R.string.wake_channel), NotificationManager.IMPORTANCE_LOW))
        }
        val stop = PendingIntent.getService(this, 1, Intent(this, WakeWordService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val open = packageManager.getLaunchIntentForPackage(packageName)?.let {
            PendingIntent.getActivity(this, 2, it, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        }
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_quick_ask)
            .setContentTitle(getString(R.string.wake_title))
            .setContentText(text)
            .setOngoing(true)
            .setSilent(true)
            .setContentIntent(open)
            .addAction(0, getString(R.string.wake_stop), stop)
            .build()
    }

    private fun updateNote(text: String) =
        getSystemService(NotificationManager::class.java).notify(NOTE_ID, notification(text))

    companion object {
        private const val TAG = "NammaWake"
        private const val CHANNEL = "wake_word"
        private const val NOTE_ID = 2201
        private const val ACTION_STOP = "com.namma.agent.wake.STOP"
        private const val RESUME_AFTER_MS = 20_000L

        private val _state = MutableStateFlow("off" to "")
        /** (state, detail) for Settings: off | listening | paused | no_model | unavailable. */
        val state: StateFlow<Pair<String, String>> = _state
        internal fun publish(s: String, detail: String) { _state.value = s to detail }

        /** slug → phrase of each model in assets/wakeword. */
        fun shippedModels(c: Context): Map<String, String> =
            (c.assets.list("wakeword") ?: emptyArray()).filter { it.endsWith(".json") }.mapNotNull { f ->
                val head = runCatching {
                    c.assets.open("wakeword/$f").use { ByteArray(400).let { b -> String(b, 0, maxOf(0, it.read(b)), Charsets.UTF_8) } }
                }.getOrNull() ?: return@mapNotNull null
                wakeModelPhrase(head)?.let { f.removeSuffix(".json") to it }
            }.toMap()

        /** (slug, phrase) for the assistant [name]; see [pickWakeModel]. */
        fun resolve(c: Context, name: String): Pair<String, String>? = pickWakeModel(name, shippedModels(c))

        /** Only from a visible screen: Android lets a microphone service start only then. */
        fun start(c: Context) {
            WakePrefs.setEnabled(c, true)
            ContextCompat.startForegroundService(c, Intent(c, WakeWordService::class.java))
        }

        fun stop(c: Context) {
            WakePrefs.setEnabled(c, false)
            c.stopService(Intent(c, WakeWordService::class.java))
        }

        /**
         * Opens the assistant sheet listening. As the phone's default assistant the app may
         * open its own session at any time; otherwise it tries Quick Ask and leaves a
         * "Tap to talk" notification in case Android blocks opening a screen from here.
         */
        fun openVoice(c: Context) {
            val assist = NammaAssistService.current
            if (assist != null) {
                runCatching { assist.showSession(Bundle().apply { putBoolean(NammaAssistService.EXTRA_WAKE, true) }, 0) }
                    .onSuccess { return }
            }
            val ask = Intent(c, QuickAskActivity::class.java).putExtra(QuickAskActivity.EXTRA_VOICE, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            runCatching { c.startActivity(ask) }
            val nm = c.getSystemService(NotificationManager::class.java)
            if (Build.VERSION.SDK_INT >= 26 && nm.getNotificationChannel(CHANNEL_TALK) == null) {
                nm.createNotificationChannel(NotificationChannel(CHANNEL_TALK, c.getString(R.string.wake_talk_channel), NotificationManager.IMPORTANCE_HIGH))
            }
            val pi = PendingIntent.getActivity(c, 3, ask, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            nm.notify(NOTE_ID + 1, NotificationCompat.Builder(c, CHANNEL_TALK).setSmallIcon(R.drawable.ic_quick_ask)
                .setContentTitle(c.getString(R.string.wake_talk)).setContentIntent(pi).setAutoCancel(true)
                .setTimeoutAfter(15_000).setPriority(NotificationCompat.PRIORITY_HIGH).build())
        }

        private const val CHANNEL_TALK = "wake_talk"
    }
}
