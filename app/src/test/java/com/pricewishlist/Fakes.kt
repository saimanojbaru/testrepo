package com.pricewishlist

import com.pricewishlist.data.UrlResolver
import com.pricewishlist.domain.Decision
import com.pricewishlist.data.Item
import com.pricewishlist.notify.Notifier
import com.pricewishlist.sites.PriceResult
import com.pricewishlist.sites.SearchResult
import com.pricewishlist.sites.SitePlugin

/** Scriptable plugin: [responses] maps normalised url -> queue of outcomes (PriceResult or Throwable). */
class FakeSitePlugin : SitePlugin {
    override val id = "fake"
    override val displayName = "Fake"
    val responses = mutableMapOf<String, ArrayDeque<Any>>()

    /** Runs at the start of every fetch, i.e. while a check is in flight. */
    var onFetch: (suspend () -> Unit)? = null

    fun enqueue(url: String, vararg outcomes: Any) {
        responses.getOrPut(url) { ArrayDeque() }.addAll(outcomes)
    }

    override fun matches(url: String) = "fake.test" in url
    override fun normalizeUrl(url: String) = url.substringBefore('?')
    override suspend fun search(query: String): List<SearchResult> = emptyList()
    override suspend fun fetchPrice(url: String): PriceResult {
        onFetch?.invoke()
        val queue = responses[url] ?: error("no response scripted for $url")
        val next = if (queue.size > 1) queue.removeFirst() else queue.first()
        if (next is Throwable) throw next
        return next as PriceResult
    }
}

fun priced(price: Double) = PriceResult(price = price, title = "Thing", imageUrl = "https://img.test/a.png")

class FakeNotifier : Notifier {
    val alerts = mutableListOf<Pair<Item, Decision>>()
    override fun priceAlert(item: Item, decision: Decision) {
        alerts += item to decision
    }
}

class FakeResolver(private val map: Map<String, String> = emptyMap()) : UrlResolver {
    override suspend fun resolve(url: String) = map[url] ?: url
}
