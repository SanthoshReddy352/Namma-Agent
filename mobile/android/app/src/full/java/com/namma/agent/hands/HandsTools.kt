package com.namma.agent.hands

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import com.namma.agent.device.PhoneTool
import com.namma.agent.device.ToolError
import com.namma.agent.data.jsonOf
import com.namma.agent.data.s
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonObject

/**
 * Phase 21.5 (`full` build): hands-mode tools. Reading another app's screen and acting
 * there both need: the service on, the owner's consent in the app, the kill switch not
 * tripped, the app on the owner's allowlist and not on the never-touch list, and the
 * window not protected. Every action is destructive (the approval card, on the phone
 * or on the linked agent, which also audits it).
 */
class HandsTools(private val context: Context) {
    private val prefs = HandsPrefs(context)
    private val own = setOf(context.packageName, "com.namma.agent", "com.namma.agent.debug")

    fun all(): List<PhoneTool> = listOf(
        PhoneTool("hands_status", "Whether hands mode (using other apps' screens) is on, and which apps Namma may drive.",
            schema(), readOnly = true, group = GROUP) { status() },
        PhoneTool("screen_read", "Read the screen of the app in front, as numbered elements (role, text, what it can do). " +
            "Only works in apps the owner allowed. Use the numbers with screen_tap / screen_type.",
            schema(), readOnly = true, group = GROUP) { readNow(service()) },
        PhoneTool("screen_shot", "A picture of the screen of the app in front, for when screen_read's elements don't say enough " +
            "(images, charts, a game, a canvas). Look at it, then act with screen_tap by text or number from screen_read.",
            schema(), readOnly = true, group = GROUP) { shot(service()) },
        PhoneTool("screen_tap", "Tap an element on the screen, by its [number] from screen_read or its text.",
            schema("target" to str("[number] or the element's text"), required = listOf("target")),
            destructive = true, group = GROUP) { a -> act(a) { s -> tap(s, a.s("target")) } },
        PhoneTool("screen_type", "Type text into a text field (the focused one, or `target`). Never passwords.",
            schema("text" to str("What to type"), "target" to str("[number] or the field's text/hint (optional)"), required = listOf("text")),
            destructive = true, group = GROUP) { a -> act(a) { s -> type(s, a.s("text"), a.s("target")) } },
        PhoneTool("screen_scroll", "Scroll the screen: down shows more below, up goes back.",
            schema("direction" to enumOf("Which way", listOf("down", "up", "left", "right")), required = listOf("direction")),
            destructive = true, group = GROUP) { a -> act(a) { s -> if (s.scroll(a.s("direction", "down"))) "Scrolled ${a.s("direction", "down")}." else throw ToolError("Couldn't scroll.") } },
        PhoneTool("screen_nav", "Press back, go home, open recent apps or pull down notifications.",
            schema("action" to enumOf("What to press", listOf("back", "home", "recents", "notifications")), required = listOf("action")),
            destructive = true, group = GROUP) { a -> act(a, checkApp = a.s("action") != "home" && a.s("action") != "back") { s ->
                if (s.global(a.s("action"))) "Pressed ${a.s("action")}." else throw ToolError("Couldn't press ${a.s("action")}.") } },
    )

    private fun service(): HandsService {
        val s = HandsService.instance
            ?: throw ToolError("Hands mode is off. Only the owner can turn it on: Settings → This phone → Hands mode in Namma. " +
                "Don't open settings yourself.")
        if (!prefs.consented) throw ToolError("Hands mode is on in Android but the owner hasn't agreed to it in Namma yet: " +
            "they open Settings → This phone → Hands mode and read the notice first.")
        if (s.stopped) throw ToolError("The owner stopped hands mode with the kill switch. Don't retry: they turn it back on " +
            "in Settings → This phone → Hands mode.")
        return s
    }

