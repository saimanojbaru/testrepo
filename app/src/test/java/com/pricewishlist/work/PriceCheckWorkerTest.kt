package com.pricewishlist.work

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.work.ListenableWorker
import androidx.work.testing.TestListenableWorkerBuilder
import com.pricewishlist.AppContainer
import com.pricewishlist.AppDependencies
import com.pricewishlist.FakeNotifier
import com.pricewishlist.FakeResolver
import com.pricewishlist.FakeSitePlugin
import com.pricewishlist.data.AddResult
import com.pricewishlist.data.AppDatabase
import com.pricewishlist.data.WishlistRepository
import com.pricewishlist.priced
import com.pricewishlist.sites.SiteRegistry
import androidx.work.WorkInfo
import androidx.work.WorkManager
import androidx.work.testing.WorkManagerTestInitHelper
import java.net.UnknownHostException
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

private const val URL = "https://www.fake.test/p/1"

@RunWith(RobolectricTestRunner::class)
class PriceCheckWorkerTest {
    private val context = ApplicationProvider.getApplicationContext<Context>()
    private lateinit var db: AppDatabase
    private val plugin = FakeSitePlugin()
    private val notifier = FakeNotifier()
    private lateinit var repo: WishlistRepository

    @Before
    fun setUp() {
        db = Room.inMemoryDatabaseBuilder(context, AppDatabase::class.java).allowMainThreadQueries().build()
        repo = WishlistRepository(db, SiteRegistry(listOf(plugin)), notifier, FakeResolver())
        AppContainer.testOverride = AppDependencies(repo, notifier)
    }

    @After
    fun tearDown() {
        AppContainer.testOverride = null
        db.close()
    }

    @Test
    fun workerChecksItemsAndAlerts() = runBlocking {
        plugin.enqueue(URL, priced(1000.0))
        val id = (repo.addFromUrl(URL) as AddResult.Added).id
        plugin.responses[URL] = ArrayDeque(listOf(priced(800.0)))

        val result = TestListenableWorkerBuilder<PriceCheckWorker>(context).build().doWork()

        assertEquals(ListenableWorker.Result.success(), result)
        assertEquals(800.0, db.priceDao().lastSuccessful(id)?.price)
        assertEquals(1, notifier.alerts.size)
    }

    @Test
    fun workerReturnsSuccessEvenWhenEveryFetchFails() = runBlocking {
        plugin.enqueue(URL, priced(1000.0))
        repo.addFromUrl(URL)
        plugin.responses[URL] = ArrayDeque(listOf<Any>(UnknownHostException("offline")))

        val result = TestListenableWorkerBuilder<PriceCheckWorker>(context).build().doWork()

        assertEquals(ListenableWorker.Result.success(), result)
    }

    @Test
    fun schedulerRejectsOtherIntervals() {
        for (hours in listOf(0, 1, 6, 48)) {
            try {
                Scheduler.schedule(context, hours)
                throw AssertionError("expected IllegalArgumentException for $hours")
            } catch (expected: IllegalArgumentException) {
                // ok
            }
        }
    }

    @Test
    fun workerReturnsSuccessWhenRepositoryThrows() = runBlocking {
        db.close()

        val result = TestListenableWorkerBuilder<PriceCheckWorker>(context).build().doWork()

        assertEquals(ListenableWorker.Result.success(), result)
    }

    @Test
    fun schedulerEnqueuesUniquePeriodicWork() {
        WorkManagerTestInitHelper.initializeTestWorkManager(context)
        Scheduler.schedule(context, 12)
        Scheduler.schedule(context, 24)

        val infos = WorkManager.getInstance(context).getWorkInfosForUniqueWork("price-check").get()

        assertEquals(1, infos.size)
        assertEquals(WorkInfo.State.ENQUEUED, infos[0].state)
    }

    @Test
    fun checkNowEnqueuesOneUniqueWorkEvenWhenCalledTwice() {
        WorkManagerTestInitHelper.initializeTestWorkManager(context)
        Scheduler.checkNow(context)
        Scheduler.checkNow(context)

        val infos = WorkManager.getInstance(context).getWorkInfosForUniqueWork("price-check-now").get()

        assertEquals(1, infos.size)
    }
}
