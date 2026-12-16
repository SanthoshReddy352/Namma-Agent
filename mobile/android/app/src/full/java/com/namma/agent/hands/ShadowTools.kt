package com.namma.agent.hands

import android.content.Context
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import com.namma.agent.data.s
import com.namma.agent.data.jsonOf
import com.namma.agent.device.PhoneImage
import com.namma.agent.device.PhoneTool
import com.namma.agent.device.Situation
import com.namma.agent.device.ToolError
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import rikka.shizuku.Shizuku
import rikka.shizuku.ShizukuRemoteProcess

/**
 * Phase 24.1 (Lab, `full` build + Shizuku): the Shadow Display. The agent opens an app
 * on a second display, sees it by screenshots and taps and types there, while the
 * owner keeps using the phone. The system shows that display as a small floating card
 * (the live mirror). "Take over" moves the app onto the main screen.
 *
 * Same limits as hands mode: only apps the owner allowed there, never banking,
 * payments, Settings or Namma itself, and every action is approval-gated.
 */
class ShadowTools(private val context: Context) {
    private val own = setOf(context.packageName, "com.namma.agent", "com.namma.agent.debug")

    fun all(): List<PhoneTool> = listOf(
        PhoneTool("shadow_open", "Lab: open an app on the shadow display (a second screen the owner sees as a small floating card) " +
            "so you can work in it without taking over their phone. Only apps allowed in hands mode. After it opens, use " +
            "shadow_screen to see it and shadow_act to tap or type. If this phone can't, it says so: use hands mode instead.",
            schema("package" to str("The app's package name, e.g. com.miui.calculator"), required = listOf("package")),
            destructive = true, group = GROUP) { a -> open(a.s("package")) },
        PhoneTool("shadow_screen", "Lab: read the shadow display: its elements as numbered lines (like screen_read) and, when " +
            "the model takes images, a picture (${ShadowCommands.WIDTH}×${ShadowCommands.HEIGHT} px).",
            schema(), readOnly = true, group = GROUP) { screen() },
        PhoneTool("shadow_act", "Lab: on the shadow display, tap an element by its [number] or text from shadow_screen (or \"x,y\"), " +
            "swipe \"x1,y1,x2,y2\", type plain text, or press a key (back, enter…). Never passwords, codes or payment details: " +
            "hand over instead (shadow_take_over).",
            schema("action" to enumOf("What to do", ShadowCommands.ACTIONS), "value" to str("Coordinates, text or a key name"),
                required = listOf("action", "value")),
            destructive = true, group = GROUP) { a -> act(a.s("action"), a.s("value")) },
        PhoneTool("shadow_take_over", "Lab: give the shadow display's app to the owner: it moves onto their main screen. Use it " +
            "for a sign-in, a code, a payment or anything only they should do.", schema(), group = GROUP) { takeOver() },
        PhoneTool("shadow_close", "Lab: close the shadow display and the app on it (without bringing it to the main screen).",
            schema(), group = GROUP) { close() },
    )

    // ── the steps ───────────────────────────────────────────────────────────

    private suspend fun open(pkg: String): String {
        ready()
        val pm = context.packageManager
        val component = runCatching { pm.getLaunchIntentForPackage(pkg)?.component?.flattenToShortString() }.getOrNull()
            ?: throw ToolError("$pkg isn't installed (or has nothing to open).")
        Hands.neverTouch(pkg, ownPackages = own)?.let { throw ToolError("Not on the shadow display: $it.") }
        if (pkg in SETTINGS) throw ToolError("Settings isn't opened on the shadow display.")
        if (pkg !in HandsPrefs(context).allowed) throw ToolError("$pkg isn't one of the apps the owner allows Namma to drive " +
            "(Settings → Phone → Hands mode → apps). Ask them to allow it.")
        val current = text(ShadowCommands.readSetting)
        if (!ShadowCommands.settingFree(current)) throw ToolError("This phone already uses a simulated display ($current); " +
            "Namma won't change it. Use hands mode instead.")
        var id = displayId()
        if (id == null) {
            run(ShadowCommands.create)
            id = waitFor { displayId() } ?: run { run(ShadowCommands.remove); throw ToolError(FALLBACK) }
        }
        run(ShadowCommands.launch(id, component).getOrElse { throw ToolError(it.message ?: "Can't open it.") })
        val landed = waitFor { if (ShadowCommands.landed(text(ShadowCommands.activities), id, pkg)) true else null } ?: false
        if (!landed) {
            closeTasks(id)
            run(ShadowCommands.remove)
            throw ToolError(FALLBACK)
        }
        ShadowCommands.openDisplay = id
        return "Opened ${label(pkg)} on the shadow display (${ShadowCommands.WIDTH}×${ShadowCommands.HEIGHT}). The owner sees it " +
            "as a small floating card and keeps using their phone. Use shadow_screen to look, shadow_act to work in it."
    }

    private suspend fun screen(): String {
        ready()
        val layer = ShadowCommands.layerId(text(ShadowCommands.layers)) ?: throw ToolError("The shadow display isn't open (shadow_open first).")
        val id = displayId() ?: throw ToolError("The shadow display isn't open (shadow_open first).")
        val els = elements(id)
        val png = runCatching { bytes(ShadowCommands.screencap(layer).getOrThrow()) }.getOrNull()
        val bmp = png?.let { withContext(Dispatchers.Default) { BitmapFactory.decodeByteArray(it, 0, it.size) } }
        if (bmp == null) return els ?: throw ToolError("Couldn't read or picture the shadow display (some apps block both).")
        val text = (els?.let { "$it\n\n" } ?: "") + "The shadow display (${bmp.width}×${bmp.height})."
        return PhoneImage.attach(text, PhoneImage.jpeg(bmp, maxSide = 1280))
    }

