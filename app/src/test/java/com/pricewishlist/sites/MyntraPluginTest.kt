package com.pricewishlist.sites

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MyntraPluginTest {
    private fun sample(name: String): String =
        checkNotNull(javaClass.getResource("/samples/$name")) { "missing $name" }.readText()

    private class FakeFetcher(private val body: String) : Fetcher {
        val requested = mutableListOf<String>()
        override suspend fun get(url: String): String {
            requested += url
            return body
        }
    }

    private fun plugin(body: String = "") = MyntraPlugin(FakeFetcher(body))

    private val productUrl = "https://www.myntra.com/tshirts/roadster/roadster-men-navy-blue-printed-round-neck-t-shirt/10274463/buy"

    private fun priceOf(html: String) = runBlocking { plugin(html).fetchPrice(productUrl) }

    private val ldScript = Regex("""<script type="application/ld\+json">.*?</script>""", RegexOption.DOT_MATCHES_ALL)
    private val anyScript = Regex("<script.*?</script>", RegexOption.DOT_MATCHES_ALL)
    private val strikeMrp = """<span class="pdp-mrp"><s>Rs. 3,990</s></span>"""

    private fun state(json: String) = """<html><head><script>window.__myx = $json;</script></head><body><h1>Thing</h1></body></html>"""

    @Test
    fun parsesPriceFromProductPage() = runBlocking {
        val r = plugin(sample("myntra_product.html")).fetchPrice(productUrl)
        assertEquals(479.0, r.price)
        assertNull(r.error)
        assertEquals("Roadster Men Navy Blue Printed Round Neck T-shirt", r.title)
        assertNotNull(r.imageUrl)
    }

    @Test
    fun stateJsonUsedWhenJsonLdMissing() {
        val r = priceOf(sample("myntra_product.html").replace(ldScript, ""))
        assertEquals(479.0, r.price)
        assertNull(r.error)
    }

    @Test
    fun stateNeverReturnsMrpWhenDiscountedExists() {
        assertEquals(479.0, priceOf(state("""{"pdpData":{"price":{"mrp":999,"discounted":479}}}""")).price)
        assertEquals(479.0, priceOf(state("""{"pdpData":{"price":{"discounted":479,"mrp":999}}}""")).price)
        assertEquals(1299.5, priceOf(state("""{"pdpData":{"price":{"mrp":"2,000","discounted":"1,299.50"}}}""")).price)
    }

    @Test
    fun stateMrpIsSellingPriceWhenNoDiscount() {
        assertEquals(999.0, priceOf(state("""{"pdpData":{"price":{"mrp":999}}}""")).price)
        assertEquals(999.0, priceOf(state("""{"pdpData":{"price":{"mrp":999,"discounted":0}}}""")).price)
    }

    @Test
    fun stateWithBracesInStringsAndTrailingCodeStillParses() {
        val html = """<html><head><script>window.__myx = {"pdpData":{"name":"A } { \" b","price":{"discounted":150}}}; window.other = {"x":1};</script></head><body><h1>T</h1></body></html>"""
        assertEquals(150.0, priceOf(html).price)
    }

    @Test
    fun malformedStateFallsBackToDom() {
        val html = """<html><head><script>window.__myx = {"pdpData":{"price":</script></head><body><h1>T</h1><span>Rs. 640</span></body></html>"""
        assertEquals(640.0, priceOf(html).price)
    }

    @Test
    fun domFallbackOnCapturedPageWithoutScripts() {
        val html = sample("myntra_product.html").replace(anyScript, "")
        val r = priceOf(html)
        assertEquals(479.0, r.price)
        assertNull(r.error)
    }

    @Test
    fun domFallbackIgnoresStruckMrpPlacedBeforePrice() {
        val r = priceOf("""<html><body><h1>Thing</h1><div>$strikeMrp<strong>Rs. 1,299</strong></div></body></html>""")
        assertEquals(1299.0, r.price)
    }

    @Test
    fun domFallbackSkipsLineThroughStyleMrp() {
        val html = """<div><span style="text-decoration:line-through">₹900</span><span>₹500</span></div>"""
        assertEquals(500.0, priceOf(html).price)
    }

    @Test
    fun jsonLdWinsOverStateAndDom() {
        val html = """<html><head><script type="application/ld+json">{"@type":"Product","name":"T","offers":{"price":"298"}}</script>
            <script>window.__myx = {"pdpData":{"price":{"discounted":111}}};</script></head><body>$strikeMrp<span>Rs. 999</span></body></html>"""
        assertEquals(298.0, priceOf(html).price)
    }

    @Test
    fun jsonLdProductWithoutPriceFallsBackToState() {
        val html = """<html><head><script type="application/ld+json">{"@type":"Product","name":"T"}</script>
            <script>window.__myx = {"pdpData":{"price":{"discounted":750}}};</script></head><body><h1>T</h1></body></html>"""
        val r = priceOf(html)
        assertEquals(750.0, r.price)
        assertNull(r.error)
    }

    @Test
    fun outOfStockGivesPriceUnavailableEvenWithMrpAndSimilarPrices() = runBlocking {
        val r = plugin(sample("myntra_nostock.html")).fetchPrice(productUrl)
        assertNull(r.price)
        assertEquals("price unavailable", r.error)
        assertEquals("Sample Brand Men Grey Hoodie", r.title)
    }

    @Test
    fun outOfStockWithoutScriptsStillUnavailable() {
        val r = priceOf(sample("myntra_nostock.html").replace(anyScript, ""))
        assertNull(r.price)
        assertEquals("price unavailable", r.error)
    }

    @Test
    fun noPriceGivesUnavailable() {
        val r = priceOf("<html><body><h1>Thing</h1></body></html>")
        assertNull(r.price)
        assertEquals("price unavailable", r.error)
    }

    @Test(expected = FetchException::class)
    fun fetchExceptionPropagates() {
        val failing = object : Fetcher {
            override suspend fun get(url: String): String = throw FetchException("HTTP 503", 503)
        }
        runBlocking { MyntraPlugin(failing).fetchPrice(productUrl) }
    }

    private val similarBlock = """<div><h4>Similar Products</h4>
        <a href="/x/other/other-item/11111111/buy"><div>Other</div></a><div>$strikeMrp<span>Rs. 199</span></div></div>"""

    @Test
    fun mainBlockWithoutPriceIgnoresSimilarProductPrices() {
        val r = priceOf("""<html><body><h1>Thing</h1><div>Notify me</div>$similarBlock</body></html>""")
        assertNull(r.price)
        assertEquals("price unavailable", r.error)
    }

    @Test
    fun mainBlockPriceWinsOverLowerSimilarProductPrice() {
        val r = priceOf("""<html><body><h1>Thing</h1><div>$strikeMrp<span>Rs. 1,299</span></div>$similarBlock</body></html>""")
        assertEquals(1299.0, r.price)
    }

    @Test
    fun selfLinksDoNotEndTheMainBlock() {
        val self = """<a href="/tshirts/roadster/slug/10274463/buy"><div>Thing</div></a>"""
        val r = priceOf("""<html><body><h1>Thing</h1>$self<span>Rs. 750</span>$similarBlock</body></html>""")
        assertEquals(750.0, r.price)
    }

    @Test
    fun matchesMyntraHostsOnly() {
        val p = plugin()
        assertTrue(p.matches("https://www.myntra.com/tshirts/a/b/1/buy"))
        assertTrue(p.matches("https://myntra.com/1"))
        assertTrue(p.matches("https://m.myntra.com/1"))
        assertFalse(p.matches("https://notmyntra.com/1"))
        assertFalse(p.matches("https://myntra.com.evil.com/1"))
        assertFalse(p.matches("https://evil.com/?u=www.myntra.com"))
        assertFalse(p.matches("https://www.flipkart.com/x/p/itm1"))
        assertFalse(p.matches("not a url"))
    }

    @Test
    fun normalizeStripsQuery() {
        val p = plugin()
        val expected = "https://www.myntra.com/tshirts/roadster/slug/10274463/buy"
        assertEquals(expected, p.normalizeUrl("https://www.myntra.com/tshirts/roadster/slug/10274463/buy?utm_source=x&src=a#frag"))
        assertEquals(expected, p.normalizeUrl("http://myntra.com/tshirts/roadster/slug/10274463/buy/"))
        assertEquals(expected, p.normalizeUrl("https://m.myntra.com/tshirts/roadster/slug/10274463/buy"))
        assertEquals(expected, p.normalizeUrl("  HTTPS://WWW.MYNTRA.COM/tshirts/roadster/slug/10274463/buy  "))
    }

    @Test
    fun normalizeKeepsNumericIdStylePathAndLeavesOtherHostsAlone() {
        val p = plugin()
        assertEquals("https://www.myntra.com/10274463", p.normalizeUrl("https://www.myntra.com/10274463?x=1"))
        // Short links (e.g. myntr.it) are not Myntra hosts here; the repository (Task 8) resolves redirects before normalising again.
        assertEquals("https://myntr.it/abc?x=1", p.normalizeUrl("https://myntr.it/abc?x=1"))
        assertEquals("junk", p.normalizeUrl("junk"))
    }

    private fun search(html: String) = runBlocking { MyntraPlugin(FakeFetcher(html)).search("x") }

    @Test
    fun parsesSearchResults() = runBlocking {
        val fetcher = FakeFetcher(sample("myntra_search.html"))
        val results = MyntraPlugin(fetcher).search("Men Tshirts")
        assertEquals("https://www.myntra.com/men-tshirts", fetcher.requested.single())
        assertEquals(2, results.size)
        val r = results[0]
        assertEquals("Roadster Men Navy Blue Printed Round Neck T-shirt", r.title)
        assertEquals("https://www.myntra.com/tshirts/roadster/roadster-men-navy-blue-printed-round-neck-t-shirt/10274463/buy", r.url)
        assertEquals(479.0, r.price)
        assertNotNull(r.imageUrl)
        assertEquals("https://www.myntra.com/tshirts/hrx/hrx-men-black-t-shirt/11111111/buy", results[1].url)
        assertEquals(299.0, results[1].price)
    }

    @Test
    fun searchDomFallbackWhenNoState() {
        val html = sample("myntra_search.html").replace(anyScript, "")
        val results = search(html)
        assertEquals(listOf("Roadster Men Navy Blue Printed Round Neck T-shirt", "HRX Men Black T-shirt"), results.map { it.title })
        assertEquals(listOf(479.0, 299.0), results.map { it.price })
        assertEquals("https://www.myntra.com/tshirts/hrx/hrx-men-black-t-shirt/11111111/buy", results[1].url)
        assertNotNull(results[0].imageUrl)
    }

    @Test
    fun searchCapsAtTenAndSkipsItemsWithoutLink() {
        val items = (1..14).joinToString(",") {
            """{"brand":"B","product":"Item $it","landingPageUrl":"c/b/item-$it/$it/buy","price":$it}"""
        }
        val html = state("""{"searchData":{"results":{"products":[{"brand":"B","product":"NoLink","price":5},$items]}}}""")
        val results = search(html)
        assertEquals(10, results.size)
        assertEquals((1..10).map { "B Item $it" }, results.map { it.title })
    }

    @Test
    fun searchStatePriceFallsBackToMrpOnlyWhenNoDiscountedPrice() {
        val html = state("""{"searchData":{"results":{"products":[
            {"brand":"B","product":"Both","landingPageUrl":"a/b/c/1/buy","price":100,"mrp":300},
            {"brand":"B","product":"MrpOnly","landingPageUrl":"a/b/c/2/buy","mrp":300},
            {"brand":"B","product":"None","landingPageUrl":"a/b/c/3/buy"}]}}}""")
        assertEquals(listOf(100.0, 300.0, null), search(html).map { it.price })
    }

    @Test
    fun searchDomCardPriceIgnoresStrikeEvenWhenFirst() {
        val html = """<ul><li class="product-base"><a href="/a/b/c/1/buy"><div class="product-brand">B</div><div class="product-product">P</div>
            <div class="product-price"><span class="product-strike">Rs. 900</span>Rs. 450</div></a></li>
            <li class="product-base"><span>no link</span></li></ul>"""
        val results = search(html)
        assertEquals(1, results.size)
        assertEquals(450.0, results[0].price)
    }

    @Test
    fun searchUrlSlugIsLowercaseHyphenatedAndStripped() = runBlocking {
        val f = FakeFetcher("")
        val p = MyntraPlugin(f)
        p.search("  Men's  T-Shirts & Polos! ")
        p.search("हेडफोन")
        assertEquals("https://www.myntra.com/mens-t-shirts-polos", f.requested[0])
        assertEquals("https://www.myntra.com/%E0%A4%B9%E0%A5%87%E0%A4%A1%E0%A4%AB%E0%A5%8B%E0%A4%A8", f.requested[1])
    }

    @Test
    fun blankQueryReturnsNothingWithoutFetching() = runBlocking {
        val f = FakeFetcher("")
        assertTrue(MyntraPlugin(f).search(" !!! ").isEmpty())
        assertTrue(f.requested.isEmpty())
    }
}
