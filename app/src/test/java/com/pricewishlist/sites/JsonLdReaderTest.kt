package com.pricewishlist.sites

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class JsonLdReaderTest {
    private fun sample() =
        javaClass.getResource("/samples/jsonld_product.html")!!.readText()

    private fun ld(json: String) =
        """<html><script type="application/ld+json">$json</script></html>"""

    @Test
    fun readsPriceFromOffer() {
        val r = readJsonLdProduct(sample())!!
        assertEquals(1299.0, r.price)
        assertEquals("INR", r.currency)
        assertEquals("Sample Shoe", r.title)
        assertEquals("https://img.example/shoe1.jpg", r.imageUrl)
        assertNull(r.error)
    }

    @Test
    fun readsLowPriceFromAggregateOffer() {
        val r = readJsonLdProduct(
            ld("""{"@type":"Product","name":"A","offers":{"@type":"AggregateOffer","lowPrice":499.5,"priceCurrency":"USD"}}"""),
        )!!
        assertEquals(499.5, r.price)
        assertEquals("USD", r.currency)
    }

    @Test
    fun readsProductInsideGraph() {
        val r = readJsonLdProduct(
            ld("""{"@graph":[{"@type":"WebSite"},{"@type":["Thing","Product"],"name":"G","offers":[{"price":250}]}]}"""),
        )!!
        assertEquals(250.0, r.price)
        assertEquals("G", r.title)
        assertEquals("INR", r.currency)
    }

    @Test
    fun missingOfferGivesPriceUnavailable() {
        val r = readJsonLdProduct(ld("""{"@type":"Product","name":"NoPrice","image":"https://i/x.jpg"}"""))!!
        assertNull(r.price)
        assertEquals("price unavailable", r.error)
        assertEquals("NoPrice", r.title)
        assertEquals("https://i/x.jpg", r.imageUrl)
    }

    @Test
    fun noJsonLdReturnsNull() {
        assertNull(readJsonLdProduct("<html><body>nothing</body></html>"))
    }

    @Test
    fun invalidJsonIsSkippedNotThrown() {
        assertNull(readJsonLdProduct(ld("{ broken")))
    }

    @Test
    fun nonProductTypeReturnsNull() {
        assertNull(readJsonLdProduct(ld("""{"@type":"Organization","name":"X"}""")))
    }

    @Test
    fun productArrayAtTopLevelIsRead() {
        val r = readJsonLdProduct(ld("""[{"@type":"Product","name":"P","offers":{"price":"99"}}]"""))
        assertNotNull(r)
        assertEquals(99.0, r!!.price)
    }

    @Test
    fun botCheckDetected() {
        assertTrue(looksLikeBotCheck("<html><body>Enter the characters you see below <form>captcha</form></body></html>"))
        assertTrue(looksLikeBotCheck("<html><title>Robot Check</title></html>"))
        assertTrue(looksLikeBotCheck("<html><head><title>Access Denied</title></head></html>"))
        assertFalse(looksLikeBotCheck(sample()))
    }

    @Test
    fun prefersFirstProductThatHasAPrice() {
        val r = readJsonLdProduct(
            ld("""[{"@type":"Product","name":"NoOffer"},{"@type":"Product","name":"Priced","offers":{"price":"250"}}]"""),
        )!!
        assertEquals(250.0, r.price)
        assertEquals("Priced", r.title)
    }

    @Test
    fun fallsBackToFirstProductWhenNoneHasAPrice() {
        val r = readJsonLdProduct(
            ld("""[{"@type":"Product","name":"First"},{"@type":"Product","name":"Second"}]"""),
        )!!
        assertNull(r.price)
        assertEquals("First", r.title)
    }

    @Test
    fun picksPricedProductAcrossScriptTags() {
        val html = """<html><script type="application/ld+json">{"@type":"Product","name":"A"}</script>""" +
            """<script type="application/ld+json">{"@type":"Product","name":"B","offers":{"price":10}}</script></html>"""
        assertEquals("B", readJsonLdProduct(html)!!.title)
    }
}
