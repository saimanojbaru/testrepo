package com.obscan.app

import java.time.LocalDateTime
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ScheduleTest {
    /** An Indian time ("2026-12-29T08:30") as epoch milliseconds. */
    private fun ist(text: String): Long =
        LocalDateTime.parse(text).atOffset(ZoneOffset.ofHoursMinutes(5, 30)).toInstant().toEpochMilli()

    private fun day(text: String): Long = Schedule.istDay(ist("${text}T12:00"))

    @Test
    fun theAlarmRingsAtTheNext0830InIndia() {
        assertEquals(ist("2026-12-29T08:30"), Schedule.nextStart(ist("2026-12-28T20:00")))
        assertEquals(ist("2026-12-29T08:30"), Schedule.nextStart(ist("2026-12-29T08:29:59")))
        assertEquals(ist("2026-12-30T08:30"), Schedule.nextStart(ist("2026-12-29T08:30")))  // strictly after
        assertEquals(ist("2026-12-29T08:30"), Schedule.nextStart(ist("2026-12-29T00:10")))  // after Indian midnight
    }

    @Test
    fun indianDaysAndMinutesTurnAtIndianMidnight() {
        assertEquals(day("2026-12-28"), Schedule.istDay(ist("2026-12-28T23:59")))
        assertEquals(day("2026-12-29"), Schedule.istDay(ist("2026-12-29T00:00")))
        assertEquals(0, Schedule.istMinute(ist("2026-12-29T00:00")))
        assertEquals(15 * 60 + 45, Schedule.istMinute(ist("2026-12-29T15:45:30")))
    }

    @Test
    fun sessionsAreWeekdaysThatAreNotFixedDateHolidays() {
        assertTrue(Schedule.isSession(day("2026-12-28")))   // a Monday
        assertTrue(Schedule.isSession(day("2026-12-29")))   // the December expiry, a Tuesday
        assertFalse(Schedule.isSession(day("2026-12-26")))  // a Saturday
        assertFalse(Schedule.isSession(day("2026-12-27")))  // a Sunday
        assertFalse(Schedule.isSession(day("2026-12-25")))  // Christmas, a Friday
        assertFalse(Schedule.isSession(day("2027-01-26")))  // Republic Day, a Tuesday
        assertTrue(Schedule.isSession(day("2027-01-27")))
    }

    @Test
    fun theAlarmStartsTheScannerOnASessionDayEvenAfterTheStopButton() {
        assertTrue(Schedule.startOnAlarm(ist("2026-12-29T08:30"), keepRunning = false, userStopped = true))
        assertTrue(Schedule.startOnAlarm(ist("2026-12-29T08:30"), keepRunning = true, userStopped = true))
    }

    @Test
    fun onOtherDaysTheAlarmRestartsOnlyAScannerAndroidClosed() {
        val saturday = ist("2027-01-02T08:30")
        assertTrue(Schedule.startOnAlarm(saturday, keepRunning = true, userStopped = false))
        assertFalse(Schedule.startOnAlarm(saturday, keepRunning = true, userStopped = true))
        assertFalse(Schedule.startOnAlarm(saturday, keepRunning = false, userStopped = false))
    }

    @Test
    fun afterARestartOrAnUpdateTheScannerRunsAgainIfItWouldBeRunning() {
        assertTrue(Schedule.runNow(ist("2026-12-28T22:00"), keepRunning = true, userStopped = false))
        assertFalse(Schedule.runNow(ist("2026-12-28T22:00"), keepRunning = true, userStopped = true))
        assertTrue(Schedule.runNow(ist("2026-12-29T10:00"), keepRunning = false, userStopped = false))
        assertFalse(Schedule.runNow(ist("2026-12-29T15:45"), keepRunning = false, userStopped = false))
        assertFalse(Schedule.runNow(ist("2027-01-02T10:00"), keepRunning = false, userStopped = false))
    }

    @Test
    fun stopAfterCloseStopsOnlyOutsideTheSessionAndOnlyWithTheAppClosed() {
        assertFalse(Schedule.stopNow(ist("2026-12-29T16:00"), keepRunning = true, screenOpen = false))
        assertFalse(Schedule.stopNow(ist("2026-12-29T15:44"), keepRunning = false, screenOpen = false))
        assertTrue(Schedule.stopNow(ist("2026-12-29T15:45"), keepRunning = false, screenOpen = false))
        assertFalse(Schedule.stopNow(ist("2026-12-29T15:45"), keepRunning = false, screenOpen = true))
        assertTrue(Schedule.stopNow(ist("2027-01-02T11:00"), keepRunning = false, screenOpen = false))
        assertTrue(Schedule.stopNow(ist("2026-12-29T08:29"), keepRunning = false, screenOpen = false))
    }

    @Test
    fun theLoginReminderRunsFrom0830UntilThePreOpenStopsTakingOrders() {
        assertFalse(Schedule.loginWindow(ist("2026-12-29T08:29")))
        assertTrue(Schedule.loginWindow(ist("2026-12-29T08:30")))
        assertTrue(Schedule.loginWindow(ist("2026-12-29T09:06")))
        assertFalse(Schedule.loginWindow(ist("2026-12-29T09:07")))
        assertFalse(Schedule.loginWindow(ist("2027-01-02T08:45")))  // a Saturday
    }
}
