package com.pricewishlist.sites

import com.pricewishlist.domain.parsePrice
import java.net.URI
import java.net.URLEncoder
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import org.jsoup.Jsoup
import org.jsoup.nodes.Document
import org.jsoup.nodes.Element

private const val BASE = "https://www.myntra.com"
private const val MAX_SEARCH_RESULTS = 10
private const val PRICE_UNAVAILABLE = "price unavailable"
private const val STATE_MARKER = "window.__myx"
private const val PRODUCT_LINK = "a[href]"
private val PRICE_TEXT = Regex("""^(?:Rs\.?|₹|INR)\s*\d[\d,]*(?:\.\d+)?$""", RegexOption.IGNORE_CASE)
private val UNAVAILABLE_TEXT = Regex("""^(sold out|currently unavailable|out of stock)\.?$""", RegexOption.IGNORE_CASE)
private val PRODUCT_ID = Regex("""/(\d+)/buy(?:$|[/?#])""")
private val SLUG_JUNK = Regex("""[^\p{L}\p{M}\p{N}-]""")
private val WHITESPACE = Regex("""\s+""")
private val HYPHEN_RUN = Regex("""-{2,}""")
private val STRIKE_TAGS = setOf("del", "s", "strike")

/**
 * Myntra product URLs look like https://www.myntra.com/<category>/<brand>/<slug>/<numeric-id>/buy; the numeric id
 * is the dedupe key. Price comes from JSON-LD first, then the embedded `window.__myx` state JSON
 * (`pdpData.price.discounted`, `mrp` only when there is no discounted price), then main-block DOM prices.
 */
class MyntraPlugin(private val fetcher: Fetcher) : SitePlugin {
    override val id = "myntra"
    override val displayName = "Myntra"

    override fun matches(url: String): Boolean {
        val host = hostOf(url) ?: return false
        return host == "myntra.com" || host.endsWith(".myntra.com")
    }

    /**
     * Reduces a Myntra URL to https://www.myntra.com/<path> (no query, fragment or trailing slash). Short links
     * (e.g. myntr.it) are returned unchanged: they redirect at fetch time, and the repository (Task 8) resolves
     * them by following redirects before normalising again.
     */
    override fun normalizeUrl(url: String): String {
        if (!matches(url)) return url
        val uri = runCatching { URI(url.trim()) }.getOrNull() ?: return url
        return BASE + uri.rawPath.orEmpty().trimEnd('/')
    }

    override suspend fun search(query: String): List<SearchResult> {
        val slug = query.trim().lowercase().replace(WHITESPACE, "-").replace(SLUG_JUNK, "")
            .replace(HYPHEN_RUN, "-").trim('-')
        if (slug.isEmpty()) return emptyList()
        val html = fetcher.get("$BASE/${URLEncoder.encode(slug, "UTF-8")}")
        val doc = Jsoup.parse(html, BASE)
        val fromState = stateSearchResults(doc)
        return (fromState.ifEmpty { domSearchResults(doc) }).take(MAX_SEARCH_RESULTS)
    }

    override suspend fun fetchPrice(url: String): PriceResult {
        val html = fetcher.get(url)
        val doc = Jsoup.parse(html, BASE)
        val h1Title = doc.select("h1").joinToString(" ") { it.text().trim() }.trim().ifEmpty { null }
        val image = doc.selectFirst("meta[property=og:image]")?.attr("content")?.ifEmpty { null }
        val ld = readJsonLdProduct(html)
        if (ld?.price != null) return ld.copy(title = ld.title ?: h1Title, imageUrl = ld.imageUrl ?: image)
        val pdp = readState(doc).at("pdpData")
        val title = ld?.title ?: pdp.title() ?: h1Title
        val price = if (isUnavailable(doc, pdp)) null else statePrice(pdp) ?: mainBlockPrice(doc, url)
        return PriceResult(
            price = price,
            title = title,
            imageUrl = ld?.imageUrl ?: image,
            error = if (price == null) PRICE_UNAVAILABLE else null,
        )
    }

    private fun stateSearchResults(doc: Document): List<SearchResult> {
        val products = readState(doc).at("searchData", "results", "products") as? JsonArray ?: return emptyList()
        return products.mapNotNull { product ->
            val link = product.at("landingPageUrl").text()?.takeIf { it.isNotBlank() } ?: return@mapNotNull null
            val title = listOfNotNull(product.at("brand").text(), product.at("product").text())
                .joinToString(" ") { it.trim() }.trim()
            if (title.isEmpty()) return@mapNotNull null
            SearchResult(
                title = title,
                url = normalizeUrl(absolute(link)),
                imageUrl = product.at("searchImage").text()?.takeIf { it.isNotBlank() }?.replace("http://", "https://"),
                price = product.at("price").text()?.let(::parsePrice) ?: product.at("mrp").text()?.let(::parsePrice),
            )
        }
    }

