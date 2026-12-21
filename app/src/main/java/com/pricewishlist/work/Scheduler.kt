package com.pricewishlist.work

import android.content.Context
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import java.util.concurrent.TimeUnit

const val PRICE_CHECK_WORK_NAME = "price-check"
const val PRICE_CHECK_NOW_WORK_NAME = "price-check-now"
private val ALLOWED_INTERVAL_HOURS = setOf(12, 24)

object Scheduler {
    fun schedule(context: Context, hours: Int) {
        require(hours in ALLOWED_INTERVAL_HOURS) { "hours must be 12 or 24, was $hours" }
        val request = PeriodicWorkRequestBuilder<PriceCheckWorker>(hours.toLong(), TimeUnit.HOURS)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .build()
        WorkManager.getInstance(context)
            .enqueueUniquePeriodicWork(PRICE_CHECK_WORK_NAME, ExistingPeriodicWorkPolicy.UPDATE, request)
    }

    /**
     * Runs one price check right away. Unique + KEEP: tapping "Check now" while a check is already
     * queued or running does not start a second one.
     */
    fun checkNow(context: Context) {
        val request = OneTimeWorkRequestBuilder<PriceCheckWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .build()
        WorkManager.getInstance(context)
            .enqueueUniqueWork(PRICE_CHECK_NOW_WORK_NAME, ExistingWorkPolicy.KEEP, request)
    }
}
