package com.namma.agent

import com.namma.agent.daily.DocSearch
import com.namma.agent.daily.ScreenText
import com.namma.agent.device.PhoneImage
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime

/** Phase 21.9 screenshot → reminder and document search; 21.5's picture marker. Made-up text. */
class ScreenshotDocsTest {
    private val today = LocalDate.of(2026, 12, 15)   // a Tuesday

    @Test fun invitePosterDateAndTime() {
        val text = "Ravi & Priya's Wedding Reception\nSaturday, 20th December 2026\n7:30 PM onwards\nHotel Lalit Ashok, Bengaluru"
        assertEquals(LocalDateTime.of(2026, 12, 20, 19, 30), ScreenText.best(text, today))
    }

    @Test fun manyFormats() {
        assertEquals(LocalDateTime.of(2026, 12, 22, 10, 0), ScreenText.best("Dentist appointment on 22/12/2026 at 10:00", today))
        assertEquals(LocalDateTime.of(2027, 1, 5, 18, 0), ScreenText.best("Meetup: Jan 5, 2027 · 6 pm", today))
        assertEquals(LocalDateTime.of(2026, 12, 16, 21, 15), ScreenText.best("Movie tomorrow 9.15pm, PVR", today))
        assertEquals(LocalDateTime.of(2026, 12, 19, 9, 0), ScreenText.best("Parent-teacher meeting this Saturday", today))
        assertEquals(LocalDateTime.of(2026, 12, 18, 14, 0), ScreenText.best("Exam: 2026-12-18 14:00 Hall 3", today))
        // a date with no year that already passed this year is next year's
        assertEquals(LocalDate.of(2027, 3, 1), ScreenText.whens("Due 1 March", today).first().date)
    }

    @Test fun timesWithoutDatesAndNoise() {
        val w = ScreenText.whens("Call at 4 pm. Battery 85% · 12:30 lunch", today)
        assertEquals(listOf(LocalTime.of(16, 0), LocalTime.of(12, 30)), w.map { it.time })
        assertTrue(w.all { it.date == null })
        assertNull(ScreenText.best("No dates here, just 3 apples", today))
        assertTrue(ScreenText.whens("Score 13:99 and 25:00", today).isEmpty())
    }

    @Test fun documentNamesMatchByWordStart() {
        assertTrue(DocSearch.matches("Rent_Agreement_2026.pdf", "application/pdf", "rent agreement"))
        assertTrue(DocSearch.matches("rent-agreement-signed.PDF", "", "agree", "pdf"))
        assertFalse(DocSearch.matches("Current affairs.pdf", "", "rent"))          // a word start, not inside a word
        assertFalse(DocSearch.matches("Rent agreement.docx", "", "rent", "pdf"))   // wrong kind
        assertTrue(DocSearch.matches("Rent agreement.docx", "", "rent", "doc"))
        assertEquals("sheet", DocSearch.kindOf("budget.xlsx"))
        assertEquals("image", DocSearch.kindOf("scan", "image/jpeg"))
        val hits = listOf(DocSearch.Hit("Rental notes.txt", "", 1, 300, "a"), DocSearch.Hit("Rent receipt.pdf", "", 1, 100, "b"),
            DocSearch.Hit("Rent receipt old.pdf", "", 1, 50, "c"))
        assertEquals(listOf("b", "c", "a"), DocSearch.rank(hits, "rent receipt").map { it.uri })
    }

    @Test fun aPictureRidesBehindTheTextAndOnlyTheLinkSeesIt() {
        val out = PhoneImage.attach("Screenshot of Calculator.", byteArrayOf(-1, -40, 1, 2))
        val (text, img) = PhoneImage.split(out)
        assertEquals("Screenshot of Calculator.", text)
        assertEquals("/9gBAg==", img)
        assertFalse(PhoneImage.withoutImage(out).contains("/9gBAg=="))
        assertTrue(PhoneImage.withoutImage(out).startsWith("Screenshot of Calculator."))
        assertEquals("plain" to null, PhoneImage.split("plain"))
    }
}
