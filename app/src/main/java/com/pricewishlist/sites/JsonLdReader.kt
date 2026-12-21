package com.pricewishlist.sites

import com.pricewishlist.domain.parsePrice
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import org.jsoup.Jsoup

private const val DEFAULT_CURRENCY = "INR"
private const val PRICE_UNAVAILABLE = "price unavailable"

/**
 * Reads the schema.org Product from JSON-LD script tags; null when there is none. Prefers the first
 * Product that carries a price, falling back to the first Product when none has one.
 */
fun readJsonLdProduct(html: String): PriceResult? {
    val scripts = Jsoup.parse(html).select("script[type=application/ld+json]")
    val results = scripts.asSequence()
        .mapNotNull { runCatching { Json.parseToJsonElement(it.data()) }.getOrNull() }
        .flatMap { findProducts(it) }
        .map(::toPriceResult)
    return results.firstOrNull { it.price != null } ?: results.firstOrNull()
}

private fun findProducts(element: JsonElement): List<JsonObject> = when (element) {
    is JsonArray -> element.flatMap { findProducts(it) }
    is JsonObject -> if (isProduct(element)) listOf(element) else element["@graph"]?.let { findProducts(it) }.orEmpty()
    else -> emptyList()
}

private fun isProduct(obj: JsonObject): Boolean = when (val type = obj["@type"]) {
    is JsonPrimitive -> type.contentOrNull == "Product"
    is JsonArray -> type.any { (it as? JsonPrimitive)?.contentOrNull == "Product" }
    else -> false
}

private fun toPriceResult(product: JsonObject): PriceResult {
    val offers = offerObjects(product["offers"])
    val priced = offers.firstNotNullOfOrNull { offer -> offerPrice(offer)?.let { offer to it } }
    val currency = (priced?.first ?: offers.firstOrNull())
        ?.get("priceCurrency")?.text() ?: DEFAULT_CURRENCY
    return PriceResult(
        price = priced?.second,
        currency = currency,
        title = product["name"]?.text(),
        imageUrl = firstString(product["image"]),
        error = if (priced == null) PRICE_UNAVAILABLE else null,
    )
}

private fun offerObjects(element: JsonElement?): List<JsonObject> = when (element) {
    is JsonObject -> listOf(element)
    is JsonArray -> element.filterIsInstance<JsonObject>()
    else -> emptyList()
}

private fun offerPrice(offer: JsonObject): Double? =
    listOf("price", "lowPrice").firstNotNullOfOrNull { key -> offer[key]?.text()?.let(::parsePrice) }

private fun JsonElement.text(): String? = (this as? JsonPrimitive)?.contentOrNull

private fun firstString(element: JsonElement?): String? = when (element) {
    is JsonPrimitive -> element.contentOrNull
    is JsonArray -> element.firstNotNullOfOrNull { firstString(it) }
    is JsonObject -> element["url"]?.text()
    else -> null
}
