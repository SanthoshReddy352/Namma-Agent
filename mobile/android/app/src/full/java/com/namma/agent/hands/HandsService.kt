package com.namma.agent.hands

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.Rect
import android.graphics.drawable.GradientDrawable
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Display
import android.view.KeyEvent
import android.view.View
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.coroutines.resume
import kotlin.math.sqrt

/**
 * Phase 21.5 (`full` build only): hands mode. Android's accessibility service lets
 * Namma read the screen of the apps the owner allowed and tap, type and scroll there.
 * It acts only through [HandsTools] (each action approval-gated), shows a red border
 * while driving, and stops at once on volume-down twice or a shake. Phase 21.8's
 * recorder listens to its events.
 */
class HandsService : AccessibilityService(), SensorEventListener {

    private val main = Handler(Looper.getMainLooper())
    private lateinit var prefs: HandsPrefs
    val kill by lazy { KillSwitch(pauseMs = 10 * 60_000) }
    private var border: View? = null
    private val hideBorder = Runnable { removeBorder() }
    private var sensors: SensorManager? = null

    /** The last screen read, so a tap can name an element by its id. */
    @Volatile private var lastNodes: Map<Int, AccessibilityNodeInfo> = emptyMap()
    @Volatile private var lastItems: List<ScreenItem> = emptyList()
    private var secureCache: Pair<Long, Boolean> = 0L to false

    /** Phase 21.8: the recorder's listener, when it is recording. */
    @Volatile var recorder: ((AccessibilityEvent, HandsService) -> Unit)? = null

    override fun onServiceConnected() {
        prefs = HandsPrefs(this)
        instance = this
    }

    override fun onUnbind(intent: android.content.Intent?): Boolean {
        instance = null
        removeBorder()
        return super.onUnbind(intent)
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent) {
        recorder?.let { runCatching { it(event, this) } }
    }

    override fun onInterrupt() {}

    override fun onKeyEvent(event: KeyEvent): Boolean {
        if (event.keyCode == KeyEvent.KEYCODE_VOLUME_DOWN && event.action == KeyEvent.ACTION_DOWN && kill.onVolumeDown()) stopNow()
        return false                         // the volume still changes
    }

    override fun onSensorChanged(e: SensorEvent) {
        val m = sqrt(e.values[0] * e.values[0] + e.values[1] * e.values[1] + e.values[2] * e.values[2])
        if (kill.onShake(m)) stopNow()
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}

    private fun stopNow() {
        prefs.stoppedUntil = kill.stoppedUntil
        recorder = null
        main.post { removeBorder() }
    }

    /** True while the kill switch (here or as saved) holds hands mode stopped. */
    val stopped: Boolean get() = System.currentTimeMillis() < prefs.stoppedUntil   // the kill switch saves here; the owner clears it in Settings

    fun resume() { kill.reset(); prefs.stoppedUntil = 0 }

    // ── reading ───────────────────────────────────────────────────────────

    data class Screen(val pkg: String, val title: String, val items: List<ScreenItem>)

    fun read(max: Int = 400): Screen {
        val root = rootInActiveWindow ?: return Screen("", "", emptyList())
        val title = windows.firstOrNull { it.isActive }?.title?.toString().orEmpty()
        val (screen, nodes) = walk(root, title, max)
        lastNodes = nodes; lastItems = screen.items
        return screen
    }

    /** Phase 24.1: the app window on another display (the shadow display), read the same way
     *  (Android 11+). Null when nothing readable is there. */
    fun readDisplay(displayId: Int, max: Int = 400): Screen? {
        if (Build.VERSION.SDK_INT < 30) return null
        val w = windowsOnAllDisplays.get(displayId)
            ?.firstOrNull { it.type == android.view.accessibility.AccessibilityWindowInfo.TYPE_APPLICATION } ?: return null
        val root = w.root ?: return null
        return walk(root, w.title?.toString().orEmpty(), max).first
    }

