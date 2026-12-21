package com.pricewishlist.sites

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AmazonPluginTest {
    private fun sample(name: String): String =
        checkNotNull(javaClass.getResource("/samples/$name")) { "missing $name" }.readText()

    private class FakeFetcher(private val body: String) : Fetcher {
        val requested = mutableListOf<String>()
        override suspend fun get(url: String): String {
            requested += url
            return body
        }
    }

    private fun plugin(body: String = "") = AmazonPlugin(FakeFetcher(body))

    @Test
    fun normalizeStripsTrackingAndKeepsAsin() {
        val p = plugin()
        val expected = "https://www.amazon.in/dp/B07PR1CL3S"
        assertEquals(expected, p.normalizeUrl("https://www.amazon.in/boAt-Rockerz/dp/B07PR1CL3S/ref=sr_1_1?crid=1X&tag=abc#frag"))
        assertEquals(expected, p.normalizeUrl("https://amazon.com/gp/product/B07PR1CL3S?th=1&psc=1"))
        assertEquals(expected, p.normalizeUrl("http://www.amazon.in/dp/b07pr1cl3s/"))
    }

    @Test
    fun normalizeLeavesShortLinksUnchanged() {
        assertEquals("https://amzn.to/3abcXyz", plugin().normalizeUrl("https://amzn.to/3abcXyz"))
    }

    @Test
    fun matchesShortLinks() {
        val p = plugin()
        assertTrue(p.matches("https://amzn.to/3abcXyz"))
        assertTrue(p.matches("https://amzn.in/d/abc123"))
        assertTrue(p.matches("https://www.amazon.in/dp/B07PR1CL3S"))
        assertTrue(p.matches("https://www.amazon.com/dp/B07PR1CL3S"))
        assertTrue(p.matches("https://smile.amazon.in/dp/B07PR1CL3S"))
        assertFalse(p.matches("https://www.flipkart.com/x"))
        assertFalse(p.matches("https://notamazon.in/dp/B07PR1CL3S"))
    }

    @Test
    fun parsesPriceFromProductPageAndIgnoresMrp() = runBlocking {
        val r = plugin(sample("amazon_product.html")).fetchPrice("https://www.amazon.in/dp/B07PR1CL3S")
        assertEquals(1299.0, r.price)
        assertNull(r.error)
        assertEquals("boAt Rockerz 450 Bluetooth On Ear Headphones with Mic", r.title)
        assertEquals("https://m.media-amazon.com/images/I/61Wl8J7kQmL._SL1500_.jpg", r.imageUrl)
    }

    @Test
    fun noStockGivesPriceUnavailable() = runBlocking {
        val r = plugin(sample("amazon_nostock.html")).fetchPrice("https://www.amazon.in/dp/B000000000")
        assertNull(r.price)
        assertEquals("price unavailable", r.error)
        assertEquals("Sample Wireless Speaker 20W", r.title)
    }

    @Test
    fun parsesSearchResultsSkippingSponsoredAndAsinless() = runBlocking {
        val fetcher = FakeFetcher(sample("amazon_search.html"))
        val results = AmazonPlugin(fetcher).search("wireless headphones")
        assertEquals("https://www.amazon.in/s?k=wireless+headphones", fetcher.requested.single())
        assertEquals(3, results.size)
        val first = results.first()
        assertEquals("boAt Rockerz 450 Bluetooth On Ear Headphones", first.title)
        assertEquals("https://www.amazon.in/dp/B07PR1CL3S", first.url)
        assertEquals(1299.0, first.price)
        assertNotNull(first.imageUrl)
        assertEquals(listOf("B07PR1CL3S", "B08XYZ1234", "B09ABCDEF1"), results.map { it.url.substringAfterLast("/") })
    }
}
