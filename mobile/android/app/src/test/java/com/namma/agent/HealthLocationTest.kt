package com.namma.agent

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import com.google.android.gms.location.DetectedActivity
import com.google.android.gms.location.Geofence
import com.namma.agent.device.HealthTools
import com.namma.agent.device.LocationTools
import com.namma.agent.device.PlaceReminder
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId

/** Phase 21.1 round 2: Health Connect (steps, sleep), place reminders and movement. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class HealthLocationTest {
    private val zone = ZoneId.of("Asia/Kolkata")
    private val today = LocalDate.of(2026, 12, 14)
    private fun at(s: String) = Instant.parse(s)

    @Test fun stepsReadPerDayNewestFirstWithAnAverage() {
        val out = HealthTools.formatSteps(listOf(today to 4200L, today.minusDays(1) to null, today.minusDays(2) to 10800L), today)
        val lines = out.lines()
        assertEquals("Today: 4,200 steps", lines[0])
        assertEquals("Yesterday: nothing recorded", lines[1])
        assertTrue(lines[2], lines[2].endsWith("10,800 steps"))
        assertEquals("Average on days with data: 7,500 steps.", lines[3])
    }

    @Test fun noStepsSaysWhereTheyComeFrom() {
        val out = HealthTools.formatSteps(listOf(today to null), today)
        assertTrue(out, out.startsWith("Health Connect has no steps for today"))
        assertTrue(out.contains("Google Fit"))
    }

    @Test fun sleepGroupsSessionsByTheMorningTheyEnded() {
        // 23:40 → 03:10 and 03:30 → 07:05 IST (one night, two sessions); the night before 00:15 → 06:45.
        val out = HealthTools.formatSleep(listOf(
            at("2026-12-13T18:10:00Z") to at("2026-12-13T21:40:00Z"),
            at("2026-12-13T22:00:00Z") to at("2026-12-14T01:35:00Z"),
            at("2026-12-12T18:45:00Z") to at("2026-12-13T01:15:00Z"),
        ), 2, zone, today)
        val lines = out.lines()
        assertEquals("Last night: 23:40 → 07:05, 7h 5m (2 sessions)", lines[0])
        assertEquals("Night before: 00:15 → 06:45, 6h 30m", lines[1])
    }

    @Test fun noSleepSaysWhatRecordsIt() {
        assertTrue(HealthTools.formatSleep(emptyList(), 1, zone, today).startsWith("Health Connect has no sleep for last night"))
    }

    @Test fun healthPermissionsAreTheManifestOnes() {
        assertEquals(setOf("android.permission.health.READ_STEPS", "android.permission.health.READ_SLEEP"), HealthTools.PERMISSIONS)
    }

    @Test fun placeRemindersSurviveARoundTrip() {
        val r = PlaceReminder("a1b2c3", "Buy milk", 12.9352, 77.6245, 250, "leave", "Koramangala, Bengaluru", 1797237698005)
        val back = LocationTools.decode(LocationTools.encode(listOf(r)))
        assertEquals(listOf(r), back)
        assertEquals(emptyList<PlaceReminder>(), LocationTools.decode(null))
        assertEquals(emptyList<PlaceReminder>(), LocationTools.decode("not json"))
        assertEquals("[id a1b2c3] Leaving Koramangala, Bengaluru (250 m): Buy milk", LocationTools.formatReminders(listOf(r)))
        assertEquals("No place reminders are waiting.", LocationTools.formatReminders(emptyList()))
    }

    @Test fun arriveAndLeaveMapToEnterAndExit() {
        assertEquals(Geofence.GEOFENCE_TRANSITION_ENTER, LocationTools.transitionOf("arrive"))
        assertEquals(Geofence.GEOFENCE_TRANSITION_EXIT, LocationTools.transitionOf("leave"))
    }

    @Test fun movementIsDescribedWithItsStart() {
        val since = at("2026-12-14T03:40:00Z").toEpochMilli()   // 09:10 IST
        val now = since + 25 * 60_000
        assertEquals("You seem to be walking, since 09:10 (25 min).",
            LocationTools.describeActivity(DetectedActivity.WALKING, since, now, zone, justStarted = false))
        assertEquals("You seem to be in a vehicle, since 09:10 (1 h 30 min).",
            LocationTools.describeActivity(DetectedActivity.IN_VEHICLE, since, since + 90 * 60_000, zone, justStarted = false))
        assertTrue(LocationTools.describeActivity(null, null, now, zone, justStarted = true).startsWith("I've just started watching"))
        assertTrue(LocationTools.describeActivity(DetectedActivity.TILTING, since, now, zone, justStarted = false).startsWith("No movement has been reported"))
    }

    @Test fun toolsAndTheirFlags() {
        val ctx = ApplicationProvider.getApplicationContext<Context>()
        val health = HealthTools(ctx).all().associateBy { it.name }
        val location = LocationTools(ctx).all().associateBy { it.name }
        assertEquals(setOf("steps", "sleep"), health.keys)
        assertTrue(health.values.all { it.readOnly && !it.destructive && it.group == HealthTools.GROUP })
        assertEquals(setOf("my_location", "add_place_reminder", "list_place_reminders", "remove_place_reminder", "current_activity"), location.keys)
        assertTrue(location.getValue("my_location").readOnly)
        assertFalse(location.getValue("add_place_reminder").readOnly)
        assertTrue(location.values.none { it.destructive })
    }
}
