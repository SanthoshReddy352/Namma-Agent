package com.namma.agent.hands

import android.content.Context
import android.content.pm.PackageManager
import com.namma.agent.data.jsonOf
import com.namma.agent.data.s
import com.namma.agent.device.PhoneTool
import com.namma.agent.device.ToolError
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import rikka.shizuku.Shizuku
import rikka.shizuku.ShizukuRemoteProcess

/**
 * Phase 21.6 (`full` build): Shizuku gives the app shell-level access (what `adb shell`
 * can do) after the owner starts Shizuku and grants this app in it. Only the fixed
 * commands in [ShizukuCommands] run, each approval-gated.
 */
class ShizukuTools(private val context: Context) {
    private val own = setOf(context.packageName, "com.namma.agent", "com.namma.agent.debug")

    fun all(): List<PhoneTool> = listOf(
        PhoneTool("shizuku_status", "Whether Shizuku (shell-level access to this phone's settings) is installed, running and allowed for Namma.",
            schema(), readOnly = true, group = GROUP) { status(request = false) },
        PhoneTool("shizuku_action", "Through Shizuku: turn Wi-Fi, Bluetooth, mobile data, location or airplane mode on/off; set brightness (0-100); " +
            "put an app to sleep (app_standby with bucket rare/restricted…) or force-stop it; or tap, swipe, type or press a key on the screen.",
            schema("action" to enumOf("What to do", ShizukuCommands.ACTIONS), "value" to str("on/off, 0-100, a bucket, \"x,y\", \"x1,y1,x2,y2\", text or a key name"),
                "package" to str("The app's package name, for app_standby / force_stop"), required = listOf("action")),
            destructive = true, group = GROUP) { a -> run(a.s("action"), a.s("value"), a.s("package")) },
    )

    private fun installed(): Boolean = runCatching { context.packageManager.getPackageInfo(SHIZUKU_PKG, 0); true }.getOrDefault(false)

    private fun status(request: Boolean): String = when {
        !installed() -> "Shizuku isn't installed. The owner can install it (from Play or GitHub), start it with wireless debugging, " +
            "then allow Namma in it. Until then these actions need hands mode or the owner."
        !runCatching { Shizuku.pingBinder() }.getOrDefault(false) -> "Shizuku is installed but not running. The owner starts it in the Shizuku app (after each reboot)."
        Shizuku.isPreV11() -> "This Shizuku is too old; the owner should update it."
        Shizuku.checkSelfPermission() != PackageManager.PERMISSION_GRANTED -> {
            if (request && !Shizuku.shouldShowRequestPermissionRationale()) runCatching { Shizuku.requestPermission(REQUEST) }
            "Shizuku is running but Namma isn't allowed in it yet. " +
                (if (request) "A Shizuku prompt is now on the phone: only the owner can allow it." else "The owner allows it in the Shizuku app.")
        }
        else -> "Shizuku is running and Namma may use it (shell access, uid ${Shizuku.getUid()})."
    }

    private suspend fun run(action: String, value: String, pkg: String): String {
        val argv = ShizukuCommands.build(action, value, pkg, own).getOrElse { throw ToolError(it.message ?: "Not allowed.") }
        if (!installed() || !runCatching { Shizuku.pingBinder() }.getOrDefault(false) || Shizuku.checkSelfPermission() != PackageManager.PERMISSION_GRANTED)
            throw ToolError(status(request = true))
        val (code, out) = withContext(Dispatchers.IO) { exec(argv) }
        if (code != 0) throw ToolError("The phone refused it (exit $code)${if (out.isNotBlank()) ": ${out.take(300)}" else ""}.")
        return "Done: ${action.replace('_', ' ')}${if (value.isNotBlank() && action !in setOf("type_text")) " $value" else ""}${if (pkg.isNotBlank()) " for $pkg" else ""}." +
            if (out.isNotBlank()) " (${out.take(200)})" else ""
    }

    /** Shizuku 13 keeps newProcess private (it nudges apps toward a bound user service); one argv, no shell. */
    private suspend fun exec(argv: List<String>): Pair<Int, String> {
        val m = Shizuku::class.java.getDeclaredMethod("newProcess", Array<String>::class.java, Array<String>::class.java, String::class.java)
        m.isAccessible = true
        val p = m.invoke(null, argv.toTypedArray(), null, null) as ShizukuRemoteProcess
        val code = withTimeoutOrNull(15_000) { p.waitFor() } ?: run { p.destroy(); return -1 to "timed out" }
        val text = (p.inputStream.bufferedReader().readText() + p.errorStream.bufferedReader().readText()).trim()
        return code to text
    }

    companion object {
        const val GROUP = "shizuku"
        const val SHIZUKU_PKG = "moe.shizuku.privileged.api"
        private const val REQUEST = 4721
        private fun schema(vararg props: Pair<String, JsonObject>, required: List<String> = emptyList()): JsonObject =
            jsonOf("type" to "object", "properties" to JsonObject(props.toMap()), "required" to required)
        private fun str(desc: String) = jsonOf("type" to "string", "description" to desc)
        private fun enumOf(desc: String, values: List<String>) = jsonOf("type" to "string", "description" to desc, "enum" to values)
    }
}
