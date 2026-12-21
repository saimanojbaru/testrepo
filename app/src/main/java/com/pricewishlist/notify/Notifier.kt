package com.pricewishlist.notify

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.pricewishlist.MainActivity
import com.pricewishlist.data.Item
import com.pricewishlist.domain.Decision
import java.text.NumberFormat
import java.util.Locale

const val EXTRA_ITEM_ID = "item_id"
const val ALERT_CHANNEL_ID = "price_alerts"
private const val ALERT_CHANNEL_NAME = "Price alerts"
private const val MAX_FRACTION_DIGITS = 2

interface Notifier {
    fun priceAlert(item: Item, decision: Decision)
}

/** "₹1,299" style text with Indian digit grouping. */
fun formatRupees(price: Double): String {
    val format = NumberFormat.getNumberInstance(Locale.forLanguageTag("en-IN"))
    format.maximumFractionDigits = MAX_FRACTION_DIGITS
    return "₹" + format.format(price)
}

/** Notification body for an alert decision, or null when the decision is not an alert. */
fun alertText(decision: Decision): String? = when (decision) {
    is Decision.NewLow -> "New lowest price: ${formatRupees(decision.price)}"
    is Decision.TargetHit -> "Hit your target: ${formatRupees(decision.price)}"
    else -> null
}

class AndroidNotifier(private val context: Context) : Notifier {
    override fun priceAlert(item: Item, decision: Decision) {
        val text = alertText(decision) ?: return
        if (!canNotify()) return
        ensureChannel()
        val open = Intent(context, MainActivity::class.java)
            .putExtra(EXTRA_ITEM_ID, item.id)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val pending = PendingIntent.getActivity(
            context,
            item.id.toInt(),
            open,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val notification = NotificationCompat.Builder(context, ALERT_CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(item.title)
            .setContentText(text)
            .setContentIntent(pending)
            .setAutoCancel(true)
            .build()
        NotificationManagerCompat.from(context).notify(item.id.toInt(), notification)
    }

    private fun canNotify(): Boolean =
        Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED

    private fun ensureChannel() {
        val manager = context.getSystemService(NotificationManager::class.java)
        val channel = NotificationChannel(
            ALERT_CHANNEL_ID,
            ALERT_CHANNEL_NAME,
            NotificationManager.IMPORTANCE_DEFAULT,
        )
        manager.createNotificationChannel(channel)
    }
}