    private fun walk(root: AccessibilityNodeInfo, title: String, max: Int): Pair<Screen, Map<Int, AccessibilityNodeInfo>> {
        val pkg = root.packageName?.toString().orEmpty()
        val nodes = LinkedHashMap<Int, AccessibilityNodeInfo>()
        val items = ArrayList<ScreenItem>()
        val queue = ArrayDeque<AccessibilityNodeInfo>().apply { add(root) }
        val r = Rect()
        while (queue.isNotEmpty() && items.size < max) {
            val n = queue.removeFirst()
            for (i in 0 until n.childCount) n.getChild(i)?.let { queue.add(it) }
            if (!n.isVisibleToUser) continue
            n.getBoundsInScreen(r)
            val id = items.size + 1
            val item = ScreenItem(
                id = id, role = Hands.role(n.className?.toString()),
                text = if (n.isPassword) "" else n.text?.toString().orEmpty(),
                desc = n.contentDescription?.toString().orEmpty(),
                viewId = n.viewIdResourceName?.substringAfterLast('/').orEmpty(),
                left = r.left, top = r.top, right = r.right, bottom = r.bottom,
                clickable = n.isClickable || n.isLongClickable, editable = n.isEditable, scrollable = n.isScrollable,
                checked = if (n.isCheckable) n.isChecked else null, password = n.isPassword, focused = n.isFocused,
            )
            if (Hands.keep(item)) { items.add(item); nodes[id] = n }
        }
        return Screen(pkg, title, items) to nodes
    }

    /** A window that blocks screenshots (FLAG_SECURE), found by trying one (Android 11+). */
    suspend fun secureWindow(): Boolean {
        if (Build.VERSION.SDK_INT < 30) return false
        val (at, cached) = secureCache
        if (System.currentTimeMillis() - at < 1500) return cached
        val res = withTimeoutOrNull(3000) {
            suspendCancellableCoroutine<Boolean?> { c ->
                takeScreenshot(Display.DEFAULT_DISPLAY, mainExecutor, object : TakeScreenshotCallback {
                    override fun onSuccess(s: ScreenshotResult) { runCatching { s.hardwareBuffer.close() }; if (c.isActive) c.resume(false) }
                    override fun onFailure(code: Int) {
                        if (c.isActive) c.resume(if (code == ERROR_TAKE_SCREENSHOT_SECURE_WINDOW) true else null)
                    }
                })
            }
        }
        val secure = res ?: cached
        secureCache = System.currentTimeMillis() to secure
        return secure
    }

    /**
     * A picture of the screen (Android 11+), or null on a protected (FLAG_SECURE) window,
     * an older Android, or a failure. The fallback when the element tree says too little.
     */
    suspend fun screenshot(): Bitmap? {
        if (Build.VERSION.SDK_INT < 30) return null
        // The protected-window check just took one, and Android allows one about every 333 ms.
        repeat(3) {
            val (bmp, code) = takeOnce()
            if (bmp != null || code != ERROR_TAKE_SCREENSHOT_INTERVAL_TIME_SHORT) return bmp
            kotlinx.coroutines.delay(400)
        }
        return null
    }

    private suspend fun takeOnce(): Pair<Bitmap?, Int?> {
        return withTimeoutOrNull(4000) {
            suspendCancellableCoroutine<Pair<Bitmap?, Int?>> { c ->
                takeScreenshot(Display.DEFAULT_DISPLAY, mainExecutor, object : TakeScreenshotCallback {
                    override fun onSuccess(s: ScreenshotResult) {
                        val bmp = runCatching {
                            Bitmap.wrapHardwareBuffer(s.hardwareBuffer, s.colorSpace)?.copy(Bitmap.Config.ARGB_8888, false)
                        }.getOrNull()
                        runCatching { s.hardwareBuffer.close() }
                        if (c.isActive) c.resume(bmp to null)
                    }
                    override fun onFailure(code: Int) {
                        if (code == ERROR_TAKE_SCREENSHOT_SECURE_WINDOW) secureCache = System.currentTimeMillis() to true
                        if (c.isActive) c.resume(null to code)
                    }
                })
            }
        } ?: (null to null)
    }

    fun itemFor(target: String): ScreenItem? = Hands.find(lastItems, target)

    // ── acting ────────────────────────────────────────────────────────────

    suspend fun tap(item: ScreenItem): Boolean {
        showBorder()
        var n: AccessibilityNodeInfo? = lastNodes[item.id]
        while (n != null && !n.isClickable) n = n.parent
        if (n != null && n.performAction(AccessibilityNodeInfo.ACTION_CLICK)) return true
        return gesture(Path().apply { moveTo(item.x.toFloat(), item.y.toFloat()) }, 60)
    }

