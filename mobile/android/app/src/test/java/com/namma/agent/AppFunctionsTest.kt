package com.namma.agent

import androidx.appfunctions.AppFunctionAppUnknownException
import com.namma.agent.appfunctions.AppFunctionsText
import com.namma.agent.appfunctions.NammaRoutine
import com.namma.agent.assist.AskState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** Phase 21.3: the wording and choices behind Namma's AppFunctions. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class AppFunctionsTest {
    private val routines = listOf(
        NammaRoutine(1, "Morning summary", true),
        NammaRoutine(2, "Water tap", false),
        NammaRoutine(3, "Summary of the week", true),
    )

    @Test fun picksExactThenPrefixThenContains() {
        assertEquals(1L, AppFunctionsText.pickRoutine(routines, "morning summary")?.id)
        assertEquals(2L, AppFunctionsText.pickRoutine(routines, "water")?.id)
        assertEquals(3L, AppFunctionsText.pickRoutine(routines, "week")?.id)
        assertNull(AppFunctionsText.pickRoutine(routines, "  "))
        assertNull(AppFunctionsText.pickRoutine(routines, "gym"))
    }

    @Test fun noRoutineListsTheNames() {
        assertEquals("Namma has no routines yet.", AppFunctionsText.noRoutine(emptyList(), "x"))
        assertTrue(AppFunctionsText.noRoutine(routines, "gym").contains("Morning summary, Water tap"))
    }

    @Test fun answers() {
        assertTrue(AppFunctionsText.answer(null).contains("still working"))
        assertEquals("Hi", AppFunctionsText.answer(AskState(status = AskState.Status.Done, text = " Hi ")))
        assertEquals("Done.", AppFunctionsText.answer(AskState(status = AskState.Status.Done)))
        val held = AppFunctionsText.answer(AskState(status = AskState.Status.Streaming, text = "Drafted it.", approval = true))
        assertTrue(held.startsWith("Drafted it.") && held.contains("owner's OK"))
        try {
            AppFunctionsText.answer(AskState(status = AskState.Status.Error, error = "No model"))
            throw AssertionError("expected an exception")
        } catch (e: AppFunctionAppUnknownException) {
            assertEquals("No model", e.message)
        }
    }

    @Test fun routineRunWording() {
        assertTrue(AppFunctionsText.ranRoutine("Water tap", false, "").contains("didn't start"))
        assertTrue(AppFunctionsText.ranRoutine("Water tap", true, "").contains("notification"))
        assertEquals("Drink water.", AppFunctionsText.ranRoutine("Water tap", true, "Drink water.\n"))
    }

    @Test fun questionSaysWhereItCameFrom() {
        assertTrue(AppFunctionsText.fromAssistant("What's on today?").startsWith("What's on today?\n\n(Asked through another assistant"))
    }
}
