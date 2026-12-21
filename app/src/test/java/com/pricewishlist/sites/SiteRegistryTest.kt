package com.pricewishlist.sites

import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Test

class SiteRegistryTest {
    private class FakePlugin(override val id: String, private val host: String) : SitePlugin {
        override val displayName = id
        override fun matches(url: String) = url.contains(host)
        override fun normalizeUrl(url: String) = url
        override suspend fun search(query: String) = emptyList<SearchResult>()
        override suspend fun fetchPrice(url: String) = PriceResult(null, "INR", null, null, "x")
    }

    private val noopFetcher = object : Fetcher {
        override suspend fun get(url: String): String = ""
    }

    @Test
    fun unknownHostReturnsNull() {
        assertNull(SiteRegistry.default(noopFetcher).forUrl("https://unknown.example/p/1"))
    }

    @Test
    fun returnsFirstMatchingPlugin() {
        val a = FakePlugin("a", "shop-a.com")
        val b = FakePlugin("b", "shop-b.com")
        val registry = SiteRegistry(listOf(a, b))
        assertSame(b, registry.forUrl("https://shop-b.com/x"))
        assertNull(registry.forUrl("https://other.com"))
    }
}
