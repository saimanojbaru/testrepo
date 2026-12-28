package com.obscan.app

import java.util.Calendar
import java.util.TimeZone

/**
 * Settings, Auto-run: when the scanner starts by itself and when it may stop. Pure arithmetic on Indian Standard
 * Time (UTC+05:30, no daylight saving), free of Android so the unit tests run on the JVM.
 *
 * The Signals rules count a session only when the app read NSE's filings without a gap from 15:30 the session
 * before, and NSE's feed lists only its latest 120 filings (under an hour of an evening's), so a scanner stopped
 * overnight leaves a gap. By default it keeps running once started; stopping after 15:45 is the battery-saving
 * choice, and it costs the next morning's Signals count.
 */
object Schedule {
    private const val MINUTE_MS = 60_000L
    const val DAY_MS = 86_400_000L
    const val IST_OFFSET_MS = 330 * MINUTE_MS
    /** 08:30 in India: the warm-up is done and there is time to log in to the broker before the 09:00 pre-open. */
    const val START_MIN = 8 * 60 + 30
    /** 09:07: the pre-open stops taking orders, the Signals rules' cut-off. A login after it is too late for them. */
    const val ORDERS_SHUT_MIN = 9 * 60 + 7
    /** 15:45: after the 15:14 exits, the 15:29 prices, the 15:30 close and the option-chain recorder's last row. */
    const val CLOSE_MIN = 15 * 60 + 45

    /** Exchange holidays on fixed dates, as month * 100 + day: obscan/calendar.py's FIXED_HOLIDAYS
     *  (tests/test_autorun.py keeps the two equal). Festival holidays move every year and are not known here. */
    val FIXED_HOLIDAYS = setOf(126, 414, 501, 815, 1002, 1225)

    private val UTC: TimeZone = TimeZone.getTimeZone("UTC")

    /** Days since 1 Jan 1970, in India. */
    fun istDay(epochMs: Long): Long = Math.floorDiv(epochMs + IST_OFFSET_MS, DAY_MS)

    /** Minutes since midnight, in India. */
    fun istMinute(epochMs: Long): Int = (Math.floorMod(epochMs + IST_OFFSET_MS, DAY_MS) / MINUTE_MS).toInt()

    /** A weekday that is not a fixed-date exchange holiday, as obscan/calendar.py's is_session. */
    fun isSession(day: Long): Boolean {
        val date = Calendar.getInstance(UTC).apply { timeInMillis = day * DAY_MS }
        val weekday = date.get(Calendar.DAY_OF_WEEK)
        if (weekday == Calendar.SATURDAY || weekday == Calendar.SUNDAY) return false
        return (date.get(Calendar.MONTH) + 1) * 100 + date.get(Calendar.DAY_OF_MONTH) !in FIXED_HOLIDAYS
    }

    /** The next 08:30 in India after [nowMs]: the daily alarm. */
    fun nextStart(nowMs: Long): Long {
        val today = istDay(nowMs) * DAY_MS - IST_OFFSET_MS + START_MIN * MINUTE_MS
        return if (today > nowMs) today else today + DAY_MS
    }

    /** From 08:30 to 15:45 on a session day. */
    fun inSession(nowMs: Long): Boolean = isSession(istDay(nowMs)) && istMinute(nowMs) in START_MIN until CLOSE_MIN

    /** The 08:30 alarm starts the scanner on a session day; on any other day only when it is to keep running and
     *  the user did not stop it (it was closed by Android, not by the Stop button). */
    fun startOnAlarm(nowMs: Long, keepRunning: Boolean, userStopped: Boolean): Boolean =
        isSession(istDay(nowMs)) || (keepRunning && !userStopped)

    /** After the phone restarts or the app updates: start again if the scanner would be running now. */
    fun runNow(nowMs: Long, keepRunning: Boolean, userStopped: Boolean): Boolean =
        !userStopped && (keepRunning || inSession(nowMs))

    /** "Stop after 15:45": outside 08:30-15:45 on a session day the scanner runs only while the app is open. */
    fun stopNow(nowMs: Long, keepRunning: Boolean, screenOpen: Boolean): Boolean =
        !keepRunning && !screenOpen && !inSession(nowMs)

    /** From 08:30 to 09:07 on a session day: a broker login now still catches the pre-open. */
    fun loginWindow(nowMs: Long): Boolean =
        isSession(istDay(nowMs)) && istMinute(nowMs) in START_MIN until ORDERS_SHUT_MIN
}