    suspend fun type(text: String, target: ScreenItem?): String? {
        showBorder()
        val n = target?.let { lastNodes[it.id] }
            ?: rootInActiveWindow?.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            ?: lastItems.firstOrNull { it.editable }?.let { lastNodes[it.id] }
            ?: return "There's no text field on the screen to type into."
        if (n.isPassword) return "That's a password field: passwords are the owner's to type."
        if (!n.isEditable) return "That element isn't a text field."
        n.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
        val args = Bundle().apply { putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text) }
        return if (n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)) null else "The field didn't take the text."
    }

    suspend fun scroll(direction: String): Boolean {
        showBorder()
        val forward = direction == "down" || direction == "right"
        val list = lastItems.firstOrNull { it.scrollable }?.let { lastNodes[it.id] }
        if (list != null && list.performAction(if (forward) AccessibilityNodeInfo.ACTION_SCROLL_FORWARD else AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD)) return true
        val dm = resources.displayMetrics
        val w = dm.widthPixels.toFloat(); val h = dm.heightPixels.toFloat()
        val p = Path()
        when (direction) {
            "down" -> { p.moveTo(w / 2, h * .75f); p.lineTo(w / 2, h * .25f) }
            "up" -> { p.moveTo(w / 2, h * .25f); p.lineTo(w / 2, h * .75f) }
            "right" -> { p.moveTo(w * .8f, h / 2); p.lineTo(w * .2f, h / 2) }
            else -> { p.moveTo(w * .2f, h / 2); p.lineTo(w * .8f, h / 2) }
        }
        return gesture(p, 300)
    }

    fun global(action: String): Boolean {
        showBorderNow()
        val a = when (action) {
            "back" -> GLOBAL_ACTION_BACK
            "home" -> GLOBAL_ACTION_HOME
            "recents" -> GLOBAL_ACTION_RECENTS
            "notifications" -> GLOBAL_ACTION_NOTIFICATIONS
            else -> return false
        }
        return performGlobalAction(a)
    }

    private suspend fun gesture(path: Path, ms: Long): Boolean = withContext(Dispatchers.Main) {
        suspendCancellableCoroutine { c ->
            val g = GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path, 0, ms)).build()
            val ok = dispatchGesture(g, object : GestureResultCallback() {
                override fun onCompleted(d: GestureDescription?) { if (c.isActive) c.resume(true) }
                override fun onCancelled(d: GestureDescription?) { if (c.isActive) c.resume(false) }
            }, null)
            if (!ok && c.isActive) c.resume(false)
        }
    }

    // ── the red border and the shake listener, while driving ─────────────

    private suspend fun showBorder() = withContext(Dispatchers.Main) { showBorderNow() }

    private fun showBorderNow() {
        main.removeCallbacks(hideBorder)
        if (border == null) {
            val v = View(this).apply {
                background = GradientDrawable().apply {
                    setStroke((6 * resources.displayMetrics.density).toInt(), Color.rgb(229, 57, 53))
                    setColor(Color.TRANSPARENT)
                }
            }
            val lp = WindowManager.LayoutParams(
                WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.MATCH_PARENT,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                    WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                PixelFormat.TRANSLUCENT)
            runCatching { (getSystemService(Context.WINDOW_SERVICE) as WindowManager).addView(v, lp); border = v }
            sensors = (getSystemService(Context.SENSOR_SERVICE) as SensorManager).also { sm ->
                sm.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)?.let { sm.registerListener(this, it, SensorManager.SENSOR_DELAY_UI) }
            }
        }
        main.postDelayed(hideBorder, BORDER_MS)
    }

    private fun removeBorder() {
        border?.let { v -> runCatching { (getSystemService(Context.WINDOW_SERVICE) as WindowManager).removeView(v) } }
        border = null
        sensors?.unregisterListener(this); sensors = null
    }

    companion object {
        /** The running service, or null when the owner hasn't turned it on. */
        @Volatile var instance: HandsService? = null
            private set
        const val BORDER_MS = 6_000L
    }
}
