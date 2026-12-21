package com.pricewishlist.sites

import com.pricewishlist.domain.parsePrice
import java.net.URI
import java.net.URLEncoder
import org.jsoup.Jsoup
import org.jsoup.nodes.Document
import org.jsoup.nodes.Element

private const val BASE = "https://www.flipkart.com"
private const val MAX_SEARCH_RESULTS = 10
private const val PRICE_UNAVAILABLE = "price unavailable"
private const val PRODUCT_LINK = "a[href*=/p/itm]"
private val PRICE_TEXT = Regex("""^₹\s*\d[\d,]*(?:\.\d+)?$""")
private val UNAVAILABLE_TEXT = Regex("""^(sold out|currently unavailable|out of stock)\.?$""", RegexOption.IGNORE_CASE)
private val SPONSORED_TEXT = Regex("""^(sponsored|ad)$""", RegexOption.IGNORE_CASE)
private val TITLE_MORE = Regex("""(?:\s*(?:\.\.\.|…)\s*more|\s+more)$""")
private val STRIKE_TAGS = setOf("del", "s", "strike")

/**
 * Flipkart's class names are obfuscated and change often, so this plugin relies on stable structure:
 * product links containing `/p/itm`, the `pid` query parameter, `₹` text nodes, inline
 * `line-through` styling (the struck-through MRP) and JSON-LD.
 */
class FlipkartPlugin(private val fetcher: Fetcher) : SitePlugin {
    override val id = "flipkart"
    override val displayName = "Flipkart"

    override fun matches(url: String): Boolean {
        val host = hostOf(url) ?: return false
        return host == "flipkart.com" || host.endsWith(".flipkart.com")
    }

    /**
     * Reduces a product URL to https://www.flipkart.com/<path>?pid=<PID> (pid only; lid, marketplace,
     * otracker etc. are dropped). dl.flipkart.com short links are returned unchanged: they redirect at
     * fetch time, and the repository (Task 8) resolves them by following redirects before normalising again.
     */
    override fun normalizeUrl(url: String): String {
        val uri = runCatching { URI(url.trim()) }.getOrNull() ?: return url
        val host = uri.host?.lowercase() ?: return url
        if (host == "dl.flipkart.com") return url
        if (!matches(url)) return url
        val pid = pidOf(uri.rawQuery)
        return BASE + uri.rawPath.orEmpty() + (pid?.let { "?pid=$it" } ?: "")
    }

    override suspend fun search(query: String): List<SearchResult> {
        val html = fetcher.get("$BASE/search?q=${URLEncoder.encode(query.trim(), "UTF-8")}")
        val doc = Jsoup.parse(html, BASE)
        val results = LinkedHashMap<String, SearchResult>()
        for (anchor in doc.select(PRODUCT_LINK)) {
            val key = productKey(anchor.absUrl("href")) ?: continue
            if (key in results) continue
            toSearchResult(cardOf(anchor, key))?.let { results[key] = it }
            if (results.size >= MAX_SEARCH_RESULTS) break
        }
        return results.values.toList()
    }

    override suspend fun fetchPrice(url: String): PriceResult {
        val html = fetcher.get(url)
        val doc = Jsoup.parse(html, BASE)
        val title = doc.selectFirst("h1")?.text()?.let(::cleanTitle)?.ifEmpty { null }
        val image = doc.selectFirst("meta[property=og:image]")?.attr("content")?.ifEmpty { null }
        val ld = readJsonLdProduct(html)
        if (ld?.price != null) return ld.copy(title = ld.title ?: title, imageUrl = ld.imageUrl ?: image)
        val price = if (isUnavailable(doc)) null else mainBlockPrice(doc, url)
        if (price != null) return PriceResult(price = price, title = ld?.title ?: title, imageUrl = ld?.imageUrl ?: image)
        return PriceResult(
            price = null,
            title = ld?.title ?: title ?: doc.title().substringBefore(" Price in India").ifEmpty { null },
            imageUrl = ld?.imageUrl ?: image,
            error = PRICE_UNAVAILABLE,
        )
    }

