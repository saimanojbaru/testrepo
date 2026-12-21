package com.pricewishlist.ui

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.pricewishlist.FakeNotifier
import com.pricewishlist.FakeResolver
import com.pricewishlist.data.AppDatabase
import com.pricewishlist.data.Item
import com.pricewishlist.data.PricePoint
import com.pricewishlist.data.WishlistRepository
import com.pricewishlist.sites.PriceResult
import com.pricewishlist.sites.SearchResult
import com.pricewishlist.sites.SitePlugin
import com.pricewishlist.sites.SiteRegistry
import java.net.UnknownHostException
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.last
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

private class StubSite(
    override val id: String,
    private val searchResults: List<SearchResult> = emptyList(),
    private val failure: Exception? = null,
) : SitePlugin {
    val searchCalls = AtomicInteger()
    override val displayName = id.replaceFirstChar { it.uppercase() }
    override fun matches(url: String) = false
    override fun normalizeUrl(url: String) = url
    override suspend fun search(query: String): List<SearchResult> {
        searchCalls.incrementAndGet()
        failure?.let { throw it }
        return searchResults
    }
    override suspend fun fetchPrice(url: String) = PriceResult(price = null, error = "unused")
}

@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
class WishlistViewModelTest {
    private lateinit var db: AppDatabase
    private val dispatcher = UnconfinedTestDispatcher()
    private val good = StubSite("amazon", listOf(SearchResult("Phone", "https://a.test/1", null, 999.0)))
    private val bad = StubSite("flipkart", failure = UnknownHostException("offline"))
    private lateinit var viewModel: WishlistViewModel

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        val context = ApplicationProvider.getApplicationContext<Context>()
        db = Room.inMemoryDatabaseBuilder(context, AppDatabase::class.java).allowMainThreadQueries().build()
        val registry = SiteRegistry(listOf(good, bad))
        val repo = WishlistRepository(db, registry, FakeNotifier(), FakeResolver())
        viewModel = WishlistViewModel(repo, registry, dispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
        db.close()
    }

    private suspend fun insertItem(vararg prices: Double?): Long {
        val id = db.itemDao().insert(
            Item(title = "Thing", url = "https://a.test/${prices.size}-${prices.sumOf { it ?: 1.0 }}", site = "amazon",
                imageUrl = null, targetPrice = null, needsVerification = false, lastAlertedPrice = null, addedAt = 1),
        )
        prices.forEachIndexed { i, p ->
            db.priceDao().insert(PricePoint(itemId = id, price = p, currency = "INR", timestamp = 10L + i, error = if (p == null) "boom" else null))
        }
        return id
    }

    private suspend fun firstRow() = viewModel.items.first { !it.isNullOrEmpty() }!!.first()

    @Test
    fun itemRowShowsCurrentAndLowest() = runBlocking {
        insertItem(1299.0, 1099.0, 1199.0)

        val row = firstRow()

        assertEquals(1199.0, row.current!!, 0.0)
        assertEquals(1099.0, row.lowest!!, 0.0)
        assertFalse(row.priceUnavailable)
    }

    @Test
    fun failedLatestCheckShowsPriceUnavailable() = runBlocking {
        insertItem(1299.0, null)

        val row = firstRow()

        assertTrue(row.priceUnavailable)
        assertEquals(1299.0, row.current!!, 0.0)
    }

    @Test
    fun trendReflectsLastTwoPrices() {
        fun trend(vararg p: Double?) = buildRow(
            Item(1, "t", "u", "s", null, null, false, null, 0),
            p.mapIndexed { i, v -> PricePoint(itemId = 1, price = v, currency = "INR", timestamp = i.toLong(), error = null) },
        ).trend

        assertEquals(Trend.DOWN, trend(1000.0, 900.0))
        assertEquals(Trend.UP, trend(900.0, 1000.0))
        assertEquals(Trend.FLAT, trend(900.0, 900.0))
        assertEquals(Trend.UNKNOWN, trend(900.0))
        assertEquals(Trend.DOWN, trend(1000.0, 900.0, null))
    }

    @Test
    fun oneSiteFailingDoesNotHideOthersInSearch() = runBlocking {
        val state = viewModel.search("phone").last()

        assertFalse(state.loading)
        assertEquals(2, state.results.size)
        assertEquals(1, state.results.first { it.site == "amazon" }.results.size)
        assertNull(state.results.first { it.site == "amazon" }.error)
        val failed = state.results.first { it.site == "flipkart" }
        assertTrue(failed.results.isEmpty())
        assertEquals("offline", failed.error)
    }

