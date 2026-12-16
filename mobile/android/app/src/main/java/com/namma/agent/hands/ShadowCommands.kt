package com.namma.agent.hands

/**
 * Phase 24.1 (Lab: Shadow Display, `full` build + Shizuku): run an app on a second
 * display so the agent can work in it while the owner keeps using the phone.
 *
 * The display is Android's own overlay display (`overlay_display_devices`): the
 * system trusts it, so other apps agree to open on it (one an app makes itself is
 * "untrusted" and most apps refuse it), and the system shows it as a small floating
 * card the owner can drag and pinch: the live mirror. Taking over removes the display,
 * and Android moves the app onto the main screen.
 *
 * Every command is a fixed argv run through Shizuku, never a free-form shell. Pure, so
 * the mapping and the parsing are unit tested; checked live on HyperOS (Android 16).
 */
object ShadowCommands {
    const val SPEC = "720x1280/240"
    const val WIDTH = 720
    const val HEIGHT = 1280
    private const val NAME = "Overlay #1"
    private val PKG = Regex("^[A-Za-z][A-Za-z0-9_]*(\\.[A-Za-z0-9_]+)+$")
    private val COMPONENT = Regex("^[A-Za-z][A-Za-z0-9_.]*/[A-Za-z0-9_.$]+$")

    val readSetting = listOf("settings", "get", "global", "overlay_display_devices")
    val create = listOf("settings", "put", "global", "overlay_display_devices", SPEC)
    val remove = listOf("settings", "delete", "global", "overlay_display_devices")
    val displays = listOf("dumpsys", "display")
    val layers = listOf("dumpsys", "SurfaceFlinger", "--display-id")
    val activities = listOf("dumpsys", "activity", "activities")

    /** The overlay setting is free for us: unset, or the one we made. */
    fun settingFree(current: String): Boolean = current.trim().let { it.isEmpty() || it == "null" || it == SPEC }

    /** The overlay display's id from `dumpsys display`, or null while it isn't there yet. */
    fun displayId(dump: String): Int? =
        Regex("DisplayInfo\\{\"${Regex.escape(NAME)}\", displayId (\\d+)").find(dump)?.groupValues?.get(1)?.toIntOrNull()

    /** Its SurfaceFlinger id (what `screencap -d` takes) from `dumpsys SurfaceFlinger --display-id`. */
    fun layerId(dump: String): String? =
        Regex("Display (\\d+) \\([^)]*\\): [^\\n]*displayName=\"${Regex.escape(NAME)}\"").find(dump)?.groupValues?.get(1)

    fun launch(displayId: Int, component: String): Result<List<String>> = when {
        displayId <= 0 -> Result.failure(IllegalArgumentException("No shadow display."))
        !COMPONENT.matches(component) -> Result.failure(IllegalArgumentException("Not an app component."))
        else -> Result.success(listOf("am", "start", "--display", displayId.toString(), "-n", component))
    }

    /** The part of `dumpsys activity activities` for one display. */
    private fun section(dump: String, displayId: Int): String {
        val start = dump.indexOf("Display #$displayId ")
        if (start < 0) return ""
        val next = dump.indexOf("\nDisplay #", start + 1)
        return if (next < 0) dump.substring(start) else dump.substring(start, next)
    }

    /** Whether [pkg] really opened on the shadow display (some phones put it on the main one). */
    fun landed(dump: String, displayId: Int, pkg: String): Boolean = PKG.matches(pkg) && section(dump, displayId).contains("$pkg/")

    /** The tasks on the shadow display, to close them without bringing them to the main screen. */
    fun tasks(dump: String, displayId: Int): List<Int> =
        Regex("Task\\{[0-9a-f]+ #(\\d+)").findAll(section(dump, displayId)).mapNotNull { it.groupValues[1].toIntOrNull() }.distinct().toList()

    fun closeTask(task: Int): List<String> = listOf("am", "stack", "remove", task.toString())

    fun screencap(layer: String): Result<List<String>> =
        if (layer.matches(Regex("^\\d{1,24}$"))) Result.success(listOf("screencap", "-d", layer, "-p"))
        else Result.failure(IllegalArgumentException("No shadow display."))

    val ACTIONS = listOf("tap", "swipe", "type_text", "key")

    /** An input on the shadow display: the same checked argv as on the main screen, with `-d <id>`. */
    fun input(displayId: Int, action: String, value: String): Result<List<String>> {
        if (action !in ACTIONS) return Result.failure(IllegalArgumentException("One of: ${ACTIONS.joinToString()}."))
        if (displayId <= 0) return Result.failure(IllegalArgumentException("No shadow display."))
        return ShizukuCommands.build(action, value).map { argv ->
            check(argv.first() == "input")
            listOf("input", "-d", displayId.toString()) + argv.drop(1)
        }
    }

    /** The display an app is open on right now (set by shadow_open, cleared on take over,
     *  close or fallback). While set, the owner is using the main screen. */
    @Volatile var openDisplay: Int? = null

    /** Why a main-screen (hands mode) step is refused while the shadow display is open. */
    fun handsBlocked(open: Int?): String? = open?.let {
        "An app is open on the shadow display and the owner is using their main screen. " +
            "Work in it with shadow_screen and shadow_act (not the screen tools); shadow_close first to use hands mode."
    }

    /** The shadow display's elements from its last read (numbers for shadow_act). */
    @Volatile var shadowItems: List<ScreenItem> = emptyList()

    /** "x,y" for a tap: coordinates as given, else the centre of element [n] or the one with that text. */
    fun tapPoint(value: String, items: List<ScreenItem>): String? {
        val v = value.trim()
        if (Regex("""^\d+\s*,\s*\d+$""").matches(v)) return v.replace(" ", "")
        val it = Hands.find(items, v) ?: return null
        return "${(it.left + it.right) / 2},${(it.top + it.bottom) / 2}"
    }
}
