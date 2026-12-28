package com.obscan.app

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicInteger

object Notifications {
    const val ENGINE_CHANNEL = "engine"
    const val ALERT_CHANNEL = "alerts"
    const val UPDATE_CHANNEL = "updates"
    const val REMIND_CHANNEL = "reminders"
    const val ENGINE_ID = 1
    private const val UPDATE_ID = 2
    private const val LOGIN_ID = 3
    private const val AUTO_RUN_ID = 4
    private const val LOGIN_REQUEST = 2
    private const val AUTO_RUN_REQUEST = 3
    private val nextAlertId = AtomicInteger(100)

    fun ensureChannels(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel(ENGINE_CHANNEL, context.getString(R.string.channel_engine),
                NotificationManager.IMPORTANCE_LOW)
        )
        manager.createNotificationChannel(
            NotificationChannel(ALERT_CHANNEL, context.getString(R.string.channel_alerts),
                NotificationManager.IMPORTANCE_HIGH).apply { enableVibration(true) }
        )
        manager.createNotificationChannel(
            NotificationChannel(UPDATE_CHANNEL, context.getString(R.string.channel_updates),
                NotificationManager.IMPORTANCE_DEFAULT)
        )
        manager.createNotificationChannel(
            NotificationChannel(REMIND_CHANNEL, context.getString(R.string.channel_reminders),
                NotificationManager.IMPORTANCE_HIGH)
        )
    }

    private fun openApp(context: Context): PendingIntent = PendingIntent.getActivity(
        context, 0, Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
    )

    /** Opens the app on Settings at [section]: one request code per section, so each keeps its own target. */
    private fun openSettings(context: Context, request: Int, section: String): PendingIntent =
        PendingIntent.getActivity(
            context, request,
            Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
                .putExtra(MainActivity.EXTRA_OPEN, section),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )

    fun engine(context: Context, status: String): Notification {
        val stop = PendingIntent.getService(
            context, 1, Intent(context, EngineService::class.java).setAction(EngineService.ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(context, ENGINE_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle(context.getString(R.string.app_name))
            .setContentText(status)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(openApp(context))
            .addAction(0, context.getString(R.string.action_stop), stop)
            .build()
    }

    fun updateEngine(context: Context, status: String) {
        post(context, ENGINE_ID, engine(context, status))
    }

    fun showAlert(context: Context, json: String) {
        val alert = runCatching { JSONObject(json) }.getOrNull() ?: return
        val tier = alert.optString("tier")
        val mark = when (tier) {
            "critical" -> "‼️ "
            "high" -> "❗ "
            else -> ""
        }
        // A digest and a strategy alert (the Signals tab) carry their own title; a zone alert is titled by its stock.
        val kind = alert.optString("kind")
        val digest = kind == "digest" || kind == "strategy"
        val title = if (digest) {
            "$mark${alert.optString("title")}"
        } else {
            "$mark${alert.optString("symbol")} · ${alert.optInt("tf")}m"
        }
        // A plan alert says why it got its tier (for grade A: the estimated result after costs).
        val why = alert.optString("why")
        val body = if (!digest && alert.has("plan") && why.isNotEmpty()) {
            "${alert.optString("text")}\n$why"
        } else {
            alert.optString("text")
        }
        // A plan alert leads with the plan in plain words ("Buy idea: get in near ..."), the line a newcomer
        // can act on, so it is what the collapsed notification shows.
        val plain = alert.optString("plain")
        val text = if (!digest && plain.isNotEmpty()) "$plain\n$body" else body
        // Only the tiers the user should act on now may interrupt; the rest arrive quietly.
        val loud = tier == "critical" || tier == "high"
        val notification = NotificationCompat.Builder(context, ALERT_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setPriority(if (loud) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT)
            .setCategory(if (loud) NotificationCompat.CATEGORY_ALARM else NotificationCompat.CATEGORY_STATUS)
            .setSilent(!loud)
            .setAutoCancel(true)
            .setContentIntent(openApp(context))
            .build()
        post(context, nextAlertId.incrementAndGet(), notification)
    }

    /** After an in-app update: the old app closed, and the scanner starts again only when the app is opened. */
    fun updated(context: Context, version: String) {
        val notification = NotificationCompat.Builder(context, UPDATE_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle(context.getString(R.string.update_done_title, version))
            .setContentText(context.getString(R.string.update_done_body))
            .setAutoCancel(true)
            .setContentIntent(openApp(context))
            .build()
        post(context, UPDATE_ID, notification)
    }

    /** Auto-run, 08:30-09:07 on a session day: the broker's token expired overnight, and no app may log in for you. */
    fun loginReminder(context: Context, broker: String) {
        val name = if (broker == "kite") "Zerodha Kite" else "Upstox"
        val text = context.getString(R.string.login_body)
        val notification = NotificationCompat.Builder(context, REMIND_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle(context.getString(R.string.login_title, name))
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .setAutoCancel(true)
            .setContentIntent(openSettings(context, LOGIN_REQUEST, MainActivity.OPEN_LOGIN))
            .build()
        post(context, LOGIN_ID, notification)
    }

    fun cancelLoginReminder(context: Context) {
        NotificationManagerCompat.from(context).cancel(LOGIN_ID)
    }

    /** Auto-run rang but Android would not let the scanner start from the background. */
    fun autoRunBlocked(context: Context) {
        val text = context.getString(R.string.auto_blocked_body)
        val notification = NotificationCompat.Builder(context, REMIND_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle(context.getString(R.string.auto_blocked_title))
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .setAutoCancel(true)
            .setContentIntent(openSettings(context, AUTO_RUN_REQUEST, MainActivity.OPEN_AUTO_RUN))
            .build()
        post(context, AUTO_RUN_ID, notification)
    }

    /** Posts only if notifications are allowed; the user can revoke that at any moment. */
    private fun post(context: Context, id: Int, notification: Notification) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            return
        }
        try {
            NotificationManagerCompat.from(context).notify(id, notification)
        } catch (e: SecurityException) {
            Log.w("obscan", "notification permission was revoked", e)
        }
    }
}