    @Test
    fun blankSearchMakesNoNetworkCalls() = runBlocking {
        val state = viewModel.search("   ").last()

        assertTrue(state.results.isEmpty())
        assertFalse(state.loading)
        assertEquals(0, good.searchCalls.get() + bad.searchCalls.get())
    }

    @Test
    fun sharedTextWithUrlPrefillsAddScreen() {
        assertEquals(
            "https://www.amazon.in/dp/B0ABC12345?ref=x",
            extractFirstUrl("Check this out https://www.amazon.in/dp/B0ABC12345?ref=x thanks"),
        )
        assertEquals("https://amzn.to/abc", extractFirstUrl("look (https://amzn.to/abc)."))
        assertNull(extractFirstUrl("no link here"))
    }

    @Test
    fun itemsAreNullUntilFirstDatabaseEmission() = runBlocking {
        val loaded = viewModel.items.first { it != null }

        assertEquals(emptyList<ItemRow>(), loaded)
    }

    @Test
    fun missingItemEmitsNull() = runBlocking {
        assertNull(viewModel.item(999L).first())
    }

    @Test
    fun postedMessageIsDeliveredOnceToTheWishlist() = runBlocking {
        viewModel.postMessage("Added")

        assertEquals("Added", viewModel.messages.first())
    }

    @Test
    fun searchRunsAllPluginsInParallel() = runBlocking {
        val gate = CompletableDeferred<Unit>()
        val started = AtomicInteger()
        val sites = listOf("a", "b").map { GatedSite(it, gate, started, expected = 2) }
        val registry = SiteRegistry(sites)
        val vm = WishlistViewModel(WishlistRepository(db, registry, FakeNotifier(), FakeResolver()), registry, dispatcher)

        // A sequential implementation never starts the second site, so the gate never opens and this times out.
        val state = withTimeout(5_000) { vm.search("q").last() }

        assertEquals(2, state.results.size)
        assertFalse(state.loading)
    }

    @Test
    fun supersededSearchIsCancelled() = runBlocking {
        val site = HangingSite()
        val registry = SiteRegistry(listOf(site))
        val vm = WishlistViewModel(WishlistRepository(db, registry, FakeNotifier(), FakeResolver()), registry, dispatcher)

        val job = launch(dispatcher) { vm.search("q").collect { } }
        withTimeout(5_000) { site.started.await() }
        job.cancelAndJoin()

        assertTrue(site.cancelled)
    }

    @Test
    fun backupEmitsOneMessageAndIgnoresSecondTapWhileBusy() = runBlocking {
        val gate = CompletableDeferred<Unit>()
        val runs = AtomicInteger()
        viewModel.runBackup { runs.incrementAndGet(); gate.await(); "Exported 3 items" }
        assertTrue(viewModel.busy.value)

        viewModel.runBackup { runs.incrementAndGet(); "second" }
        gate.complete(Unit)

        assertEquals("Exported 3 items", withTimeout(5_000) { viewModel.messages.first() })
        assertEquals(1, runs.get())
        assertFalse(viewModel.busy.value)
    }

    @Test
    fun backupCanRunAgainAfterFinishing() = runBlocking {
        viewModel.runBackup { "one" }
        assertEquals("one", withTimeout(5_000) { viewModel.messages.first() })
        viewModel.runBackup { "two" }
        assertEquals("two", withTimeout(5_000) { viewModel.messages.first() })
    }
}

private class GatedSite(
    override val id: String,
    private val gate: CompletableDeferred<Unit>,
    private val started: AtomicInteger,
    private val expected: Int,
) : SitePlugin {
    override val displayName = id
    override fun matches(url: String) = false
    override fun normalizeUrl(url: String) = url
    override suspend fun search(query: String): List<SearchResult> {
        if (started.incrementAndGet() == expected) gate.complete(Unit)
        gate.await()
        return emptyList()
    }
    override suspend fun fetchPrice(url: String) = PriceResult(price = null, error = "unused")
}

private class HangingSite : SitePlugin {
    val started = CompletableDeferred<Unit>()
    @Volatile var cancelled = false
    override val id = "hang"
    override val displayName = "Hang"
    override fun matches(url: String) = false
    override fun normalizeUrl(url: String) = url
    override suspend fun search(query: String): List<SearchResult> {
        started.complete(Unit)
        try {
            awaitCancellation()
        } finally {
            cancelled = true
        }
    }
    override suspend fun fetchPrice(url: String) = PriceResult(price = null, error = "unused")
}
