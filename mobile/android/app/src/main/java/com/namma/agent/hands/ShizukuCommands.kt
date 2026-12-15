package com.namma.agent.hands

/**
 * Phase 21.6: what the `full` build may run through Shizuku (shell-level access the
 * owner grants in the Shizuku app). Only these fixed commands, never a free-form
 * shell: each action maps to one argv, and anything else is refused. Pure, so the
 * mapping is unit tested.
 */
object ShizukuCommands {
    val ACTIONS = listOf(
        "wifi", "bluetooth", "mobile_data", "location", "airplane_mode",
        "brightness", "app_standby", "force_stop", "tap", "swipe", "type_text", "key",
    )

    private val PKG = Regex("^[A-Za-z][A-Za-z0-9_]*(\\.[A-Za-z0-9_]+)+$")
    private val BUCKETS = mapOf("active" to "active", "working" to "working_set", "frequent" to "frequent", "rare" to "rare", "restricted" to "restricted")
    private val KEYS = mapOf("back" to "4", "home" to "3", "recents" to "187", "enter" to "66", "power" to "26",
        "volume_up" to "24", "volume_down" to "25", "play_pause" to "85", "search" to "84")

    /** The argv for one action, or an error message. [own] are Namma's packages, never force-stopped. */
    fun build(action: String, value: String = "", pkg: String = "", own: Set<String> = emptySet()): Result<List<String>> {
        val v = value.trim().lowercase()
        fun onOff(): Boolean? = when (v) { "on", "true", "enable", "1" -> true; "off", "false", "disable", "0" -> false; else -> null }
        fun need(): Result<List<String>> = Result.failure(IllegalArgumentException("Say on or off for $action."))
        return when (action) {
            "wifi" -> onOff()?.let { ok(listOf("svc", "wifi", if (it) "enable" else "disable")) } ?: need()
            "bluetooth" -> onOff()?.let { ok(listOf("svc", "bluetooth", if (it) "enable" else "disable")) } ?: need()
            "mobile_data" -> onOff()?.let { ok(listOf("svc", "data", if (it) "enable" else "disable")) } ?: need()
            "location" -> onOff()?.let { ok(listOf("cmd", "location", "set-location-enabled", it.toString())) } ?: need()
            "airplane_mode" -> onOff()?.let { ok(listOf("cmd", "connectivity", "airplane-mode", if (it) "enable" else "disable")) } ?: need()
            "brightness" -> v.toIntOrNull()?.takeIf { it in 0..100 }?.let {
                ok(listOf("settings", "put", "system", "screen_brightness", (it * 255 / 100).toString()))
            } ?: fail("Brightness is 0-100.")
            "app_standby" -> when {
                !PKG.matches(pkg) -> fail("Give the app's package name.")
                pkg in own -> fail("That's Namma itself.")
                v !in BUCKETS -> fail("Bucket is one of ${BUCKETS.keys.joinToString()}.")
                else -> ok(listOf("am", "set-standby-bucket", pkg, BUCKETS.getValue(v)))
            }
            "force_stop" -> when {
                !PKG.matches(pkg) -> fail("Give the app's package name.")
                pkg in own -> fail("That's Namma itself.")
                pkg.startsWith("com.android.") || pkg == "android" -> fail("System apps aren't stopped.")
                else -> ok(listOf("am", "force-stop", pkg))
            }
            "tap" -> coords(v, 2)?.let { ok(listOf("input", "tap") + it) } ?: fail("Tap takes \"x,y\".")
            "swipe" -> coords(v, 4)?.let { ok(listOf("input", "swipe") + it + "300") } ?: fail("Swipe takes \"x1,y1,x2,y2\".")
            "type_text" -> when {
                value.isEmpty() -> fail("Nothing to type.")
                value.any { it.code > 126 || it.code < 32 } -> fail("Only plain ASCII text can be typed this way.")
                else -> ok(listOf("input", "text", value.replace("%", "\\%").replace(" ", "%s")))
            }
            "key" -> KEYS[v]?.let { ok(listOf("input", "keyevent", it)) } ?: fail("Key is one of ${KEYS.keys.joinToString()}.")
            else -> fail("Unknown action. One of: ${ACTIONS.joinToString()}.")
        }
    }

    private fun coords(v: String, n: Int): List<String>? =
        v.split(',', ' ').filter { it.isNotBlank() }.takeIf { p -> p.size == n && p.all { it.toIntOrNull()?.let { x -> x >= 0 } == true } }

    private fun ok(argv: List<String>) = Result.success(argv)
    private fun fail(msg: String) = Result.failure<List<String>>(IllegalArgumentException(msg))
}
