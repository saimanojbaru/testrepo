package com.pricewishlist

import android.content.Context
import android.content.Intent
import androidx.room.Room
import androidx.test.core.app.ActivityScenario
import androidx.test.core.app.ApplicationProvider
import androidx.work.testing.WorkManagerTestInitHelper
import com.pricewishlist.data.AppDatabase
import com.pricewishlist.data.WishlistRepository
import com.pricewishlist.notify.EXTRA_ITEM_ID
import com.pricewishlist.sites.SiteRegistry
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import android.os.Looper

@RunWith(RobolectricTestRunner::class)
class MainActivityIntentTest {
    private val context = ApplicationProvider.getApplicationContext<Context>()
    private lateinit var db: AppDatabase

    @Before
    fun setUp() {
        WorkManagerTestInitHelper.initializeTestWorkManager(context)
        db = Room.inMemoryDatabaseBuilder(context, AppDatabase::class.java).allowMainThreadQueries().build()
        val notifier = FakeNotifier()
        AppContainer.testOverride = AppDependencies(
            WishlistRepository(db, SiteRegistry(listOf(FakeSitePlugin())), notifier, FakeResolver()), notifier,
        )
    }

    @After
    fun tearDown() {
        AppContainer.testOverride = null
        db.close()
    }

    private fun routeAfter(intent: Intent): Pair<String?, String?> {
        var route: String? = null
        var arg: String? = null
        ActivityScenario.launch(MainActivity::class.java).let { scenario ->  // not closed: close() blocks under paused Robolectric looper
            scenario.onActivity { it.onNewIntentForTest(intent) }
            shadowOf(Looper.getMainLooper()).idle()
            scenario.onActivity {
                val entry = it.navController!!.currentBackStackEntry
                route = entry?.destination?.route
                arg = if (route?.startsWith("detail") == true) entry?.arguments?.getLong("id")?.toString() else entry?.arguments?.getString("url")
            }
        }
        return route to arg
    }

    @Test
    fun newIntentWithItemIdOpensDetailWhileAppIsRunning() {
        val intent = Intent(context, MainActivity::class.java).putExtra(EXTRA_ITEM_ID, 42L)

        assertEquals("detail/{id}" to "42", routeAfter(intent))
    }

    @Test
    fun newSendIntentOpensAddScreenPrefilledWhileAppIsRunning() {
        val intent = Intent(Intent.ACTION_SEND).setType("text/plain")
            .putExtra(Intent.EXTRA_TEXT, "Look https://www.amazon.in/dp/B0ABC12345?ref=x thanks")

        assertEquals("add?prefill={url}" to "https://www.amazon.in/dp/B0ABC12345?ref=x", routeAfter(intent))
    }
}
