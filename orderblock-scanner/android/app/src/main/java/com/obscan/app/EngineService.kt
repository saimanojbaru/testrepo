package com.obscan.app

import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.util.Log
import java.util.concurrent.Executors

/**
 * Keeps the scanner alive while the screen is off: a foreground service (with its ongoing
 * notification) plus a partial wake lock so the CPU keeps processing ticks.
 */
class EngineService : Service() {
    companion object {
        const val ACTION_STOP = "com.obscan.app.STOP"
        private const val TAG = "obscan"
        private const val STATUS_REFRESH_MS = 30_000L
        private const val WAKE_LOCK_MS = 10 * 60 * 60 * 1000L // longer than a trading day
    }

    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private var wakeLock: PowerManager.WakeLock? = null

    private val refresh = object : Runnable {
        override fun run() {
            worker.execute {
                val status = runCatching { Engine.statusLine() }.getOrDefault("running")
                Notifications.updateEngine(this@EngineService, status)
            }
            main.postDelayed(this, STATUS_REFRESH_MS)
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            shutdown()
            return START_NOT_STICKY
        }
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

    private fun acquireWakeLock() {
        if (wakeLock?.isHeld == true) return
        val power = getSystemService(POWER_SERVICE) as PowerManager
        wakeLock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "obscan:engine").apply {
            setReferenceCounted(false)
            acquire(WAKE_LOCK_MS)
        }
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
