package com.pricewishlist.work

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.pricewishlist.AppContainer
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive

/** Checks every wishlist item. Always succeeds: failed checks are recorded, not retried aggressively. */
class PriceCheckWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        try {
            AppContainer.get(applicationContext).repository.checkAll()
        } catch (e: Exception) {
            // Rethrows only if this coroutine was genuinely cancelled; anything else is not retried.
            currentCoroutineContext().ensureActive()
        }
        return Result.success()
    }
}
