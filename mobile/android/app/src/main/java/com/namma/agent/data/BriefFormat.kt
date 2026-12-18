package com.namma.agent.data

/**
 * The brief's body as sections, for laying it out (the web's `parseBrief` in
 * BriefCard.jsx reads it the same way).
 *
 * The body is plain lines because it also goes out as a notification and on
 * Telegram: a line like "📅 Today" opens a section, "- …" lines are its items,
 * and a line with no items under it ("🌦 Sunny, 31°") is a note. Markdown-style
 * headings ("### 📬 Mail") and bullets ("* x", "• x") read the same.
 */
object BriefFormat {
    data class Section(val icon: String, val heading: String, val items: List<String>) {
        val isNote get() = items.isEmpty()
    }

    /** One item split into a time (events), a task number, the text and its "·" details. */
    data class Item(val time: String, val id: String, val main: String, val meta: List<String>)

    private val BULLET = Regex("^[-*•]\\s+(.*)$")
    private val TIME = Regex("^(\\d{1,2}:\\d{2}(?:\\s*[–-]\\s*\\d{1,2}:\\d{2})?|all day)\\s*(?:·\\s*)?")
    private val TASK_ID = Regex("^#(\\d+)\\s+")

    fun parse(body: String): List<Section> {
        val out = mutableListOf<Triple<String, String, MutableList<String>>>()
        for (raw in body.lines()) {
            val line = raw.trim()
            if (line.isEmpty()) continue
            val bullet = BULLET.find(line)
            if (bullet != null) {
                if (out.isEmpty()) out += Triple("", "", mutableListOf())
                out.last().third += bullet.groupValues[1].trim()
                continue
            }
            var text = line.replace(Regex("^#{1,6}\\s+"), "").replace(Regex("^\\*\\*(.+)\\*\\*$"), "$1")
            val icon = leadingIcon(text)
            if (icon.isNotEmpty()) text = text.substring(icon.length)
            out += Triple(icon, text.trim(), mutableListOf())
        }
        return out.map { Section(it.first, it.second, it.third.toList()) }
    }

    fun item(text: String): Item {
        var rest = text.trim()
        val t = TIME.find(rest)
        val time = t?.groupValues?.get(1)?.replace(Regex("\\s*[–-]\\s*"), "–").orEmpty()
        if (t != null) rest = rest.substring(t.value.length)
        val n = TASK_ID.find(rest)
        val id = n?.groupValues?.get(1).orEmpty()
        if (n != null) rest = rest.substring(n.value.length)
        val parts = rest.split(" · ")
        return Item(time, id, parts.first().trim(), parts.drop(1).map { it.trim() }.filter { it.isNotEmpty() })
    }

    /** True when the section's items start with a time ("10:00–10:30 Standup"): they get a time column. */
    fun isTimed(s: Section): Boolean = s.items.any { TIME.find(it) != null }

    /** Total rows: a heading or note is one, each item one. */
    fun rows(sections: List<Section>): Int = sections.sumOf { 1 + it.items.size }

    /**
     * The collapsed view: whole sections from the top, each cut to fit, until about
     * [budget] rows show. Returns what to show and how many rows are left out.
     */
    fun collapse(sections: List<Section>, budget: Int = 6): Pair<List<Section>, Int> {
        var left = budget
        val shown = mutableListOf<Section>()
        for (s in sections) {
            if (left <= 0) break
            val take = if (s.items.isEmpty()) 0 else maxOf(1, minOf(s.items.size, left - 1))
            shown += s.copy(items = s.items.take(take))
            left -= 1 + take
        }
        return shown to (rows(sections) - rows(shown))
    }

    /** "Today 2 · Tasks 1 · Held for you 1": one line for a notification or a collapsed card. */
    fun summary(body: String): String {
        val sections = parse(body)
        val parts = sections.filter { it.items.isNotEmpty() }.map {
            it.heading.split(Regex("\\s+[—(]")).first().trimEnd(':', ' ') + " " + it.items.size
        }
        if (parts.isNotEmpty()) return parts.joinToString(" · ")
        return sections.firstOrNull()?.let { "${it.icon} ${it.heading}".trim() }.orEmpty()
    }

    /**
     * The emoji (with its variation selectors and joiners) at the start of [text], or "".
     * Code points, not chars, so "📅" (a surrogate pair) and "✅" both count.
     */
    fun leadingIcon(text: String): String {
        var i = 0
        var seen = false
        while (i < text.length) {
            val cp = text.codePointAt(i)
            val emoji = isEmoji(cp)
            val glue = cp == 0xFE0F || cp == 0x200D || cp in 0x1F3FB..0x1F3FF
            if (emoji || (seen && glue)) {
                seen = seen || emoji
                i += Character.charCount(cp)
            } else break
        }
        return if (seen) text.substring(0, i) else ""
    }

    private fun isEmoji(cp: Int): Boolean =
        cp in 0x1F000..0x1FAFF || cp in 0x2600..0x27BF || cp in 0x2B00..0x2BFF || cp in 0x2190..0x21FF ||
            cp in 0x2300..0x23FF || cp == 0x2122 || cp == 0x2139 || cp == 0x3030 || cp == 0x303D
}
