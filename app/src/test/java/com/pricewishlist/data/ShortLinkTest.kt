package com.pricewishlist.data

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.pricewishlist.FakeNotifier
import com.pricewishlist.FakeResolver
import com.pricewishlist.FakeSitePlugin
import com.pricewishlist.sites.Fetcher
import com.pricewishlist.sites.SiteRegistry
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

private const val MYNTRA = "https://www.myntra.com/tshirts/roadster/roadster-men-navy-blue-printed-round-neck-t-shirt/10274463/buy"
private const val FLIPKART = "https://www.flipkart.com/x/p/itmce6ba87384ad6?pid=ACCHSJKTCRWGFBZW"
private const val AMAZON = "https://www.amazon.in/dp/B07PR1CL3S?tag=x"

/** Short links must resolve BEFORE plugin matching, using the real plugins. */
@RunWith(RobolectricTestRunner::class)
class ShortLinkTest {
    private lateinit var db: AppDatabase
    private lateinit var repo: WishlistRepository

    private fun sample(name: String) =
        checkNotNull(javaClass.getResource("/samples/$name")) { "missing $name" }.readText()

    private val fetcher = object : Fetcher {
        override suspend fun get(url: String): String = when {
            "myntra" in url -> sample("myntra_product.html")
            "flipkart" in url -> sample("flipkart_product.html")
            else -> sample("amazon_product.html")
        }
    }

    @Before
    fun setUp() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        db = Room.inMemoryDatabaseBuilder(context, AppDatabase::class.java).allowMainThreadQueries().build()
        val resolver = FakeResolver(
            mapOf(
                "https://myntr.it/abc" to MYNTRA,
                "https://dl.flipkart.com/s/abc" to FLIPKART,
                "https://amzn.to/abc" to AMAZON,
            ),
        )
        repo = WishlistRepository(db, SiteRegistry.default(fetcher), FakeNotifier(), resolver)
    }

    @After
    fun tearDown() = db.close()

    @Test
    fun myntrShortLinkIsResolvedThenMatched() = runBlocking {
        assertTrue(repo.addFromUrl("https://myntr.it/abc") is AddResult.Added)
    }

    @Test
    fun flipkartShortLinkIsResolvedThenMatched() = runBlocking {
        assertTrue(repo.addFromUrl("dl.flipkart.com/s/abc") is AddResult.Added)
    }

    @Test
    fun amazonShortLinkIsResolvedThenMatched() = runBlocking {
        assertTrue(repo.addFromUrl("https://amzn.to/abc") is AddResult.Added)
    }

    @Test
    fun shortLinkAndFullLinkAreSameItemWithRealPlugin() = runBlocking {
        assertTrue(repo.addFromUrl(MYNTRA) is AddResult.Added)
        assertEquals(AddResult.Duplicate, repo.addFromUrl("https://myntr.it/abc"))
    }

    @Test
    fun shortLinkIsUnsupportedWhenPluginRejectsResolvedUrl() = runBlocking {
        val onlyFake = WishlistRepository(
            db,
            SiteRegistry(listOf(FakeSitePlugin())),
            FakeNotifier(),
            FakeResolver(mapOf("https://myntr.it/abc" to MYNTRA)),
        )
        assertEquals(AddResult.UnsupportedSite, onlyFake.addFromUrl("https://myntr.it/abc"))
    }
}