    private fun domSearchResults(doc: Document): List<SearchResult> =
        doc.select("li.product-base").mapNotNull { card ->
            val href = card.selectFirst(PRODUCT_LINK)?.absUrl("href")?.ifEmpty { null } ?: return@mapNotNull null
            val title = listOf(".product-brand", ".product-product")
                .mapNotNull { card.selectFirst(it)?.text()?.trim()?.ifEmpty { null } }
                .joinToString(" ")
            if (title.isEmpty()) return@mapNotNull null
            SearchResult(
                title = title,
                url = normalizeUrl(href),
                imageUrl = card.selectFirst("img[src]")?.absUrl("src")?.ifEmpty { null },
                price = dealPrice(card),
            )
        }

    /** `pdpData.price.discounted`; `mrp` is the selling price only when there is no discounted price. */
    private fun statePrice(pdp: JsonElement?): Double? =
        pdp.at("price", "discounted").text()?.let(::parsePrice) ?: pdp.at("price", "mrp").text()?.let(::parsePrice)

    private fun JsonElement?.title(): String? =
        listOfNotNull(at("brand", "name").text(), at("name").text()).joinToString(" ") { it.trim() }.trim().ifEmpty { null }

    /**
     * DOM fallback price, scoped to the main product block so a price from a "Similar products" card is never
     * taken as this item's price: only nodes that precede the first link to ANOTHER product (`/<id>/buy` with a
     * different id than this page's own, taken from [url], else canonical/og:url). Nodes after the h1 are
     * preferred. Struck-through nodes (MRP) are never returned.
     */
    private fun mainBlockPrice(doc: Document, url: String): Double? {
        val ownId = ownId(doc, url)
        val all = doc.getAllElements()
        val boundary = all.indexOfFirst {
            it.`is`(PRODUCT_LINK) && productId(it.absUrl("href")).let { id -> id != null && id != ownId }
        }.let { if (it < 0) all.size else it }
        val h1 = all.indexOfFirst { it.tagName() == "h1" }
        val prices = (0 until boundary).filter { i ->
            PRICE_TEXT.matches(all[i].ownText().trim()) && !isStruck(all[i])
        }
        val chosen = prices.firstOrNull { it > h1 } ?: prices.firstOrNull()
        return chosen?.let { parsePrice(all[it].ownText().trim()) }
    }

    private fun ownId(doc: Document, url: String): String? =
        sequenceOf(url, doc.selectFirst("link[rel=canonical]")?.attr("href"), doc.selectFirst("meta[property=og:url]")?.attr("content"))
            .filterNotNull().firstNotNullOfOrNull { productId(it) }

    private fun productId(href: String): String? = PRODUCT_ID.find(href)?.groupValues?.get(1)

    /** First isolated, non-struck price node inside [root]. */
    private fun dealPrice(root: Element): Double? =
        root.getAllElements().asSequence()
            .filter { PRICE_TEXT.matches(it.ownText().trim()) && !isStruck(it) }
            .firstNotNullOfOrNull { parsePrice(it.ownText().trim()) }

    private fun isStruck(element: Element): Boolean =
        (listOf(element) + element.parents()).any {
            it.tagName() in STRIKE_TAGS ||
                it.attr("style").contains("line-through", ignoreCase = true) ||
                it.classNames().any { c -> c.contains("strike", true) || c.contains("mrp", true) }
        }

    /** Fail-safe: a sold-out marker can hide a real price (e.g. one size), but never reports a wrong one. */
    private fun isUnavailable(doc: Document, pdp: JsonElement?): Boolean =
        (pdp.at("flags", "outOfStock") as? JsonPrimitive)?.contentOrNull == "true" ||
            doc.getAllElements().any { UNAVAILABLE_TEXT.matches(it.ownText().trim()) }

    private fun absolute(link: String): String =
        if (link.startsWith("http", ignoreCase = true)) link else "$BASE/${link.trimStart('/')}"

    private fun readState(doc: Document): JsonElement? =
        doc.select("script").asSequence()
            .map { it.data() }
            .filter { STATE_MARKER in it }
            .mapNotNull { extractObject(it, it.indexOf(STATE_MARKER) + STATE_MARKER.length) }
            .mapNotNull { runCatching { Json.parseToJsonElement(it) }.getOrNull() }
            .firstOrNull()

    /** The balanced `{...}` literal starting at the first `{` at or after [from]; string-aware. */
    private fun extractObject(script: String, from: Int): String? {
        val start = script.indexOf('{', from).takeIf { it >= 0 } ?: return null
        var depth = 0
        var inString = false
        var escaped = false
        for (i in start until script.length) {
            val c = script[i]
            when {
                escaped -> escaped = false
                inString -> if (c == '\\') escaped = true else if (c == '"') inString = false
                c == '"' -> inString = true
                c == '{' -> depth++
                c == '}' -> if (--depth == 0) return script.substring(start, i + 1)
            }
        }
        return null
    }

    private fun JsonElement?.at(vararg keys: String): JsonElement? =
        keys.fold(this) { node, key -> (node as? JsonObject)?.get(key) }

    private fun JsonElement?.text(): String? = (this as? JsonPrimitive)?.contentOrNull

    private fun hostOf(url: String): String? =
        runCatching { URI(url.trim()).host }.getOrNull()?.lowercase()
}
