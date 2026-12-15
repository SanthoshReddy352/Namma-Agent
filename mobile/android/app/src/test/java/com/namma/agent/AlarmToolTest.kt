package com.namma.agent

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Intent
import android.provider.AlarmClock
import androidx.test.core.app.ApplicationProvider
import com.namma.agent.data.jsonOf
import com.namma.agent.device.DeviceDb
import com.namma.agent.device.PhoneTools
import com.namma.agent.device.alarmMatches
import com.namma.agent.device.alarmVerdict
import com.namma.agent.device.nextAlarmAt
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.time.ZoneId
import java.time.ZonedDateTime

/**
 * Owner report 2026-12-15: in on-device mode "set an alarm" opened the clock app and the agent
 * said the alarm was set although nobody tapped Save. set_alarm now asks the clock app to skip its
 * screen and only says "set" when Android's next alarm is the one asked for.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class AlarmToolTest {
    private val ctx = ApplicationProvider.getApplicationContext<android.app.Application>()
    private val zone = ZoneId.of("Asia/Kolkata")

    private fun ms(y: Int, mo: Int, d: Int, h: Int, mi: Int) = ZonedDateTime.of(y, mo, d, h, mi, 0, 0, zone).toInstant().toEpochMilli()

    @Test fun theNextRingIsTodayIfAheadElseTomorrow() {
        val now = ms(2026, 12, 15, 9, 30)
        assertEquals(ms(2026, 12, 15, 18, 0), nextAlarmAt(18, 0, now, zone))
        assertEquals(ms(2026, 12, 16, 7, 0), nextAlarmAt(7, 0, now, zone))
        assertEquals("the same minute is already past", ms(2026, 12, 16, 9, 30), nextAlarmAt(9, 30, now, zone))
        assertTrue(alarmMatches(ms(2026, 12, 16, 7, 0) + 30_000, ms(2026, 12, 16, 7, 0)))
        assertFalse(alarmMatches(ms(2026, 12, 16, 7, 1), ms(2026, 12, 16, 7, 0)))
    }

    @Test fun onlyAConfirmedAlarmIsCalledSet() {
        val target = ms(2026, 12, 16, 7, 0)
        assertEquals("Alarm set for 07:00 (Wed 16 Dec). The phone's clock confirms it.", alarmVerdict(7, 0, target, null, target, zone))
        assertTrue(alarmVerdict(7, 0, target, null, null, zone).startsWith("NOT CONFIRMED"))
        assertTrue("a later alarm doesn't confirm it", alarmVerdict(7, 0, target, null, ms(2026, 12, 16, 8, 0), zone).startsWith("NOT CONFIRMED"))
        // An earlier alarm that was already there: nothing changed, so it can't be told apart.
        val earlier = ms(2026, 12, 16, 6, 30)
        val r = alarmVerdict(7, 0, target, earlier, earlier, zone)
        assertTrue(r, r.contains("can't be confirmed") && r.contains("06:30") && !r.startsWith("Alarm set"))
    }

    @Test fun theClocksHeadsUpBeforeTheAlarmConfirmsIt() {
        // The owner's Redmi: a 12:00 alarm shows up as the phone's next alarm at 11:00 ("alarm coming up").
        val target = ms(2026, 12, 15, 12, 0)
        val headsUp = ms(2026, 12, 15, 11, 0)
        assertTrue(alarmVerdict(12, 0, target, null, headsUp, zone).startsWith("Alarm set for 12:00"))
        assertTrue("it must be new since the request", !alarmVerdict(12, 0, target, headsUp, headsUp, zone).startsWith("Alarm set"))
        assertTrue("too early to be its heads-up", !alarmVerdict(12, 0, target, null, ms(2026, 12, 15, 9, 0), zone).startsWith("Alarm set"))
    }

    @Test fun theClockAppIsAskedToSkipItsScreen() = runBlocking {
        val tools = PhoneTools(ctx, DeviceDb(ctx, null)).apply { alarmConfirmMs = 300 }
        val r = tools.all().single { it.name == "set_alarm" }.handler(jsonOf("hour" to 7, "minute" to 5, "label" to "Gym"))
        val sent = shadowOf(ctx).nextStartedActivity
        assertEquals(AlarmClock.ACTION_SET_ALARM, sent.action)
        assertTrue(sent.getBooleanExtra(AlarmClock.EXTRA_SKIP_UI, false))
        assertEquals(7, sent.getIntExtra(AlarmClock.EXTRA_HOUR, -1)); assertEquals(5, sent.getIntExtra(AlarmClock.EXTRA_MINUTES, -1))
        assertEquals("Gym", sent.getStringExtra(AlarmClock.EXTRA_MESSAGE))
        assertTrue("no alarm appeared, so it is not claimed", r.startsWith("NOT CONFIRMED"))
    }

    @Test fun anAlarmTheClockRegisteredIsReportedSet() = runBlocking {
        val now = System.currentTimeMillis()
        val local = ZonedDateTime.now(ZoneId.systemDefault()).plusHours(2)
        val target = nextAlarmAt(local.hour, local.minute, now, ZoneId.systemDefault())
        val am = ctx.getSystemService(AlarmManager::class.java)
        val pi = PendingIntent.getBroadcast(ctx, 0, Intent("x"), PendingIntent.FLAG_IMMUTABLE)
        am.setAlarmClock(AlarmManager.AlarmClockInfo(target, pi), pi)   // what the clock app does
        val tools = PhoneTools(ctx, DeviceDb(ctx, null)).apply { alarmConfirmMs = 300 }
        val r = tools.all().single { it.name == "set_alarm" }.handler(jsonOf("hour" to local.hour, "minute" to local.minute))
        assertTrue(r, r.startsWith("Alarm set for %02d:%02d".format(local.hour, local.minute)))
    }
}
