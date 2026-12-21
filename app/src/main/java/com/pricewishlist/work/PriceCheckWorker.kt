package com.pricewishlist.work

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.pricewishlist.AppContainer

/** Checks every wishlist item. Always succeeds: failed checks are recorded, not retried aggressively. */
class PriceCheckWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        AppContainer.get(applicationContext).repository.checkAll()
        return Result.success()
    }
}
