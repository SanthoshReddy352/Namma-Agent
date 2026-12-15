package com.namma.agent.hands

import android.content.Context
import android.view.accessibility.AccessibilityEvent
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.s
import com.namma.agent.data.i
import com.namma.agent.device.PhoneTool
import com.namma.agent.device.ToolError
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.io.File

/**
 * Phase 21.8 (`full` build): recorded skills. `record_skill` starts watching while the
 * owner does a task by hand; `save_recording` keeps it as a script; `replay_skill`
 * runs it again with no model calls (one approval for the whole run); a step that
 * no longer matches stops the run, and `repair_skill_step` fixes just that step as
 * a new version.
 */
class RecorderTools(private val context: Context) {
    private val store = SkillStore(File(context.filesDir, "recorded_skills"))
    private val own = setOf(context.packageName, "com.namma.agent", "com.namma.agent.debug")
    private val prefs = HandsPrefs(context)

    fun all(): List<PhoneTool> = listOf(
        PhoneTool("record_skill", "Start recording a task the owner is about to do by hand in other apps (hands mode must be on). " +
            "Tell them to do it now and say when they're done; then call save_recording.",
            schema("name" to str("A short name, e.g. \"reorder usual groceries\""), required = listOf("name")),
            group = GROUP) { a -> start(a.s("name")) },
        PhoneTool("save_recording", "Stop recording and save the steps as a recorded skill (or discard=true to throw it away).",
            schema("discard" to jsonOf("type" to "boolean", "description" to "Throw it away instead")),
            group = GROUP) { a -> stop(a["discard"]?.let { (it as? JsonPrimitive)?.content == "true" } == true) },
        PhoneTool("recorded_skills", "List the recorded skills (name, version, apps, steps). With name, show that skill's steps.",
            schema("name" to str("Show this one's steps, optional")), readOnly = true, group = GROUP) { a -> list(a.s("name")) },
        PhoneTool("replay_skill", "Replay a recorded skill on the phone, step by step, without the model. Typed text can use {placeholders} filled from inputs. " +
            "Stops at the first step that no longer matches the screen.",
            schema("name" to str("The skill"), "inputs" to jsonOf("type" to "object", "description" to "Values for {placeholders}, optional"),
                required = listOf("name")),
            destructive = true, group = GROUP) { a -> replay(a.s("name"), a.o("inputs")) },
        PhoneTool("repair_skill_step", "After a replay stopped at a step: point that step at the element that does the job now (by [number] or text " +
            "from the screen shown), saved as a new version. Then replay again.",
            schema("name" to str("The skill"), "step" to jsonOf("type" to "integer", "description" to "The step number (1-based)"),
                "target" to str("[number] or text of the element on the screen now"), required = listOf("name", "step", "target")),
            destructive = true, group = GROUP) { a -> repair(a.s("name"), a.i("step"), a.s("target")) },
    )

    private fun service(): HandsService {
        val s = HandsService.instance ?: throw ToolError("Recorded skills need hands mode. Only the owner can turn it on: Settings → This phone → Hands mode.")
        if (!prefs.consented) throw ToolError("The owner hasn't agreed to hands mode in Namma yet (Settings → This phone → Hands mode).")
        if (s.stopped) throw ToolError("The owner stopped hands mode with the kill switch. Don't retry.")
        return s
    }

    // ── recording ──────────────────────────────────────────────────────────

    private fun start(name: String): String {
        if (name.isBlank()) throw ToolError("Give the skill a name.")
        val s = service()
        val rec = SkillRecorder(own)
        recording = name to rec
        s.recorder = { e, svc -> onEvent(e, svc, rec) }
        return "Recording \"$name\". The owner does the task now in the other apps; nothing is typed into password fields or recorded from " +
            "banking apps. When they say they're done, call save_recording."
    }

    private fun onEvent(e: AccessibilityEvent, s: HandsService, rec: SkillRecorder) {
        val pkg = e.packageName?.toString().orEmpty()
        val src = e.source
        val item = src?.let {
            val r = android.graphics.Rect(); it.getBoundsInScreen(r)
            ScreenItem(0, Hands.role(it.className?.toString()), if (it.isPassword) "" else it.text?.toString().orEmpty(),
                it.contentDescription?.toString().orEmpty(), it.viewIdResourceName?.substringAfterLast('/').orEmpty(),
                r.left, r.top, r.right, r.bottom, it.isClickable, it.isEditable, it.isScrollable, password = it.isPassword)
        }
        when (e.eventType) {
            AccessibilityEvent.TYPE_VIEW_CLICKED -> rec.onEvent("click", pkg, item, at = e.eventTime)
            AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED -> rec.onEvent("text", pkg, item, typed = e.text?.joinToString("").orEmpty(), at = e.eventTime)
            AccessibilityEvent.TYPE_VIEW_SCROLLED -> rec.onEvent("scroll", pkg, item, direction = if (e.scrollDeltaY < 0 || e.scrollDeltaX < 0) "up" else "down", at = e.eventTime)
            AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED -> rec.onEvent("window", pkg, null)
        }
    }

    private fun stop(discard: Boolean): String {
        val (name, rec) = recording ?: throw ToolError("Nothing is being recorded.")
        HandsService.instance?.recorder = null
        recording = null
        if (discard) return "Recording discarded."
        if (rec.size == 0) throw ToolError("Nothing was recorded (no taps or typing in other apps).")
        val saved = store.save(rec.finish(name, 0, System.currentTimeMillis()))
        return "Saved \"${saved.name}\" v${saved.version}: ${saved.steps.size} steps in ${saved.apps.joinToString()}.\n" + steps(saved)
    }