    /** The shadow display's elements through hands mode's accessibility service, or null. */
    private fun elements(id: Int): String? {
        val s = HandsService.instance?.readDisplay(id) ?: return null
        if (s.items.isEmpty()) return null
        ShadowCommands.shadowItems = s.items
        return Hands.serialize(label(s.pkg), s.items) + "\n(On the shadow display: act with shadow_act, tap by [number].)"
    }

    private suspend fun act(action: String, value: String): String {
        ready()
        val id = displayId() ?: throw ToolError("The shadow display isn't open (shadow_open first).")
        val v = if (action == "tap") ShadowCommands.tapPoint(value, ShadowCommands.shadowItems)
            ?: throw ToolError("Nothing on the shadow display matches \"$value\". Read it again with shadow_screen.") else value
        run(ShadowCommands.input(id, action, v).getOrElse { throw ToolError(it.message ?: "Not allowed.") })
        delay(500)
        val done = "Done on the shadow display: ${action.replace('_', ' ')}${if (action != "type_text") " $value" else ""}."
        return elements(id)?.let { "$done\n\n$it" } ?: "$done Look again before the next step."
    }

    private suspend fun takeOver(): String {
        ready()
        if (displayId() == null) { ShadowCommands.openDisplay = null; return "The shadow display isn't open." }
        run(ShadowCommands.remove)            // Android moves its app onto the main screen
        ShadowCommands.openDisplay = null
        return "The app is now on the owner's main screen. Wait for them to say they're done."
    }

    private suspend fun close(): String {
        ready()
        val id = displayId() ?: run { ShadowCommands.openDisplay = null; return "The shadow display isn't open." }
        closeTasks(id)
        run(ShadowCommands.remove)
        ShadowCommands.openDisplay = null
        return "Closed the shadow display."
    }

    // ── Shizuku ─────────────────────────────────────────────────────────────

    private suspend fun closeTasks(id: Int) {
        ShadowCommands.tasks(text(ShadowCommands.activities), id).forEach { runCatching { exec(ShadowCommands.closeTask(it)) } }
    }

    private suspend fun displayId(): Int? = ShadowCommands.displayId(text(ShadowCommands.displays))

    private suspend fun <T> waitFor(block: suspend () -> T?): T? {
        repeat(15) { block()?.let { return it }; delay(200) }
        return null
    }

    private fun ready() {
        if (!Situation.shadowEnabled(context)) throw ToolError("The shadow display is a Lab feature that is off (Settings → Lab).")
        val ok = runCatching { Shizuku.pingBinder() && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED }.getOrDefault(false)
        if (!ok) throw ToolError("The shadow display needs Shizuku running and allowed for Namma (shizuku_status says how). " +
            "Until then use hands mode.")
    }

    private fun label(pkg: String): String = runCatching {
        context.packageManager.getApplicationLabel(context.packageManager.getApplicationInfo(pkg, 0)).toString()
    }.getOrDefault(pkg)

    private suspend fun run(argv: List<String>) {
        val (code, out) = exec(argv)
        if (code != 0) throw ToolError("The phone refused it (exit $code)${if (out.isNotEmpty()) ": ${String(out).take(300)}" else ""}.")
    }

    private suspend fun text(argv: List<String>): String = String(exec(argv).second)

    private suspend fun bytes(argv: List<String>): ByteArray {
        val (code, out) = exec(argv)
        if (code != 0) throw ToolError("Couldn't take the picture (exit $code).")
        return out
    }

    /** One argv as the shell user through Shizuku (stdout bytes; stderr on failure). */
    private suspend fun exec(argv: List<String>): Pair<Int, ByteArray> = withContext(Dispatchers.IO) {
        val m = Shizuku::class.java.getDeclaredMethod("newProcess", Array<String>::class.java, Array<String>::class.java, String::class.java)
        m.isAccessible = true
        val p = m.invoke(null, argv.toTypedArray(), null, null) as ShizukuRemoteProcess
        val out = p.inputStream.readBytes()
        val code = withTimeoutOrNull(15_000) { p.waitFor() } ?: run { p.destroy(); return@withContext -1 to "timed out".toByteArray() }
        val err = p.errorStream.readBytes()
        code to (if (code == 0) out else out + err)
    }

    companion object {
        const val GROUP = "shadow"
        private val SETTINGS = setOf("com.android.settings", "com.google.android.settings", "com.miui.settings", "com.miui.securitycenter")
        private const val FALLBACK = "This phone won't run that app on a hidden display. Use hands mode instead (screen_read, screen_tap…)."
        private fun schema(vararg props: Pair<String, JsonObject>, required: List<String> = emptyList()): JsonObject =
            jsonOf("type" to "object", "properties" to JsonObject(props.toMap()), "required" to required)
        private fun str(desc: String) = jsonOf("type" to "string", "description" to desc)
        private fun enumOf(desc: String, values: List<String>) = jsonOf("type" to "string", "description" to desc, "enum" to values)
    }
}