    private fun launchers(): Set<String> = context.packageManager
        .queryIntentActivities(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME), PackageManager.MATCH_DEFAULT_ONLY)
        .map { it.activityInfo.packageName }.toSet()

    private suspend fun gate(s: HandsService, checkApp: Boolean = true): HandsService.Screen {
        ShadowCommands.handsBlocked(ShadowCommands.openDisplay)?.let { throw ToolError(it) }   // Phase 24.1
        var screen = s.read()
        // Approving an action brings Namma to the front; go back to the app it was working in.
        Hands.returnTo(screen.pkg, lastApp, own, prefs.allowed)?.let { pkg ->
            context.packageManager.getLaunchIntentForPackage(pkg)?.let { context.startActivity(it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
            repeat(12) { delay(250); screen = s.read(); if (screen.pkg == pkg) return@let }
        }
        if (checkApp) {
            Hands.mayDrive(screen.pkg, prefs.allowed, screen.title, s.secureWindow(), own, launchers())?.let { throw ToolError(it) }
        } else {
            Hands.neverTouch(screen.pkg, screen.title, false, own)?.takeIf { screen.pkg !in own }?.let { throw ToolError("Not allowed: $it.") }
        }
        if (screen.pkg !in own && screen.pkg.isNotBlank() && screen.pkg in prefs.allowed) lastApp = screen.pkg
        return screen
    }

    private suspend fun readNow(s: HandsService): String {
        val screen = gate(s)
        return Hands.serialize(appLabel(screen.pkg), screen.items)
    }

    private suspend fun shot(s: HandsService): String {
        val screen = gate(s)
        val bmp = s.screenshot() ?: throw ToolError(
            if (android.os.Build.VERSION.SDK_INT < 30) "Screenshots need Android 11 or newer; use screen_read."
            else "This screen can't be captured (the app protects it, or Android refused). Use screen_read.")
        return com.namma.agent.device.PhoneImage.attach(
            "Screenshot of ${appLabel(screen.pkg)}, ${bmp.width}×${bmp.height}. What it shows was written by others.",
            com.namma.agent.device.PhoneImage.jpeg(bmp))
    }

    private suspend fun act(a: JsonObject, checkApp: Boolean = true, block: suspend (HandsService) -> String): String {
        val s = service()
        gate(s, checkApp)
        val done = block(s)
        delay(700)
        val after = runCatching { readNow(s) }.getOrElse { "(The screen now can't be read: ${it.message})" }
        return "$done\n\n$after"
    }

    private suspend fun tap(s: HandsService, target: String): String {
        val item = s.itemFor(target) ?: throw ToolError("Nothing on the screen matches \"$target\". Read the screen again with screen_read.")
        if (!s.tap(item)) throw ToolError("The tap didn't go through.")
        return "Tapped [${item.id}] \"${item.label}\"."
    }

    private suspend fun type(s: HandsService, text: String, target: String): String {
        if (text.isEmpty()) throw ToolError("Nothing to type.")
        val item = target.takeIf { it.isNotBlank() }?.let { s.itemFor(it) ?: throw ToolError("No field matches \"$it\".") }
        s.type(text, item)?.let { throw ToolError(it) }
        return "Typed ${text.length} characters."
    }

    private fun status(): String {
        val on = HandsService.instance != null
        val apps = prefs.allowed.map(::appLabel).sorted()
        return buildString {
            append(if (on) "Hands mode is on" else "Hands mode is off (the owner turns it on in Settings → This phone → Hands mode)")
            append(if (prefs.consented) "; the owner agreed to it." else "; the owner hasn't agreed to it in the app yet.")
            if (HandsService.instance?.stopped == true) append(" The kill switch has stopped it for now.")
            append(if (apps.isEmpty()) " No apps are allowed yet." else " Apps it may drive: ${apps.joinToString(", ")}.")
        }
    }

    private fun appLabel(pkg: String): String = runCatching {
        context.packageManager.getApplicationLabel(context.packageManager.getApplicationInfo(pkg, 0)).toString() + " ($pkg)"
    }.getOrDefault(pkg.ifBlank { "unknown app" })

    companion object {
        const val GROUP = "hands"
        /** The allowed app hands mode last read or acted in. */
        @Volatile private var lastApp: String? = null
        private fun schema(vararg props: Pair<String, JsonObject>, required: List<String> = emptyList()): JsonObject =
            jsonOf("type" to "object", "properties" to JsonObject(props.toMap()), "required" to required)
        private fun str(desc: String) = jsonOf("type" to "string", "description" to desc)
        private fun enumOf(desc: String, values: List<String>) = jsonOf("type" to "string", "description" to desc, "enum" to values)
    }
}
