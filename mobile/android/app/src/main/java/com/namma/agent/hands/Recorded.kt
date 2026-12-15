package com.namma.agent.hands

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import java.io.File

/**
 * Phase 21.8: recorded skills. The owner does a task once with hands mode watching;
 * it's saved as a script of steps with *semantic* selectors (the element's id, text,
 * description and role, never screen coordinates), replayed later with no model calls.
 * When an app changes and a step no longer matches, replay stops there and the model
 * repairs just that step, which saves a new version. Pure, so it's unit tested; the
 * `full` build's accessibility service feeds it.
 */
@Serializable
data class SkillStep(
    val action: String,                 // open | tap | type | scroll | back
    val pkg: String = "",
    val text: String = "",
    val desc: String = "",
    val viewId: String = "",
    val role: String = "",
    val value: String = "",             // typed text, scroll direction, or {input} placeholder
) {
    /** How the step reads in a list. */
    fun describe(): String = when (action) {
        "open" -> "open $pkg"
        "type" -> "type \"${value}\"" + (if (label.isNotBlank()) " into \"$label\"" else "")
        "scroll" -> "scroll ${value.ifBlank { "down" }}"
        "back" -> "press back"
        else -> "tap \"$label\""
    }

    val label: String get() = text.ifBlank { desc }.ifBlank { viewId }
}

@Serializable
data class RecordedSkill(
    val name: String,
    val version: Int,
    val steps: List<SkillStep>,
    val createdAt: Long,
    val note: String = "",
) {
    val apps: List<String> get() = steps.map { it.pkg }.filter { it.isNotBlank() }.distinct()
}

/** Turns accessibility events into steps while recording. */
class SkillRecorder(private val ownPackages: Set<String>) {
    private val steps = ArrayList<SkillStep>()
    private var lastPkg = ""
    private var lastActionAt = Long.MIN_VALUE / 2

    val size: Int get() = steps.size

    /**
     * One event: [type] is "click", "text", "scroll" or "window". A window change to a
     * new app records an `open`; typing in the same field keeps only the final text.
     */
    fun onEvent(type: String, pkg: String, item: ScreenItem?, typed: String = "", direction: String = "", at: Long = 0) {
        if (pkg.isBlank() || pkg in ownPackages || pkg == "com.android.systemui") return
        if (Hands.neverTouch(pkg) != null) return
        if (pkg != lastPkg && type != "text") {
            if (steps.isEmpty() || steps.last().pkg != pkg) steps += SkillStep("open", pkg = pkg)
            lastPkg = pkg
        }
        when (type) {
            "click" -> item?.let { steps += it.toStep("tap", pkg); lastActionAt = at }
            "text" -> {
                lastActionAt = at
                if (item?.password == true) return            // never record passwords
                val step = (item?.toStep("type", pkg) ?: SkillStep("type", pkg = pkg)).copy(value = typed)
                val last = steps.lastOrNull()
                if (last != null && last.action == "type" && last.viewId == step.viewId && last.pkg == pkg) steps[steps.lastIndex] = step
                else steps += step
            }
            "scroll" -> {
                // A text field or display scrolling as its text grows isn't the owner scrolling
                // (seen on the owner's phone: every calculator key added a "scroll down").
                if (item != null && (item.role == "field" || item.role == "text" || item.editable)) return
                if (at - lastActionAt < SCROLL_AFTER_ACTION_MS) return        // the app scrolling in answer to a tap
                val last = steps.lastOrNull()
                if (last?.action != "scroll" || last.value != direction) steps += SkillStep("scroll", pkg = pkg, value = direction.ifBlank { "down" })
            }
        }
    }

    companion object {
        const val SCROLL_AFTER_ACTION_MS = 700L
    }

    fun back() { steps += SkillStep("back", pkg = lastPkg) }

    fun finish(name: String, version: Int, now: Long): RecordedSkill = RecordedSkill(name, version, steps.toList(), now)

    private fun ScreenItem.toStep(action: String, pkg: String) =
        SkillStep(action, pkg, if (password) "" else text.take(80), desc.take(80), viewId, role)
}