    private fun toSearchResult(card: Element): SearchResult? {
        if (card.getAllElements().any { SPONSORED_TEXT.matches(it.ownText().trim()) }) return null
        val links = card.select(PRODUCT_LINK)
        val link = links.firstOrNull() ?: return null
        val title = links.map { it.text().trim() }.maxByOrNull { it.length }.orEmpty()
        if (title.isEmpty()) return null
        return SearchResult(
            title = title,
            url = normalizeUrl(link.absUrl("href")),
            imageUrl = card.selectFirst("img[src]")?.absUrl("src")?.ifEmpty { null },
            price = dealPrice(card),
        )
    }

    /** The largest ancestor of [anchor] that still contains only this one product's links. */
    private fun cardOf(anchor: Element, key: String): Element {
        var card = anchor
        while (true) {
            val parent = card.parent() ?: return card
            if (parent.tagName() == "body" || parent.tagName() == "html") return card
            val keys = parent.select(PRODUCT_LINK).mapNotNull { productKey(it.absUrl("href")) }.toSet()
            if (keys != setOf(key)) return card
            card = parent
        }
    }

    /**
     * DOM fallback price, scoped to the main product block so a price from a "Similar products" /
     * recommendation card is never taken as this item's price. Rule: only nodes that precede the first
     * link to ANOTHER product (a `/p/itm` link whose pid differs from this page's own pid; the own pid
     * comes from [url], else canonical/og:url, else any product link counts as "another"). Among those,
     * nodes after the page's h1 are preferred. Note the sold-out suppression in [fetchPrice] is a
     * deliberate fail-safe: it can hide a real price, but never reports a wrong one.
     */
    private fun mainBlockPrice(doc: Document, url: String): Double? {
        val ownKey = ownKey(doc, url)
        val all = doc.getAllElements()
        val boundary = all.indexOfFirst {
            it.`is`(PRODUCT_LINK) && productKey(it.absUrl("href")).let { k -> k == null || !k.equals(ownKey, true) }
        }.let { if (it < 0) all.size else it }
        val h1 = all.indexOfFirst { it.tagName() == "h1" }
        val prices = (0 until boundary).filter { i ->
            val e = all[i]
            PRICE_TEXT.matches(e.ownText().trim()) && !isStruck(e)
        }
        val chosen = prices.firstOrNull { it > h1 } ?: prices.firstOrNull()
        return chosen?.let { parsePrice(all[it].ownText().trim()) }
    }

    private fun ownKey(doc: Document, url: String): String? =
        sequenceOf(url, doc.selectFirst("link[rel=canonical]")?.attr("href"), doc.selectFirst("meta[property=og:url]")?.attr("content"))
            .filterNotNull().firstNotNullOfOrNull { productKey(it) }

    private fun cleanTitle(raw: String): String = raw.trim().replace(TITLE_MORE, "").trim()

    /** First isolated "₹<number>" node that is not struck through (the struck-through one is the MRP). */
    private fun dealPrice(root: Element): Double? =
        root.getAllElements().asSequence()
            .filter { PRICE_TEXT.matches(it.ownText().trim()) && !isStruck(it) }
            .firstNotNullOfOrNull { parsePrice(it.ownText().trim()) }

    private fun isStruck(element: Element): Boolean =
        (listOf(element) + element.parents()).any {
            it.tagName() in STRIKE_TAGS || it.attr("style").contains("line-through", ignoreCase = true)
        }

    private fun isUnavailable(doc: Document): Boolean =
        doc.getAllElements().any { UNAVAILABLE_TEXT.matches(it.ownText().trim()) }

    private fun productKey(href: String): String? =
        pidOf(runCatching { URI(href).rawQuery }.getOrNull())
            ?: Regex("""/p/(itm\w+)""").find(href)?.groupValues?.get(1)

    private fun pidOf(rawQuery: String?): String? =
        rawQuery?.split('&')
            ?.map { it.substringBefore('=') to it.substringAfter('=', "") }
            ?.firstOrNull { (key, value) -> key.equals("pid", ignoreCase = true) && value.isNotEmpty() }
            ?.second

    private fun hostOf(url: String): String? =
        runCatching { URI(url.trim()).host }.getOrNull()?.lowercase()
}
