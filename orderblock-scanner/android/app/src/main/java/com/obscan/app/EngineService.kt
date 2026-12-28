package com.obscan.app

import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import java.util.concurrent.Executors

/**
 * Keeps the scanner alive while the screen is off: a foreground service (with its ongoing
 * notification) plus a partial wake lock so the CPU keeps processing ticks and, at night, keeps reading the NSE
 * filings the Signals rules check. Settings, Auto-run ([AutoRun]) starts it at 08:30 on trading days, reminds the
 * user to log in to the broker before 09:00, and with "Stop after 15:45" stops it outside market hours.
 */
class EngineService : Service() {
    companion object {
        const val ACTION_STOP = "com.obscan.app.STOP"
        /** Started by Auto-run (the 08:30 alarm, the phone's restart, the app's update), not from the app. */
        const val ACTION_AUTO = "com.obscan.app.AUTO_START"
        private const val TAG = "obscan"
        private const val STATUS_REFRESH_MS = 30_000L
        private const val WAKE_LOCK_MS = 10 * 60 * 60 * 1000L  // a safety cap: renewed every hour while it runs
        private const val WAKE_RENEW_MS = 60 * 60 * 1000L
        private const val LOGIN_CHECK_MS = 60_000L
    }

    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private var wakeLock: PowerManager.WakeLock? = null
    private var wakeLockAt = 0L
    private var loginCheckedAt = 0L

    /** Settings, Tools is fetching expired option history (asked on the worker: Python never runs on main). */
    @Volatile
    private var fetching = false

    private val refresh = object : Runnable {
        override fun run() {
            worker.execute {
                val status = runCatching { Engine.statusLine() }.getOrDefault("running")
                Notifications.updateEngine(this@EngineService, status)
                fetching = runCatching { Engine.busy() }.getOrDefault(false)
                checkLogin()
            }
            // "Stop after 15:45" waits while expired history is being fetched: that runs only outside market hours.
            if (!fetching && AutoRun.mayStop(this@EngineService, System.currentTimeMillis())) {
                Log.i(TAG, "auto-run: stopping outside market hours")
                shutdown()
                return
            }
            acquireWakeLock()
            main.postDelayed(this, STATUS_REFRESH_MS)
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            AutoRun.setUserStopped(this, true)  // Auto-run leaves it stopped until the next session's 08:30
            shutdown()
            return START_NOT_STICKY
        }
        AutoRun.setUserStopped(this, false)
        val notification = Notifications.engine(this, "Starting…")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(Notifications.ENGINE_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(Notifications.ENGINE_ID, notification)
        }
        acquireWakeLock()
        worker.execute {
            try {
                Engine.start(this, EngineListener(applicationContext))
            } catch (e: Exception) {
                Log.e(TAG, "engine failed to start", e)
            }
            main.removeCallbacks(refresh)
            main.post(refresh)
        }
        return START_STICKY
    }

    /** Held while the scanner runs, renewed every hour; the 10-hour cap only matters if the service hangs. */
    private fun acquireWakeLock() {
        val lock = wakeLock ?: (getSystemService(POWER_SERVICE) as PowerManager)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "obscan:engine")
            .apply { setReferenceCounted(false) }
            .also { wakeLock = it }
        val now = SystemClock.elapsedRealtime()
        if (lock.isHeld && now - wakeLockAt < WAKE_RENEW_MS) return
        lock.acquire(WAKE_LOCK_MS)
        wakeLockAt = now
    }

    /** 08:30-09:07 on a session day, with no app screen open: remind once to log in if the broker needs it. */
    private fun checkLogin() {
        val now = System.currentTimeMillis()
        if (!AutoRun.enabled(this) || !Schedule.loginWindow(now) || AutoRun.screenOpen) return
        if (now - loginCheckedAt < LOGIN_CHECK_MS) return
        loginCheckedAt = now
        val broker = runCatching { Engine.loginNeeded() }.getOrDefault("")
        AutoRun.remindLogin(this, broker, Schedule.istDay(now))
    }

    private fun shutdown() {
        main.removeCallbacks(refresh)
        worker.execute { runCatching { Engine.stop() } }
        wakeLock?.let { if (it.isHeld) it.release() }
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        main.removeCallbacks(refresh)
        wakeLock?.let { if (it.isHeld) it.release() }
        worker.shutdown()
        super.onDestroy()
    }
}
