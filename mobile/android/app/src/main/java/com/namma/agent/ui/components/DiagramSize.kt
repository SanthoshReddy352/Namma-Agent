package com.namma.agent.ui.components

import android.content.Context

// A diagram's box gets its height BEFORE it is drawn and keeps it, so a chat never
// jumps while mermaid loads (owner video, 2026-11-29: the reply shifted 4-5 times
// as the diagram's WebView reported one height after another). The first time, the
// height is estimated from the diagram's code and the drawing is scaled to fit; the
// height it really needed is saved, so every later open uses the exact size.

private const val MIN_H = 120
private const val MAX_H = 560
internal const val NARROW = 500   // dp; below it an LR/RL flowchart is drawn top to bottom

private val SKIP = Regex("""^(subgraph|end\b|classDef|class\s|style\s|click\s|linkStyle|direction\s|%%)""", RegexOption.IGNORE_CASE)
private val LABELS = Regex("""\[[^\]]*]|\(+[^()]*\)+|\{+[^{}]*\}+|"[^"]*"""")
private val ARROW = Regex("""\s*(?:<?[-=.]{2,}[>ox]?|--\s[^-]*?-->)\s*(?:\|[^|]*\|)?\s*""")
private val NODE_ID = Regex("""^([\p{L}\p{N}_]+)""")

/** Ranks (longest path + 1) and breadth (most nodes on one rank) of a flowchart's body lines. */
internal fun flowRanks(body: List<String>): Pair<Int, Int> {
    val nodes = LinkedHashSet<String>()
    val edges = mutableListOf<Pair<String, String>>()
    for (raw in body) {
        val line = raw.trim().trimEnd(';')
        if (line.isEmpty() || SKIP.containsMatchIn(line)) continue
        val segs = ARROW.split(LABELS.replace(line, "")).map { seg ->
            seg.split('&').mapNotNull { NODE_ID.find(it.trim())?.groupValues?.get(1) }
        }.filter { it.isNotEmpty() }
        segs.flatten().forEach { nodes += it }
        for (i in 0 until segs.size - 1) for (a in segs[i]) for (b in segs[i + 1]) if (a != b) edges += a to b
    }
    if (nodes.isEmpty()) return 1 to 1
    val rank = nodes.associateWith { 0 }.toMutableMap()
    repeat(nodes.size) {                       // longest path; the cap keeps cycles finite
        var changed = false
        for ((a, b) in edges) {
            val r = (rank[a] ?: 0) + 1
            if (r > (rank[b] ?: 0) && r < nodes.size) { rank[b] = r; changed = true }
        }
        if (!changed) return@repeat
    }
    val ranks = (rank.values.maxOrNull() ?: 0) + 1
    val breadth = rank.values.groupingBy { it }.eachCount().values.maxOrNull() ?: 1
    return ranks to breadth
}

/** A best guess (dp) at the height a mermaid diagram needs in a box [widthDp] wide. */
internal fun estimateDiagramHeight(code: String, widthDp: Int, fontScale: Float = 1f): Int {
    val lines = code.lines().map { it.trim() }.filter { it.isNotEmpty() && !it.startsWith("%%") }
    if (lines.isEmpty()) return 160
    val head = lines.first()
    val kind = head.lowercase()
    val w = widthDp.coerceAtLeast(200).toFloat()
    val f = fontScale.coerceIn(0.8f, 1.6f)
    fun fit(natural: Float, naturalWidth: Float): Int {
        val scale = if (naturalWidth > w) w / naturalWidth else 1f
        return (natural * scale + 16).toInt().coerceIn(MIN_H, MAX_H)
    }
    return when {
        kind.startsWith("graph") || kind.startsWith("flowchart") -> {
            val dir = Regex("""^(?:graph|flowchart)\s+(TD|TB|BT|LR|RL)""", RegexOption.IGNORE_CASE)
                .find(head)?.groupValues?.get(1)?.uppercase() ?: "TD"
            val (ranks, breadth) = flowRanks(lines.drop(1))
            // On a narrow phone box an LR/RL chart is drawn top to bottom (WebRender's narrow()).
            if ((dir == "LR" || dir == "RL") && widthDp >= NARROW) fit(breadth * 64f * f + 24, ranks * 170f * f)
            else fit(ranks * 74f * f + 24, breadth * 150f * f)
        }
        kind.startsWith("sequencediagram") -> {
            val msgs = lines.count { ":" in it && Regex("""-{1,2}(>>|>|x|\))""").containsMatchIn(it) }
            val parts = lines.count { Regex("""^(participant|actor)\s""", RegexOption.IGNORE_CASE).containsMatchIn(it) }.coerceAtLeast(2)
            fit((110 + msgs * 46f) * f, parts * 150f * f)
        }
        kind.startsWith("gantt") -> fit((80 + lines.count { ":" in it && !Regex("""^(title|dateFormat|axisFormat|section)""").containsMatchIn(it) } * 30f) * f, 0f)
        kind.startsWith("pie") -> 300
        else -> fit(lines.size * 36f * f + 60, 0f)
    }
}

/** Heights diagrams really needed, kept on the phone so reopening a chat never resizes them. */
internal object DiagramHeights {
    private const val PREFS = "diagram_heights"
    private val shown = HashMap<String, Int>()   // the height each diagram got this run: never changes while the app runs

    // "v3": heights saved before 2026-12-16 may come from a drawing fitted into a 0-wide box, or an LR chart now drawn top to bottom.
    fun key(code: String, widthDp: Int, fontScale: Float) = "v3|${code.hashCode()}_${code.length}|$widthDp|${(fontScale * 100).toInt()}"

    /** The box height for this diagram: the same all run; saved real height, else the estimate. */
    fun boxHeight(ctx: Context, code: String, widthDp: Int, fontScale: Float): Int {
        val k = key(code, widthDp, fontScale)
        return shown.getOrPut(k) {
            ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getInt(k, 0).takeIf { it > 0 }
                ?: estimateDiagramHeight(code, widthDp, fontScale)
        }
    }

    /** Remember what it really needed (used from the next app run on). */
    fun save(ctx: Context, code: String, widthDp: Int, fontScale: Float, natural: Int) {
        val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val v = natural.coerceIn(60, 1600)
        val k = key(code, widthDp, fontScale)
        if (prefs.getInt(k, 0) == v) return
        if (prefs.all.size > 400) prefs.edit().clear().apply()
        prefs.edit().putInt(k, v).apply()
    }
}