    private fun steps(s: RecordedSkill) = s.steps.mapIndexed { i, st -> "${i + 1}. ${st.describe()}" }.joinToString("\n")

    private fun list(name: String): String {
        if (name.isNotBlank()) {
            val s = store.latest(SkillStore.slug(name)) ?: throw ToolError("No recorded skill \"$name\".")
            return "\"${s.name}\" v${s.version} (versions ${store.versions(s.name).joinToString()}):\n" + steps(s)
        }
        val all = store.names().mapNotNull { store.latest(it) }
        if (all.isEmpty()) return "No recorded skills yet. Use record_skill to record one."
        return all.joinToString("\n") { "- ${it.name} v${it.version}: ${it.steps.size} steps in ${it.apps.joinToString()}" }
    }

    // ── replay and repair ──────────────────────────────────────────────────

    private suspend fun replay(name: String, inputs: JsonObject): String {
        val skill = store.latest(SkillStore.slug(name)) ?: throw ToolError("No recorded skill \"$name\".")
        val s = service()
        val values = inputs.mapValues { (it.value as? JsonPrimitive)?.content.orEmpty() }
        val done = ArrayList<String>()
        for ((i, step) in skill.steps.withIndex()) {
            if (s.stopped) return "Stopped by the owner's kill switch after step $i."
            when (step.action) {
                "open" -> {
                    Hands.mayDrive(step.pkg, prefs.allowed, ownPackages = own)?.let { throw ToolError("Step ${i + 1}: $it") }
                    val launch = context.packageManager.getLaunchIntentForPackage(step.pkg)
                        ?: throw ToolError("Step ${i + 1}: ${step.pkg} isn't installed.")
                    context.startActivity(launch.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
                    waitFor(s) { it.pkg == step.pkg } ?: return drift(skill, i, s, done, "${step.pkg} didn't open")
                }
                "back" -> s.global("back")
                "scroll" -> { gate(s, i); s.scroll(step.value.ifBlank { "down" }) }
                else -> {
                    gate(s, i)
                    val screen = waitFor(s) { sc -> Replay.locate(step, sc.items) != null }
                        ?: return drift(skill, i, s, done, "no element matches ${step.describe()}")
                    val item = Replay.locate(step, screen.items)!!
                    if (step.action == "type") s.type(Replay.fill(step.value, values), item)?.let { throw ToolError("Step ${i + 1}: $it") }
                    else if (!s.tap(item)) return drift(skill, i, s, done, "the tap didn't go through")
                }
            }
            done += "${i + 1}. ${step.describe()}"
            delay(600)
        }
        return "Replayed \"${skill.name}\" v${skill.version}: all ${skill.steps.size} steps.\n" + done.joinToString("\n") +
            "\nCheck the screen (screen_read) before telling the owner it worked; nothing was paid or sent unless a step did it."
    }

    private suspend fun gate(s: HandsService, i: Int) {
        val sc = s.read()
        Hands.mayDrive(sc.pkg, prefs.allowed, sc.title, s.secureWindow(), own)?.let { throw ToolError("Step ${i + 1}: $it") }
    }

    private suspend fun waitFor(s: HandsService, ok: (HandsService.Screen) -> Boolean): HandsService.Screen? {
        repeat(12) { val sc = s.read(); if (ok(sc)) return sc; delay(500) }
        return null
    }

    private fun drift(skill: RecordedSkill, i: Int, s: HandsService, done: List<String>, why: String): String {
        val sc = s.read()
        return "Replay of \"${skill.name}\" v${skill.version} stopped at step ${i + 1} (${skill.steps[i].describe()}): $why. The app may have changed.\n" +
            (if (done.isEmpty()) "" else "Done before that:\n${done.joinToString("\n")}\n") +
            "\n" + Hands.serialize(sc.pkg, sc.items) +
            "\n\nIf an element above clearly does the same job, call repair_skill_step(name=\"${skill.name}\", step=${i + 1}, target=\"[number]\") " +
            "and replay again; otherwise tell the owner and ask them to record it again."
    }

    private suspend fun repair(name: String, step: Int, target: String): String {
        val slug = SkillStore.slug(name)
        val skill = store.latest(slug) ?: throw ToolError("No recorded skill \"$name\".")
        val s = service()
        val sc = s.read()
        Hands.mayDrive(sc.pkg, prefs.allowed, sc.title, s.secureWindow(), own)?.let { throw ToolError(it) }
        val item = Hands.find(sc.items, target) ?: throw ToolError("Nothing on the screen matches \"$target\".")
        val old = skill.steps.getOrNull(step - 1) ?: throw ToolError("\"$slug\" has ${skill.steps.size} steps.")
        val saved = store.repair(slug, step - 1, Replay.repair(old, item, sc.pkg), "step $step repaired", System.currentTimeMillis())
        return "Saved \"$slug\" v${saved.version}: step $step now ${saved.steps[step - 1].describe()} (v${skill.version} is kept)."
    }

    companion object {
        const val GROUP = "hands"
        @Volatile private var recording: Pair<String, SkillRecorder>? = null
        private fun schema(vararg props: Pair<String, JsonObject>, required: List<String> = emptyList()): JsonObject =
            jsonOf("type" to "object", "properties" to JsonObject(props.toMap()), "required" to required)
        private fun str(desc: String) = jsonOf("type" to "string", "description" to desc)
    }
}
