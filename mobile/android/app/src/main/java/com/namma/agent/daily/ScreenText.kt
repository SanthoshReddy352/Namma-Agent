package com.namma.agent.daily

import java.time.DayOfWeek
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import java.time.temporal.TemporalAdjusters

/**
 * Phase 21.9 screenshot → reminder: the dates and times in text read off a screenshot
 * (an invite, a ticket, a poster, a chat). Plain logic, so it's unit-tested; the model
 * picks the one the owner meant and sets the reminder.
 */
object ScreenText {
    data class When(val date: LocalDate?, val time: LocalTime?, val at: Int) {
        fun line(): String = listOfNotNull(date?.format(DAY), time?.format(TIME_OUT)).joinToString(" ")
    }

    private val DAY = DateTimeFormatter.ofPattern("EEE d MMM yyyy")
    private val TIME_OUT = DateTimeFormatter.ofPattern("HH:mm")
    private val MONTHS = listOf("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
    private const val MONTH = "(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"

    // 20 Dec 2026 · 20th December · 20/12/2026 · 2026-12-20
    private val DAY_MONTH = Regex("\\b(\\d{1,2})(?:st|nd|rd|th)?[\\s\\-/.]*(?:of\\s+)?$MONTH\\.?(?:[\\s\\-/.,]+(\\d{4}|\\d{2})\\b)?", RegexOption.IGNORE_CASE)
    // December 20, 2026 · Dec 20
    private val MONTH_DAY = Regex("\\b$MONTH\\.?\\s+(\\d{1,2})(?:st|nd|rd|th)?\\b(?:,?\\s+(\\d{4}))?", RegexOption.IGNORE_CASE)
    private val NUMERIC = Regex("\\b(\\d{4})-(\\d{2})-(\\d{2})\\b|\\b(\\d{1,2})[/.\\-](\\d{1,2})[/.\\-](\\d{2,4})\\b")
    private val RELATIVE = Regex("\\b(today|tonight|tomorrow|day after tomorrow)\\b", RegexOption.IGNORE_CASE)
    private val WEEKDAY = Regex("\\b(?:this\\s+|next\\s+|on\\s+)?(mon|tue|wed|thu|fri|sat|sun)(?:day|sday|nesday|rsday|urday)?\\b", RegexOption.IGNORE_CASE)
    // 7:30 PM · 7.30pm · 19:30 · 7 pm · 7 PM IST
    private val TIME = Regex("\\b(\\d{1,2})(?:[:.](\\d{2}))?\\s*([ap])\\.?\\s?m\\b\\.?|\\b([01]?\\d|2[0-3]):([0-5]\\d)\\b(?!\\s*%)", RegexOption.IGNORE_CASE)

    /** Every date and time in [text], each date paired with the first time within 60 characters after it. */
    fun whens(text: String, today: LocalDate = LocalDate.now()): List<When> {
        val dates = mutableListOf<Pair<Int, LocalDate>>()
        val taken = mutableListOf<IntRange>()
        fun add(at: IntRange, d: LocalDate?) { if (d != null && taken.none { it.first <= at.last && at.first <= it.last }) { dates += at.first to d; taken += at } }

        NUMERIC.findAll(text).forEach { m ->
            val g = m.groupValues
            add(m.range, runCatching {
                if (g[1].isNotEmpty()) LocalDate.of(g[1].toInt(), g[2].toInt(), g[3].toInt())
                else LocalDate.of(g[6].toInt().let { if (it < 100) 2000 + it else it }, g[5].toInt(), g[4].toInt())   // Indian: day/month/year
            }.getOrNull())
        }
        DAY_MONTH.findAll(text).forEach { m -> add(m.range, dayMonth(m.groupValues[1], m.groupValues[2], m.groupValues[3], today)) }
        MONTH_DAY.findAll(text).forEach { m -> add(m.range, dayMonth(m.groupValues[2], m.groupValues[1], m.groupValues[3], today)) }
        RELATIVE.findAll(text).forEach { m ->
            add(m.range, when (m.value.lowercase()) { "tomorrow" -> today.plusDays(1); "day after tomorrow" -> today.plusDays(2); else -> today })
        }
        WEEKDAY.findAll(text).forEach { m ->
            // "Saturday, 20th December": the date says it; the weekday only labels it.
            if (dates.any { it.first in m.range.last..(m.range.last + 6) }) return@forEach
            val dow = DayOfWeek.entries.first { it.name.startsWith(m.groupValues[1].uppercase()) }
            val next = m.value.trim().lowercase().startsWith("next")
            val d = today.with(TemporalAdjusters.nextOrSame(dow)).let { if (next && it == today) it.plusWeeks(1) else it }
            add(m.range, d)
        }
        val times = TIME.findAll(text).mapNotNull { m -> time(m)?.let { m.range.first to it } }.toList()
        val usedTimes = mutableSetOf<Int>()
        val out = dates.sortedBy { it.first }.map { (at, d) ->
            val t = times.firstOrNull { (tAt, _) -> tAt >= at && tAt - at <= 60 && tAt !in usedTimes }
                ?: times.lastOrNull { (tAt, _) -> tAt < at && at - tAt <= 25 && tAt !in usedTimes }
            t?.let { usedTimes += it.first }
            When(d, t?.second, at)
        }.toMutableList()
        times.filter { it.first !in usedTimes }.forEach { (at, t) -> out += When(null, t, at) }
        return out.sortedBy { it.at }.distinctBy { it.date to it.time }
    }

    /** The first date with a time, as a moment; else the first date at 09:00. */
    fun best(text: String, today: LocalDate = LocalDate.now()): LocalDateTime? {
        val all = whens(text, today)
        all.firstOrNull { it.date != null && it.time != null }?.let { return LocalDateTime.of(it.date, it.time) }
        return all.firstOrNull { it.date != null }?.let { LocalDateTime.of(it.date, LocalTime.of(9, 0)) }
    }

    private fun dayMonth(day: String, month: String, year: String, today: LocalDate): LocalDate? = runCatching {
        val m = MONTHS.indexOf(month.take(3).lowercase()) + 1
        val d = day.toInt()
        if (year.isNotBlank()) LocalDate.of(year.toInt().let { if (it < 100) 2000 + it else it }, m, d)
        else LocalDate.of(today.year, m, d).let { if (it.isBefore(today.minusDays(7))) it.plusYears(1) else it }
    }.getOrNull()

    private fun time(m: MatchResult): LocalTime? = runCatching {
        val g = m.groupValues
        if (g[3].isNotEmpty()) {
            var h = g[1].toInt(); val min = g[2].ifEmpty { "0" }.toInt()
            if (h !in 1..12) return null
            if (g[3].lowercase() == "p" && h != 12) h += 12
            if (g[3].lowercase() == "a" && h == 12) h = 0
            LocalTime.of(h, min)
        } else LocalTime.of(g[4].toInt(), g[5].toInt())
    }.getOrNull()
}
