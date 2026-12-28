package com.obscan.app

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.PowerManager
import android.util.Log
import androidx.core.app.AlarmManagerCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.content.edit
import org.json.JSONObject

/**
 * Settings, Auto-run (0.22.0): the scanner starts by itself at 08:30 on trading days ([Schedule]), again after the
 * phone restarts or the app updates, and reminds the user to log in to the broker before 09:00, which no app can do
 * for them: broker tokens expire every night. The choices live here, on the phone, beside the alarm; the engine and
 * its rules never read them.
 */
object AutoRun {
    const val ACTION_ALARM = "com.obscan.app.AUTO_RUN"
    private const val TAG = "obscan"
    private const val PREFS = "autorun"
    private const val ON = "on"
    private const val KEEP = "keep_running"
    private const val STOPPED = "user_stopped"
    private const val REMINDED = "reminded_day"
    private const val NEXT = "next_start"
    private const val EXACT = "exact"
    private const val ALARM_REQUEST = 7

    /** An app screen is showing (MainActivity between onStart and onStop). */
    @Volatile
    var screenOpen = false

    private fun prefs(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun enabled(context: Context): Boolean = prefs(context).getBoolean(ON, true)

    /** Keep running after 15:45 (the default): the night's NSE filings are read, so the next session counts. */
    fun keepRunning(context: Context): Boolean = prefs(context).getBoolean(KEEP, true)

    fun userStopped(context: Context): Boolean = prefs(context).getBoolean(STOPPED, false)

    /** The Stop button sets it; any start clears it. A stopped scanner stays stopped until the next session's 08:30. */
    fun setUserStopped(context: Context, stopped: Boolean) {
        if (userStopped(context) != stopped) prefs(context).edit { putBoolean(STOPPED, stopped) }
    }

    /** Whether the scanner should stop now: only with Auto-run's "Stop after 15:45" ([Schedule.stopNow]). */
    fun mayStop(context: Context, nowMs: Long): Boolean =
        enabled(context) && Schedule.stopNow(nowMs, keepRunning(context), screenOpen)

    fun configure(context: Context, on: Boolean, keep: Boolean) {
        prefs(context).edit { putBoolean(ON, on).putBoolean(KEEP, keep) }
        schedule(context)
    }

    private fun alarmIntent(context: Context): PendingIntent = PendingIntent.getBroadcast(
        context, ALARM_REQUEST, Intent(context, AutoRunReceiver::class.java).setAction(ACTION_ALARM),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
    )

    fun exactAllowed(context: Context): Boolean {
        val alarms = context.getSystemService(AlarmManager::class.java) ?: return false
        return Build.VERSION.SDK_INT < Build.VERSION_CODES.S || alarms.canScheduleExactAlarms()
    }

    fun batteryExempt(context: Context): Boolean {
        val power = context.getSystemService(PowerManager::class.java) ?: return false
        return power.isIgnoringBatteryOptimizations(context.packageName)
    }

    /** Sets (or, with Auto-run off, cancels) the alarm for the next 08:30. Safe to call again: it replaces itself. */
    fun schedule(context: Context) {
        val alarms = context.getSystemService(AlarmManager::class.java) ?: return
        val pending = alarmIntent(context)
        if (!enabled(context)) {
            alarms.cancel(pending)
            prefs(context).edit { remove(NEXT) }
            return
        }
        val at = Schedule.nextStart(System.currentTimeMillis())
        // An exact alarm may start the scanner's foreground service from the background (Android 12+); an inexact
        // one may ring late and is not allowed to, unless the app runs without battery restrictions.
        val exact = exactAllowed(context) && try {
            AlarmManagerCompat.setExactAndAllowWhileIdle(alarms, AlarmManager.RTC_WAKEUP, at, pending)
            true
        } catch (e: SecurityException) {
            Log.w(TAG, "exact alarms not allowed", e)
            false
        }
        if (!exact) AlarmManagerCompat.setAndAllowWhileIdle(alarms, AlarmManager.RTC_WAKEUP, at, pending)
        prefs(context).edit { putLong(NEXT, at).putBoolean(EXACT, exact) }
    }

    /** Starts the scanner's service from the background (alarm, boot, update). If Android refuses, says so. */
    fun startEngine(context: Context): Boolean = try {
        ContextCompat.startForegroundService(
            context, Intent(context, EngineService::class.java).setAction(EngineService.ACTION_AUTO)
        )
        true
    } catch (e: RuntimeException) {  // Android 12+: ForegroundServiceStartNotAllowedException, an IllegalStateException
        Log.w(TAG, "auto-run could not start the scanner", e)
        Notifications.autoRunBlocked(context)
        false
    }

    /** From the scanner's service, 08:30-09:07 on a session day: [broker] needs a login (or "" when none does). */
    fun remindLogin(context: Context, broker: String, day: Long) {
        if (broker.isEmpty()) {
            Notifications.cancelLoginReminder(context)
            return
        }
        if (prefs(context).getLong(REMINDED, -1) == day) return
        prefs(context).edit { putLong(REMINDED, day) }
        Notifications.loginReminder(context, broker)
    }

    /** Settings, Auto-run (autorun.js): the choices, the next start and what Android allows. */
    fun state(context: Context): String = JSONObject()
        .put("on", enabled(context))
        .put("keep", keepRunning(context))
        .put("next", prefs(context).getLong(NEXT, 0))
        .put("exact", exactAllowed(context))
        .put("battery", batteryExempt(context))
        .put("notify", NotificationManagerCompat.from(context).areNotificationsEnabled())
        .put("stopped", userStopped(context))
        .toString()
}

/**
 * The 08:30 alarm, the phone's restart and this app's own update. Not exported: the alarm is the app's own
 * PendingIntent, and the two others are protected broadcasts only Android sends.
 */
class AutoRunReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val now = System.currentTimeMillis()
        val start = when (intent.action) {
            AutoRun.ACTION_ALARM ->
                Schedule.startOnAlarm(now, AutoRun.keepRunning(context), AutoRun.userStopped(context))
            Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED ->
                Schedule.runNow(now, AutoRun.keepRunning(context), AutoRun.userStopped(context))
            else -> return
        }
        // First the start, while the alarm's or the broadcast's leave to start a foreground service lasts.
        if (start && AutoRun.enabled(context)) AutoRun.startEngine(context)
        AutoRun.schedule(context)  // then the next 08:30
    }
}
