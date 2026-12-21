package com.pricewishlist.work

import android.content.Context
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import java.util.concurrent.TimeUnit

const val PRICE_CHECK_WORK_NAME = "price-check"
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
}
