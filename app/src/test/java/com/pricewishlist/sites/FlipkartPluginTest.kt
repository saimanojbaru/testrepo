package com.pricewishlist.sites

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FlipkartPluginTest {
    private fun sample(name: String): String =
        checkNotNull(javaClass.getResource("/samples/$name")) { "missing $name" }.readText()

    private class FakeFetcher(private val body: String) : Fetcher {
        val requested = mutableListOf<String>()
        override suspend fun get(url: String): String {
            requested += url
            return body
        }
    }

    private fun plugin(body: String = "") = FlipkartPlugin(FakeFetcher(body))

    private val productUrl = "https://www.flipkart.com/x/p/itmce6ba87384ad6?pid=ACCHSJKTCRWGFBZW"

    private fun priceOf(html: String) = runBlocking { plugin(html).fetchPrice(productUrl) }

    private val strikeMrp = """<div style="color:#707070;text-decoration-line:line-through">₹3,990</div>"""

    @Test
    fun normalizeKeepsPidOnly() {
        val p = plugin()
        val expected = "https://www.flipkart.com/boat-rockerz/p/itm471cfa3cead21?pid=ACCHR9NDKUSFJUZ7"
        assertEquals(
            expected,
            p.normalizeUrl(
                "https://www.flipkart.com/boat-rockerz/p/itm471cfa3cead21?pid=ACCHR9NDKUSFJUZ7&lid=LSTACC&marketplace=FLIPKART&otracker=search#frag",
            ),
        )
        assertEquals(expected, p.normalizeUrl("http://flipkart.com/boat-rockerz/p/itm471cfa3cead21?lid=L1&pid=ACCHR9NDKUSFJUZ7"))
        assertEquals(expected, p.normalizeUrl("https://m.flipkart.com/boat-rockerz/p/itm471cfa3cead21?pid=ACCHR9NDKUSFJUZ7"))
    }

    @Test
    fun normalizeWithoutPidDropsAllQuery() {
        assertEquals(
            "https://www.flipkart.com/x/p/itm1",
            plugin().normalizeUrl("https://www.flipkart.com/x/p/itm1?lid=A&otracker=B"),
        )
    }

    @Test
    fun normalizeLeavesDlLinksUnchanged() {
        // dl.flipkart.com links redirect at fetch time; the repository (Task 8) resolves them before normalising again.
        val dl = "https://dl.flipkart.com/s/abc123?utm=x"
        assertEquals(dl, plugin().normalizeUrl(dl))
    }

    @Test
    fun matchesFlipkartHostsOnly() {
        val p = plugin()
        assertTrue(p.matches("https://www.flipkart.com/x/p/itm1"))
        assertTrue(p.matches("https://flipkart.com/x/p/itm1"))
        assertTrue(p.matches("https://dl.flipkart.com/s/abc"))
        assertTrue(p.matches("https://m.flipkart.com/x"))
        assertFalse(p.matches("https://notflipkart.com/x"))
        assertFalse(p.matches("https://flipkart.com.evil.com/x"))
        assertFalse(p.matches("https://www.amazon.in/dp/B07PR1CL3S"))
        assertFalse(p.matches("not a url"))
    }

    @Test
    fun parsesPriceFromProductPage() = runBlocking {
        val r = plugin(sample("flipkart_product.html")).fetchPrice(productUrl)
        assertEquals(298.0, r.price)
        assertNull(r.error)
        assertEquals("Enacfire P47 Over-Ear Foldable Stereo Headset, TF Card, FM Radio, AUX Input for Mobile Bluetooth & Wired", r.title)
        assertNotNull(r.imageUrl)
    }

    @Test
    fun domFallbackIgnoresStruckMrpWhenDocumentOrderPutsMrpFirst() {
        val r = priceOf("""<html><body><h1>Thing</h1><div>$strikeMrp<div>₹1,299</div></div></body></html>""")
        assertEquals(1299.0, r.price)
        assertEquals("Thing", r.title)
    }

    @Test
    fun domFallbackOnRealCapturedBlockWithoutJsonLd() {
        val html = sample("flipkart_product.html").replace(Regex("<script.*?</script>", RegexOption.DOT_MATCHES_ALL), "")
        assertEquals(298.0, priceOf(html).price)
    }

    @Test
    fun domFallbackSkipsDelTagMrp() {
        assertEquals(500.0, priceOf("""<div><del>₹900</del><span>₹500</span></div>""").price)
    }

    @Test
    fun domFallbackSkipsMrpNestedInsideStruckAncestor() {
        val html = """<div><div style="text-decoration-line:line-through"><span>₹900</span></div><div>Rs. 1,299.00</div><span>₹1,299.00</span></div>"""
        assertEquals(1299.0, priceOf(html).price)
    }

    @Test
    fun jsonLdWinsOverDom() {
        val html = """<html><head><script type="application/ld+json">{"@type":"Product","name":"T","offers":{"price":"298"}}</script></head>
            <body>$strikeMrp<div>₹999</div></body></html>"""
        assertEquals(298.0, priceOf(html).price)
    }

    @Test
    fun jsonLdProductWithoutPriceFallsBackToDom() {
        val html = """<html><head><script type="application/ld+json">{"@type":"Product","name":"T"}</script></head>
            <body><h1>T</h1>$strikeMrp<div>₹750</div></body></html>"""
        val r = priceOf(html)
        assertEquals(750.0, r.price)
        assertNull(r.error)
    }

    @Test
    fun soldOutGivesPriceUnavailableEvenWithSimilarProductPrices() = runBlocking {
        val r = plugin(sample("flipkart_nostock.html")).fetchPrice(productUrl)
        assertNull(r.price)
        assertEquals("price unavailable", r.error)
        assertEquals("Sample Wireless Speaker 20W", r.title)
    }

    @Test
    fun noPriceAnywhereGivesUnavailable() {
        val r = priceOf("<html><body><h1>Thing</h1></body></html>")
        assertNull(r.price)
        assertEquals("price unavailable", r.error)
    }

    @Test(expected = FetchException::class)
    fun fetchExceptionPropagates() {
        val failing = object : Fetcher {
            override suspend fun get(url: String): String = throw FetchException("HTTP 503", 503)
        }
        runBlocking { FlipkartPlugin(failing).fetchPrice(productUrl) }
    }

    @Test
    fun parsesSearchResultsSkippingSponsored() = runBlocking {
        val fetcher = FakeFetcher(sample("flipkart_search.html"))
        val results = FlipkartPlugin(fetcher).search("headphones")
        assertEquals("https://www.flipkart.com/search?q=headphones", fetcher.requested.single())
        assertEquals(1, results.size)
        val r = results.single()
        assertEquals("P47 Over-Ear Foldable Stereo Headset, TF Card, FM Radio, AUX Input for Mobile Bluetooth & Wired Headset", r.title)
        assertEquals(
            "https://www.flipkart.com/enacfire-p47-over-ear-foldable-stereo-headset-tf-card-fm-radio-aux-input-mobile-bluetooth-wired/p/itmce6ba87384ad6?pid=ACCHSJKTCRWGFBZW",
            r.url,
        )
        assertEquals(298.0, r.price)
        assertNotNull(r.imageUrl)
    }

    private fun card(pid: String, title: String, extra: String = "", prices: String = "$strikeMrp<div>₹499</div>") =
        """<div class="card">$extra<img src="https://img/$pid.jpg"><a href="/$pid-slug/p/itm$pid?pid=$pid&lid=L$pid"><div>$title</div></a>$prices</div>"""

    private fun search(html: String) = runBlocking { FlipkartPlugin(FakeFetcher(html)).search("x") }

    @Test
    fun searchReturnsDealPriceWhenMrpComesFirstAndSkipsAdsAndLinklessCards() {
        val html = card("A1", "Alpha") +
            card("B2", "Beta", extra = "<div>Sponsored</div>") +
            """<div class="card"><div>No link card</div><div>₹10</div></div>""" +
            card("C3", "Gamma", prices = "")
        val results = search("<html><body>$html</body></html>")
        assertEquals(listOf("Alpha", "Gamma"), results.map { it.title })
        assertEquals(499.0, results[0].price)
        assertNull(results[1].price)
        assertEquals("https://www.flipkart.com/A1-slug/p/itmA1?pid=A1", results[0].url)
    }

    @Test
    fun searchCapsAtTenAndDeduplicatesProducts() {
        val html = (1..14).joinToString("") { card("P$it", "Item $it") } + card("P1", "Item 1 again")
        val results = search("<html><body>$html</body></html>")
        assertEquals(10, results.size)
        assertEquals((1..10).map { "Item $it" }, results.map { it.title })
    }

    @Test
    fun searchUrlEncodesSpacesAmpersandAndUnicode() = runBlocking {
        val f = FakeFetcher("")
        FlipkartPlugin(f).search("tom & jerry")
        FlipkartPlugin(f).search("हेडफोन")
        assertEquals("https://www.flipkart.com/search?q=tom+%26+jerry", f.requested[0])
        assertEquals("https://www.flipkart.com/search?q=%E0%A4%B9%E0%A5%87%E0%A4%A1%E0%A4%AB%E0%A5%8B%E0%A4%A8", f.requested[1])
    }

    private val similarBlock = """<div><div>Similar products</div>
        <a href="/other/p/itm0000000000001?pid=OTHERPID0001"><div>Other</div></a><div>$strikeMrp<div>₹199</div></div></div>"""

    @Test
    fun mainBlockWithoutPriceIgnoresSimilarProductPrices() {
        val r = priceOf("""<html><body><h1>Thing</h1><div>Notify me</div>$similarBlock</body></html>""")
        assertNull(r.price)
        assertEquals("price unavailable", r.error)
    }

    @Test
    fun mainBlockPriceWinsOverLowerSimilarProductPrice() {
        val r = priceOf("""<html><body><h1>Thing</h1><div>$strikeMrp<div>₹1,299</div></div>$similarBlock</body></html>""")
        assertEquals(1299.0, r.price)
    }

    @Test
    fun selfLinksDoNotEndTheMainBlock() {
        val self = """<a href="/x/p/itmce6ba87384ad6?pid=acchsjktcrwgfbzw"><div>Thing</div></a>"""
        val r = priceOf("""<html><body><h1>Thing</h1>$self<div>₹750</div>$similarBlock</body></html>""")
        assertEquals(750.0, r.price)
    }

    @Test
    fun fallbackTitleDropsTruncationMarker() {
        assertEquals("Thing Name", priceOf("<html><body><h1>Thing Name...<div>more</div></h1></body></html>").title)
        assertEquals("Thing Name", priceOf("<html><body><h1>Thing Name ... more</h1></body></html>").title)
        assertEquals("Furniture", priceOf("<html><body><h1>Furniture</h1></body></html>").title)
    }

    @Test
    fun pidKeyIsCaseInsensitiveAndFirstPidWins() {
        val p = plugin()
        assertEquals("https://www.flipkart.com/x/p/itm1?pid=AAA", p.normalizeUrl("https://www.flipkart.com/x/p/itm1?PID=AAA&lid=L"))
        assertEquals("https://www.flipkart.com/x/p/itm1?pid=AAA", p.normalizeUrl("https://www.flipkart.com/x/p/itm1?pid=AAA&pid=BBB"))
    }
}
