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

    private val strikeMrp =
        """<span class="a-price a-text-price" data-a-strike="true"><span class="a-offscreen">₹3,990.00</span></span>"""
    private val realPrice = """<span class="a-price"><span class="a-offscreen">₹1,299.00</span></span>"""

    private fun priceOf(html: String) = runBlocking { plugin(html).fetchPrice("https://www.amazon.in/dp/B07PR1CL3S") }

    @Test
    fun mrpBeforePriceToPayReturnsPriceToPay() {
        val html = """<div id="corePrice_desktop">$strikeMrp<span class="a-price priceToPay"><span class="a-offscreen">₹1,299.00</span></span></div>"""
        assertEquals(1299.0, priceOf(html).price)
    }

    @Test
    fun corePriceFeatureOnlyWithMrpFirst() {
        val html = """<div id="corePrice_feature_div">$strikeMrp$realPrice</div>"""
        assertEquals(1299.0, priceOf(html).price)
    }

    @Test
    fun apexOnlyPage() {
        val html = """<div id="corePrice_feature_div"><span class="a-price apexPriceToPay"><span class="a-offscreen">₹1,299.00</span></span></div>"""
        assertEquals(1299.0, priceOf(html).price)
    }

    @Test
    fun jsonLdOnlyPageUsesFallback() {
        val html = """<html><head><script type="application/ld+json">{"@type":"Product","name":"Thing","offers":{"price":"1299.00","priceCurrency":"INR"}}</script></head><body></body></html>"""
        val r = priceOf(html)
        assertEquals(1299.0, r.price)
        assertEquals("Thing", r.title)
    }

    @Test(expected = FetchException::class)
    fun fetchExceptionPropagates() {
        val failing = object : Fetcher {
            override suspend fun get(url: String): String = throw FetchException("HTTP 503", 503)
        }
        runBlocking { AmazonPlugin(failing).fetchPrice("https://www.amazon.in/dp/B07PR1CL3S") }
    }

    @Test
    fun noStockWithDecoyPricesElsewhere() {
        val html = """<span id="productTitle">X</span><div id="availability">Currently unavailable.</div>
            <div id="similarities_feature_div">$realPrice</div><div id="sims">$strikeMrp</div>"""
        val r = priceOf(html)
        assertNull(r.price)
        assertEquals("price unavailable", r.error)
    }

    @Test
    fun searchReturnsRealPriceWhenStrikeComesFirst() = runBlocking {
        val html = """<div data-component-type="s-search-result" data-asin="B07PR1CL3S"><h2>Thing</h2>
            <div>$strikeMrp$realPrice</div></div>"""
        assertEquals(1299.0, AmazonPlugin(FakeFetcher(html)).search("thing").single().price)
    }

    @Test
    fun searchSkipsAdHolderAndSspaItems() = runBlocking {
        val html = """<div data-component-type="s-search-result" class="AdHolder" data-asin="B000000001"><h2>Ad</h2></div>
            <div data-component-type="s-search-result" data-asin="B000000002"><a href="/sspa/click?x=1">c</a><h2>Ad2</h2></div>
            <div data-component-type="s-search-result" data-asin="B000000003"><h2>Real</h2></div>"""
        assertEquals(listOf("Real"), AmazonPlugin(FakeFetcher(html)).search("x").map { it.title })
    }

    @Test
    fun searchUrlEncodesAmpersandAndUnicode() = runBlocking {
        val f = FakeFetcher("")
        AmazonPlugin(f).search("tom & jerry")
        AmazonPlugin(f).search("हेडफोन")
        assertEquals("https://www.amazon.in/s?k=tom+%26+jerry", f.requested[0])
        assertEquals("https://www.amazon.in/s?k=%E0%A4%B9%E0%A5%87%E0%A4%A1%E0%A4%AB%E0%A5%8B%E0%A4%A8", f.requested[1])
    }

    @Test
    fun normalizeCoversAlternateProductUrlForms() {
        val p = plugin()
        val expected = "https://www.amazon.in/dp/B07PR1CL3S"
        listOf(
            "https://www.amazon.in/dp/B07PR1CL3S",
            "https://www.amazon.in/gp/product/B07PR1CL3S/",
            "https://www.amazon.in/gp/aw/d/B07PR1CL3S",
            "https://www.amazon.in/gp/offer-listing/B07PR1CL3S?ref=x",
            "https://www.amazon.com/exec/obidos/ASIN/B07PR1CL3S/foo",
            "https://www.amazon.com/exec/obidos/tg/detail/-/B07PR1CL3S/ref=x",
            "https://www.amazon.in/boAt/product-reviews/B07PR1CL3S/ref=cm_cr",
            "https://www.amazon.in/x/dp/b07pr1cl3s",
            "https://www.amazon.in/x/dp/B07PR1CL3S/?ref=abc",
            "https://www.amazon.in/x/dp/B07PR1CL3S#frag",
        ).forEach { assertEquals(it, expected, p.normalizeUrl(it)) }
    }
}
