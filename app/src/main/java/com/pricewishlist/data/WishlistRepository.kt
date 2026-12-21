package com.pricewishlist.data

import androidx.room.withTransaction
import com.pricewishlist.domain.Decision
import com.pricewishlist.domain.decide
import com.pricewishlist.notify.Notifier
import com.pricewishlist.sites.PriceResult
import com.pricewishlist.sites.SearchResult
import com.pricewishlist.sites.SitePlugin
import com.pricewishlist.sites.SiteRegistry
import java.net.URI
import kotlin.math.abs
import kotlinx.coroutines.CancellationException

sealed interface AddResult {
    data class Added(val id: Long) : AddResult
    object Duplicate : AddResult
    object UnsupportedSite : AddResult
    data class Failed(val message: String) : AddResult
}

private val SHORT_LINK_HOSTS = setOf("amzn.to", "amzn.in", "dl.flipkart.com", "myntr.it")
private val HAS_SCHEME = Regex("^[a-zA-Z][a-zA-Z0-9+.-]*://")
private const val NEEDS_VERIFICATION_PREFIX = "needs verification: "
private const val CONFIRM_TOLERANCE = 0.05
private const val DEFAULT_CURRENCY = "INR"

class WishlistRepository(
    private val db: AppDatabase,
    private val registry: SiteRegistry,
    private val notifier: Notifier,
    private val resolver: UrlResolver = OkHttpUrlResolver(),
    private val clock: () -> Long = System::currentTimeMillis,
) {
    private val items get() = db.itemDao()
    private val prices get() = db.priceDao()

    suspend fun addFromUrl(input: String): AddResult {
        val url = withScheme(input) ?: return AddResult.UnsupportedSite
        val matched = registry.forUrl(url) ?: return AddResult.UnsupportedSite
        val resolved = if (hostOf(url) in SHORT_LINK_HOSTS) resolver.resolve(url) else url
        val plugin = registry.forUrl(resolved) ?: matched
        val normalized = plugin.normalizeUrl(resolved)
        if (items.getAll().any { it.url == normalized }) return AddResult.Duplicate

        val result = try {
            plugin.fetchPrice(normalized)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            return AddResult.Failed(failureMessage(e))
        }
        val price = result.price ?: return AddResult.Failed(result.error ?: "price unavailable")
        val item = newItem(
            title = result.title?.takeIf { it.isNotBlank() } ?: normalized,
            url = normalized,
            site = plugin.id,
            imageUrl = result.imageUrl,
        )
        return insertWithFirstPoint(item, price, result.currency)
    }

    suspend fun addFromSearch(r: SearchResult, site: String): AddResult {
        val plugin = registry.plugins.firstOrNull { it.id == site } ?: registry.forUrl(r.url)
            ?: return AddResult.UnsupportedSite
        val normalized = plugin.normalizeUrl(r.url)
        val item = newItem(r.title.ifBlank { normalized }, normalized, plugin.id, r.imageUrl)
        val id = items.insert(item)
        if (id == -1L) return AddResult.Duplicate
        r.price?.let { prices.insert(PricePoint(itemId = id, price = it, currency = DEFAULT_CURRENCY, timestamp = clock(), error = null)) }
        return AddResult.Added(id)
    }

    /** Adds [item] with [history] in one transaction. Returns the new id, or -1 on a duplicate url. */
    suspend fun insertImported(item: Item, history: List<PricePoint>): Long = db.withTransaction {
        val id = items.insert(item.copy(id = 0))
        if (id == -1L) return@withTransaction -1L
        history.forEach { prices.insert(it.copy(id = 0, itemId = id)) }
        id
    }

    /** Sets the target, and alerts once if the latest known price already meets it. */
    suspend fun setTarget(itemId: Long, target: Double?) {
        val item = items.getById(itemId) ?: return
        val updated = item.copy(targetPrice = target)
        items.update(updated)
        val last = prices.lastSuccessful(itemId)?.price ?: return
        val decision = decide(last, previous = null, lowest = null, target = target, lastAlerted = updated.lastAlertedPrice)
        alertIfNeeded(updated, decision)
    }

    suspend fun checkAll() {
        for (item in items.getAll()) {
            try {
                checkItem(item)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // One bad item must never stop the rest; the failure is already recorded when possible.
            }
        }
    }

    private suspend fun checkItem(item: Item) {
        val plugin = registry.plugins.firstOrNull { it.id == item.site } ?: registry.forUrl(item.url)
        if (plugin == null) {
            recordFailure(item, "unsupported site")
            return
        }
        val result = fetch(plugin, item.url)
        val price = result.price
        if (price == null) {
            recordFailure(item, result.error ?: "price unavailable")
            return
        }
        applyReading(item, price, result.currency)
    }

    private suspend fun fetch(plugin: SitePlugin, url: String): PriceResult = try {
        plugin.fetchPrice(url)
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        PriceResult(price = null, error = failureMessage(e))
    }

    private suspend fun applyReading(item: Item, price: Double, currency: String) {
        val previous = prices.lastSuccessful(item.id)?.price
        val lowest = prices.lowest(item.id)
        val flagged = flaggedPrice(item)
        var decision = decide(price, previous, lowest, item.targetPrice, item.lastAlertedPrice)
        if (decision is Decision.NeedsVerification && confirmsFlagged(price, flagged)) {
            decision = decide(price, null, lowest, item.targetPrice, item.lastAlertedPrice)
        }
        if (decision is Decision.NeedsVerification) {
            prices.insert(failurePoint(item.id, "$NEEDS_VERIFICATION_PREFIX$price"))
            items.update(item.copy(needsVerification = true))
            return
        }
        prices.insert(PricePoint(itemId = item.id, price = price, currency = currency, timestamp = clock(), error = null))
        val cleared = if (item.needsVerification) item.copy(needsVerification = false) else item
        if (cleared !== item) items.update(cleared)
        alertIfNeeded(cleared, decision)
    }

    /** Price recorded by the last check when it was held back for verification, if the item is flagged. */
    private suspend fun flaggedPrice(item: Item): Double? {
        if (!item.needsVerification) return null
        val error = prices.lastPoint(item.id)?.error ?: return null
        if (!error.startsWith(NEEDS_VERIFICATION_PREFIX)) return null
        return error.removePrefix(NEEDS_VERIFICATION_PREFIX).toDoubleOrNull()
    }

    private fun confirmsFlagged(price: Double, flagged: Double?): Boolean =
        flagged != null && flagged > 0 && abs(price - flagged) / flagged <= CONFIRM_TOLERANCE

    private suspend fun alertIfNeeded(item: Item, decision: Decision) {
        val alerted = when (decision) {
            is Decision.NewLow -> decision.price
            is Decision.TargetHit -> decision.price
            else -> return
        }
        items.update(item.copy(lastAlertedPrice = alerted))
        notifier.priceAlert(item.copy(lastAlertedPrice = alerted), decision)
    }

    private suspend fun recordFailure(item: Item, message: String) {
        prices.insert(failurePoint(item.id, message))
    }

    private suspend fun insertWithFirstPoint(item: Item, price: Double, currency: String): AddResult {
        val id = db.withTransaction {
            val newId = items.insert(item)
            if (newId != -1L) {
                prices.insert(PricePoint(itemId = newId, price = price, currency = currency, timestamp = clock(), error = null))
            }
            newId
        }
        return if (id == -1L) AddResult.Duplicate else AddResult.Added(id)
    }

    private fun failurePoint(itemId: Long, message: String) =
        PricePoint(itemId = itemId, price = null, currency = DEFAULT_CURRENCY, timestamp = clock(), error = message)

    private fun newItem(title: String, url: String, site: String, imageUrl: String?) = Item(
        title = title,
        url = url,
        site = site,
        imageUrl = imageUrl,
        targetPrice = null,
        needsVerification = false,
        lastAlertedPrice = null,
        addedAt = clock(),
    )

    private fun failureMessage(e: Exception): String = e.message?.takeIf { it.isNotBlank() } ?: e.javaClass.simpleName

    private fun withScheme(input: String): String? {
        val trimmed = input.trim()
        if (trimmed.isEmpty() || trimmed.any { it.isWhitespace() }) return null
        val url = if (HAS_SCHEME.containsMatchIn(trimmed)) trimmed else "https://$trimmed"
        val scheme = url.substringBefore("://").lowercase()
        return if (scheme == "http" || scheme == "https") url else null
    }

    private fun hostOf(url: String): String? =
        runCatching { URI(url).host?.lowercase()?.removePrefix("www.") }.getOrNull()
}
