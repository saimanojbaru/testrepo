package com.obscan.app

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import androidx.core.content.IntentCompat

/**
 * Hears how an install session ended ([Updater.commit]). Not exported: only Android's package installer, through
 * the app's own PendingIntent, reaches it. Success arrives in the new version's process, after the old one closed.
 */
class UpdateReceiver : BroadcastReceiver() {
    companion object {
        const val ACTION = "com.obscan.app.UPDATE_STATUS"
    }

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION) return
        when (val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                val confirm = IntentCompat.getParcelableExtra(intent, Intent.EXTRA_INTENT, Intent::class.java)
                if (confirm == null) {
                    Updater.onFailed(context, status, "Android sent no confirm screen")
                } else {
                    Updater.onConfirm(context, confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                }
            }
            PackageInstaller.STATUS_SUCCESS -> Updater.onInstalled(context)
            else -> Updater.onFailed(context, status, intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE))
        }
    }
}