object Replay {
    /**
     * The element on the screen that a step means, or null when the app has drifted.
     * Strongest first: same id and text, same id (if it's unique), same text, same
     * description; role must agree when both have one.
     */
    fun locate(step: SkillStep, items: List<ScreenItem>): ScreenItem? {
        val roleOk = { i: ScreenItem -> step.role.isBlank() || i.role == step.role || i.clickable }
        val pool = items.filter(roleOk)
        if (step.viewId.isNotBlank()) {
            pool.firstOrNull { it.viewId == step.viewId && step.text.isNotBlank() && it.text.equals(step.text, true) }?.let { return it }
            val byId = pool.filter { it.viewId == step.viewId }
            if (byId.size == 1 && (step.action == "type" || step.text.isBlank())) return byId[0]
        }
        if (step.text.isNotBlank()) pool.filter { it.text.equals(step.text, true) }.let { hits ->
            hits.firstOrNull { it.clickable || it.editable }?.let { return it }
            hits.firstOrNull()?.let { return it }
        }
        if (step.desc.isNotBlank()) pool.firstOrNull { it.desc.equals(step.desc, true) }?.let { return it }
        if (step.action == "type" && step.viewId.isBlank() && step.text.isBlank()) return pool.firstOrNull { it.editable && it.focused } ?: pool.firstOrNull { it.editable }
        return null
    }

    /** `{name}`-style placeholders in typed text, filled from the replay's inputs. */
    fun fill(value: String, inputs: Map<String, String>): String =
        Regex("\\{(\\w+)\\}").replace(value) { m -> inputs[m.groupValues[1]] ?: m.value }

    /** A repaired step: the new element's selectors, the old step's action and value. */
    fun repair(step: SkillStep, now: ScreenItem, pkg: String): SkillStep =
        step.copy(pkg = pkg.ifBlank { step.pkg }, text = if (now.password) "" else now.text.take(80), desc = now.desc.take(80),
            viewId = now.viewId, role = now.role)
}

/** Saved skills: one folder per skill, one file per version (v1.json, v2.json…). Old versions are kept. */
class SkillStore(private val dir: File) {
    private val json = Json { ignoreUnknownKeys = true; prettyPrint = true; encodeDefaults = true }

    private fun folder(name: String) = File(dir, slug(name))

    fun names(): List<String> = dir.listFiles()?.filter { it.isDirectory && versions(it.name).isNotEmpty() }?.map { it.name }?.sorted().orEmpty()

    fun versions(name: String): List<Int> = folder(name).listFiles()
        ?.mapNotNull { Regex("^v(\\d+)\\.json$").find(it.name)?.groupValues?.get(1)?.toInt() }?.sorted().orEmpty()

    fun latest(name: String): RecordedSkill? = versions(name).lastOrNull()?.let { load(name, it) }

    fun load(name: String, version: Int): RecordedSkill? =
        runCatching { json.decodeFromString(RecordedSkill.serializer(), File(folder(name), "v$version.json").readText()) }.getOrNull()

    fun nextVersion(name: String): Int = (versions(name).lastOrNull() ?: 0) + 1

    fun save(skill: RecordedSkill): RecordedSkill {
        val s = skill.copy(name = slug(skill.name), version = nextVersion(skill.name))
        folder(s.name).apply { mkdirs() }.resolve("v${s.version}.json").writeText(json.encodeToString(RecordedSkill.serializer(), s))
        return s
    }

    /** Step [index] (0-based) replaced; saved as the next version. */
    fun repair(name: String, index: Int, step: SkillStep, note: String, now: Long): RecordedSkill {
        val cur = latest(name) ?: error("No skill named $name.")
        require(index in cur.steps.indices) { "Step ${index + 1} isn't in $name (it has ${cur.steps.size})." }
        val steps = cur.steps.toMutableList().also { it[index] = step }
        return save(cur.copy(steps = steps, createdAt = now, note = note))
    }

    fun delete(name: String): Boolean = folder(name).deleteRecursively()

    companion object {
        fun slug(name: String): String = name.trim().lowercase().replace(Regex("[^a-z0-9]+"), "-").trim('-').take(40).ifBlank { "skill" }
    }
}
