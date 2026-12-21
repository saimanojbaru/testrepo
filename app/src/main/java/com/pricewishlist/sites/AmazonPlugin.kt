package com.pricewishlist.sites

import com.pricewishlist.domain.parsePrice
import java.net.URI
import java.net.URLEncoder
import org.jsoup.Jsoup
import org.jsoup.nodes.Document
import org.jsoup.nodes.Element

private const val BASE = "https://www.amazon.in"
private const val MAX_SEARCH_RESULTS = 10
private const val PRICE_UNAVAILABLE = "price unavailable"
private val ASIN_PATH = Regex(
    """/(?:dp|gp/product|gp/aw/d|gp/offer-listing|exec/obidos/ASIN|exec/obidos/tg/detail/-|product-reviews)/""" +
        """([A-Za-z0-9]{10})(?:[/?#]|$)""",
)
private val SHORT_HOSTS = setOf("amzn.to", "amzn.in")
private val PRICE_TO_PAY_SELECTORS = listOf(
    "#corePrice_desktop .priceToPay .a-offscreen",
    "#corePrice_feature_div .priceToPay .a-offscreen",
    ".priceToPay .a-offscreen",
    "#corePrice_feature_div .apexPriceToPay .a-offscreen",
    "#corePrice_feature_div .a-price:not([data-a-strike]) .a-offscreen",
    "#corePrice_desktop .a-price:not([data-a-strike]) .a-offscreen",
)

class AmazonPlugin(private val fetcher: Fetcher) : SitePlugin {
    override val id = "amazon"
    override val displayName = "Amazon"

    override fun matches(url: String): Boolean {
        val host = hostOf(url) ?: return false
        return host in SHORT_HOSTS || host.isAmazonHost()
    }

    /**
     * Reduces a product URL to https://www.amazon.in/dp/<ASIN>. Short links (amzn.to / amzn.in)
     * carry no ASIN, so they are returned unchanged: redirects are resolved at fetch time, and the
     * repository (Task 8) resolves short links by following redirects before normalising again.
     */
    override fun normalizeUrl(url: String): String {
        val path = runCatching { URI(url.trim()).rawPath }.getOrNull() ?: return url
        val asin = ASIN_PATH.find(path)?.groupValues?.get(1) ?: return url
        return "$BASE/dp/${asin.uppercase()}"
    }

    override suspend fun search(query: String): List<SearchResult> {
        val html = fetcher.get("$BASE/s?k=${URLEncoder.encode(query.trim(), "UTF-8")}")
        return Jsoup.parse(html, BASE).select("div[data-component-type=s-search-result][data-asin]")
            .mapNotNull(::toSearchResult)
            .take(MAX_SEARCH_RESULTS)
    }

    override suspend fun fetchPrice(url: String): PriceResult {
        val html = fetcher.get(url)
        val doc = Jsoup.parse(html, BASE)
        val title = doc.selectFirst("#productTitle")?.text()?.trim()?.ifEmpty { null }
        val image = doc.selectFirst("#landingImage")?.let { it.attr("data-old-hires").ifEmpty { it.attr("src") } }
            ?.ifEmpty { null }
        val price = priceToPay(doc)
        if (price != null) return PriceResult(price = price, title = title, imageUrl = image)
        val ld = readJsonLdProduct(html)
        if (ld?.price != null) return ld.copy(title = ld.title ?: title, imageUrl = ld.imageUrl ?: image)
        return PriceResult(price = null, title = title, imageUrl = image, error = PRICE_UNAVAILABLE)
    }

    private fun priceToPay(doc: Document): Double? =
        PRICE_TO_PAY_SELECTORS.firstNotNullOfOrNull { sel ->
            doc.selectFirst(sel)?.text()?.let(::parsePrice)
        }

    private fun toSearchResult(item: Element): SearchResult? {
        val asin = item.attr("data-asin").trim()
        if (asin.length != 10) return null
        if (isSponsored(item)) return null
        val title = item.selectFirst("h2")?.text()?.trim().orEmpty()
        if (title.isEmpty()) return null
        val price = item.selectFirst(".a-price:not([data-a-strike]) .a-offscreen")?.text()?.let(::parsePrice)
        return SearchResult(
            title = title,
            url = "$BASE/dp/${asin.uppercase()}",
            imageUrl = item.selectFirst("img.s-image")?.attr("src")?.ifEmpty { null },
            price = price,
        )
    }

    private fun isSponsored(item: Element): Boolean =
        item.hasClass("AdHolder") ||
            item.selectFirst("a[href*=/sspa/click], .AdHolder, .puis-sponsored-label-text") != null ||
            (item.text().contains("Sponsored", ignoreCase = true) &&
                item.selectFirst(".puis-label-popover-default") != null)

    private fun hostOf(url: String): String? =
        runCatching { URI(url.trim()).host }.getOrNull()?.lowercase()

    private fun String.isAmazonHost(): Boolean =
        this == "amazon.in" || this == "amazon.com" || endsWith(".amazon.in") || endsWith(".amazon.com")
}
