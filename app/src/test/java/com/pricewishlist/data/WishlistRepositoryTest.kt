package com.pricewishlist.data

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.pricewishlist.FakeNotifier
import com.pricewishlist.FakeResolver
import com.pricewishlist.FakeSitePlugin
import com.pricewishlist.domain.Decision
import com.pricewishlist.priced
import com.pricewishlist.sites.SiteRegistry
import java.net.UnknownHostException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

private const val URL = "https://www.fake.test/p/1"

@RunWith(RobolectricTestRunner::class)
class WishlistRepositoryTest {
    private lateinit var db: AppDatabase
    private val plugin = FakeSitePlugin()
    private val notifier = FakeNotifier()
    private var now = 1_000L
    private lateinit var repo: WishlistRepository

    @Before
    fun setUp() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        db = Room.inMemoryDatabaseBuilder(context, AppDatabase::class.java).allowMainThreadQueries().build()
        repo = WishlistRepository(
            db,
            SiteRegistry(listOf(plugin)),
            notifier,
            FakeResolver(mapOf("https://amzn.to/abc" to "$URL?ref=share")),
        ) { now++ }
    }

    @After
    fun tearDown() = db.close()

    private suspend fun addAt(price: Double): Long {
        plugin.responses[URL] = ArrayDeque(listOf(priced(price)))
        return (repo.addFromUrl(URL) as AddResult.Added).id
    }

    private suspend fun points(id: Long) = db.priceDao().history(id).let { f -> f.first() }

    private suspend fun item(id: Long) = db.itemDao().getById(id)!!

    @Test
    fun newLowStoresPointAndNotifiesOnce() = runBlocking {
        val id = addAt(1000.0)
        plugin.responses[URL] = ArrayDeque(listOf(priced(900.0)))
        repo.checkAll()
        repo.checkAll()

        assertEquals(1, notifier.alerts.size)
        assertEquals(Decision.NewLow(900.0), notifier.alerts[0].second)
        assertEquals(listOf(1000.0, 900.0, 900.0), points(id).map { it.price })
        assertEquals(900.0, item(id).lastAlertedPrice)
    }

    @Test
    fun priceReturningToPastLowDoesNotAlert() = runBlocking {
        addAt(1000.0)
        plugin.responses[URL] = ArrayDeque(listOf(priced(900.0)))
        repo.checkAll()
        plugin.responses[URL] = ArrayDeque(listOf(priced(1100.0)))
        repo.checkAll()
        plugin.responses[URL] = ArrayDeque(listOf(priced(900.0)))
        repo.checkAll()

        assertEquals(1, notifier.alerts.size)
    }

    @Test
    fun failureStoresErrorPointAndDoesNotNotify() = runBlocking {
        val id = addAt(1000.0)
        plugin.responses[URL] = ArrayDeque(listOf<Any>(com.pricewishlist.sites.PriceResult(price = null, error = "out of stock")))
        repo.checkAll()

        val last = points(id).last()
        assertNull(last.price)
        assertEquals("out of stock", last.error)
        assertTrue(notifier.alerts.isEmpty())
    }

    @Test
    fun offlineFetchExceptionIsRecordedAsFailure() = runBlocking {
        val id = addAt(1000.0)
        plugin.responses[URL] = ArrayDeque(listOf<Any>(UnknownHostException("www.fake.test")))
        repo.checkAll()

        val last = points(id).last()
        assertNull(last.price)
        assertEquals("www.fake.test", last.error)
        assertTrue(notifier.alerts.isEmpty())
    }

    @Test
    fun needsVerificationSetsFlagNoAlert() = runBlocking {
        val id = addAt(1000.0)
        plugin.responses[URL] = ArrayDeque(listOf(priced(100.0)))
        repo.checkAll()

        assertTrue(item(id).needsVerification)
        val last = points(id).last()
        assertNull(last.price)
        assertEquals("needs verification: 100.0", last.error)
        assertEquals(1000.0, db.priceDao().lowest(id))
        assertTrue(notifier.alerts.isEmpty())
    }

    @Test
    fun needsVerificationConfirmedOnNextConsistentReading() = runBlocking {
        val id = addAt(1000.0)
        plugin.responses[URL] = ArrayDeque(listOf(priced(100.0)))
        repo.checkAll()
        plugin.responses[URL] = ArrayDeque(listOf(priced(102.0)))
        repo.checkAll()

        assertEquals(false, item(id).needsVerification)
        assertEquals(102.0, db.priceDao().lastSuccessful(id)?.price)
        assertEquals(listOf(Decision.NewLow(102.0)), notifier.alerts.map { it.second })
    }

    @Test
    fun needsVerificationNotConfirmedWhenSecondReadingDiffers() = runBlocking {
        val id = addAt(1000.0)
        plugin.responses[URL] = ArrayDeque(listOf(priced(100.0)))
        repo.checkAll()
        plugin.responses[URL] = ArrayDeque(listOf(priced(50.0)))
        repo.checkAll()

        assertTrue(item(id).needsVerification)
        assertEquals(1000.0, db.priceDao().lastSuccessful(id)?.price)
        assertTrue(notifier.alerts.isEmpty())
    }

    @Test
    fun flagClearsWhenPriceReturnsToNormal() = runBlocking {
        val id = addAt(1000.0)
        plugin.responses[URL] = ArrayDeque(listOf(priced(100.0)))
        repo.checkAll()
        plugin.responses[URL] = ArrayDeque(listOf(priced(990.0)))
        repo.checkAll()

        assertEquals(false, item(id).needsVerification)
        assertEquals(990.0, db.priceDao().lastSuccessful(id)?.price)
    }

    @Test
    fun targetAlreadyMetOnAddAlertsOnce() = runBlocking {
        val id = addAt(1000.0)
        repo.setTarget(id, 1200.0)
        repo.checkAll()
        repo.checkAll()

        assertEquals(listOf(Decision.TargetHit(1000.0)), notifier.alerts.map { it.second })
    }

    @Test
    fun targetNotYetMetDoesNotAlertOnSet() = runBlocking {
        val id = addAt(1000.0)
        repo.setTarget(id, 800.0)

        assertTrue(notifier.alerts.isEmpty())
        assertEquals(800.0, item(id).targetPrice)
    }

    @Test
    fun duplicateUrlReturnsDuplicate() = runBlocking {
        addAt(1000.0)
        assertEquals(AddResult.Duplicate, repo.addFromUrl("$URL?utm_source=x"))
    }

    @Test
    fun shortLinkAndFullLinkAreSameItem() = runBlocking {
        plugin.enqueue(URL, priced(1000.0))
        assertTrue(repo.addFromUrl(URL) is AddResult.Added)
        assertEquals(AddResult.Duplicate, repo.addFromUrl("https://amzn.to/abc"))
    }

    @Test
    fun schemeLessUrlIsAccepted() = runBlocking {
        plugin.enqueue(URL, priced(1000.0))
        assertTrue(repo.addFromUrl("  www.fake.test/p/1 \n") is AddResult.Added)
    }

    @Test
    fun unsupportedSiteReturnsUnsupportedSite() = runBlocking {
        assertEquals(AddResult.UnsupportedSite, repo.addFromUrl("https://other.test/x"))
        assertEquals(AddResult.UnsupportedSite, repo.addFromUrl("hello world"))
        assertEquals(AddResult.UnsupportedSite, repo.addFromUrl("ftp://www.fake.test/p/1"))
    }

    @Test
    fun addFromSearchUsesPagePriceNotCardPrice() = runBlocking {
        plugin.enqueue(URL, priced(800.0))
        val card = com.pricewishlist.sites.SearchResult("Card", URL, null, 500.0)
        val id = (repo.addFromSearch(card, "fake") as AddResult.Added).id

        assertEquals(listOf<Double?>(800.0), points(id).map { it.price })
    }

    @Test
    fun addFromSearchKeepsItemWithoutCardPriceWhenPageFetchFails() = runBlocking {
        plugin.enqueue(URL, UnknownHostException("offline"))
        val card = com.pricewishlist.sites.SearchResult("Card", URL, null, 500.0)
        val id = (repo.addFromSearch(card, "fake") as AddResult.Added).id

        assertNotNull(db.itemDao().getById(id))
        assertTrue(points(id).none { it.price != null })
        assertEquals(listOf<String?>("offline"), points(id).map { it.error })
    }

    @Test
    fun addFailsWhenFirstFetchHasNoPriceOrThrows() = runBlocking {
        plugin.enqueue(URL, com.pricewishlist.sites.PriceResult(price = null, error = "unavailable"))
        assertEquals(AddResult.Failed("unavailable"), repo.addFromUrl(URL))
        plugin.responses[URL] = ArrayDeque(listOf<Any>(UnknownHostException("offline")))
        assertEquals(AddResult.Failed("offline"), repo.addFromUrl(URL))
        assertTrue(db.itemDao().getAll().isEmpty())
    }

    @Test
    fun oneBadItemDoesNotStopOthers() = runBlocking {
        val url2 = "https://www.fake.test/p/2"
        plugin.enqueue(URL, priced(1000.0))
        plugin.enqueue(url2, priced(500.0))
        repo.addFromUrl(URL)
        val id2 = (repo.addFromUrl(url2) as AddResult.Added).id
        plugin.responses[URL] = ArrayDeque(listOf<Any>(IllegalStateException("boom")))
        plugin.responses[url2] = ArrayDeque(listOf(priced(400.0)))
        repo.checkAll()

        val id1 = db.itemDao().getAll().first { it.url == URL }.id
        assertEquals("boom", db.priceDao().lastPoint(id1)?.error)
        assertNull(db.priceDao().lastPoint(id1)?.price)
        assertEquals(400.0, db.priceDao().lastSuccessful(id2)?.price)
        assertEquals(1, notifier.alerts.size)
    }

    @Test
    fun cancellationIsRethrown() {
        runBlocking {
            addAt(1000.0)
            plugin.responses[URL] = ArrayDeque(listOf<Any>(CancellationException("stop")))
            try {
                repo.checkAll()
                fail("expected CancellationException")
            } catch (e: CancellationException) {
                assertNotNull(e)
            }
        }
    }

    @Test
    fun insertImportedRewritesHistoryIds() = runBlocking {
        val template = Item(
            id = 77, title = "T", url = "https://www.fake.test/p/9", site = "fake", imageUrl = null,
            targetPrice = null, needsVerification = false, lastAlertedPrice = null, addedAt = 1L,
        )
        val history = listOf(
            PricePoint(id = 5, itemId = 77, price = 10.0, currency = "INR", timestamp = 1, error = null),
            PricePoint(id = 6, itemId = 77, price = null, currency = "INR", timestamp = 2, error = "x"),
        )
        val id = repo.insertImported(template, history)

        assertTrue(id > 0 && id != 77L)
        assertEquals(listOf(id, id), points(id).map { it.itemId })
        assertEquals(-1L, repo.insertImported(template, history))
    }

    @Test
    fun staleSnapshotDoesNotOverwriteConcurrentTargetEdit() = runBlocking {
        val id = addAt(1000.0)
        plugin.responses[URL] = ArrayDeque(listOf(priced(900.0)))
        plugin.onFetch = {
            plugin.onFetch = null
            repo.setTarget(id, 950.0)
        }
        repo.checkAll()

        assertEquals(950.0, item(id).targetPrice)
        assertEquals(1, notifier.alerts.size)
        assertEquals(900.0, item(id).lastAlertedPrice)
    }

    @Test
    fun targetChangeResetsLastAlertedSoLaterTargetHitAlerts() = runBlocking {
        val id = addAt(1000.0)
        plugin.responses[URL] = ArrayDeque(listOf(priced(900.0)))
        repo.checkAll()
        plugin.responses[URL] = ArrayDeque(listOf(priced(2000.0)))
        repo.checkAll()
        repo.setTarget(id, 1500.0)
        plugin.responses[URL] = ArrayDeque(listOf(priced(1400.0)))
        repo.checkAll()

        assertEquals(listOf(Decision.NewLow(900.0), Decision.TargetHit(1400.0)), notifier.alerts.map { it.second })
        repo.setTarget(id, 1500.0)
        repo.checkAll()
        assertEquals(2, notifier.alerts.size)
    }

    @Test
    fun clearingTargetAlertsNothing() = runBlocking {
        val id = addAt(1000.0)
        repo.setTarget(id, null)
        assertTrue(notifier.alerts.isEmpty())
        assertNull(item(id).targetPrice)
    }

    @Test
    fun confirmationSurvivesFailedCheckBetweenSuspectReadings() = runBlocking {
        val id = addAt(1000.0)
        plugin.responses[URL] = ArrayDeque(listOf(priced(100.0)))
        repo.checkAll()
        plugin.responses[URL] = ArrayDeque(listOf<Any>(UnknownHostException("offline")))
        repo.checkAll()
        plugin.responses[URL] = ArrayDeque(listOf(priced(101.0)))
        repo.checkAll()

        assertEquals(false, item(id).needsVerification)
        assertEquals(101.0, db.priceDao().lastSuccessful(id)?.price)
    }
}
