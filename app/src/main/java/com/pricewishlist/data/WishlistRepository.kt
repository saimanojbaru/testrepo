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
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.withContext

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
    val registry: SiteRegistry,
    private val notifier: Notifier,
    private val resolver: UrlResolver = OkHttpUrlResolver(),
    private val clock: () -> Long = System::currentTimeMillis,
) {
    private val items get() = db.itemDao()
    private val prices get() = db.priceDao()

    fun observeItems(): Flow<List<Item>> = items.observeAll()

    fun observeItem(id: Long): Flow<Item?> = items.observeById(id)

    fun observeAllPoints(): Flow<List<PricePoint>> = prices.observeAll()

    fun history(itemId: Long): Flow<List<PricePoint>> = prices.history(itemId)

    /** Removes the item; its price history goes with it (cascade). */
    suspend fun delete(item: Item) = items.delete(item)

    suspend fun addFromUrl(input: String): AddResult {
        val url = withScheme(input) ?: return AddResult.UnsupportedSite
        // Short links are resolved first (allowlisted hosts only): plugins match full product URLs.
        val resolved = if (hostOf(url) in SHORT_LINK_HOSTS) resolver.resolve(url) else url
        val plugin = registry.forUrl(resolved) ?: return AddResult.UnsupportedSite
        val normalized = plugin.normalizeUrl(resolved)
        if (items.getAll().any { it.url == normalized }) return AddResult.Duplicate

        val result = fetchOffMain(plugin, normalized)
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
        if (items.getAll().any { it.url == normalized }) return AddResult.Duplicate
        // The search card's price may be stale or a different variant: the first reading comes
        // from the product page, as in addFromUrl.
        val result = fetchOffMain(plugin, normalized)
        val item = newItem(r.title.ifBlank { normalized }, normalized, plugin.id, r.imageUrl)
        val price = result.price
            ?: return insertWithFailurePoint(item, result.error ?: "price unavailable")
        return insertWithFirstPoint(item, price, result.currency)
    }

    /** Adds [item] with [history] in one transaction. Returns the new id, or -1 on a duplicate url. */
    suspend fun insertImported(item: Item, history: List<PricePoint>): Long = db.withTransaction {
        val id = items.insert(item.copy(id = 0))
        if (id == -1L) return@withTransaction -1L
        history.forEach { prices.insert(it.copy(id = 0, itemId = id)) }
        id
    }

    /**
     * Inserts every entry in ONE transaction: any failure rolls all of them back. A duplicate url
     * yields -1 for that entry (not an error). Returns the new ids in order.
     */
    suspend fun insertAllImported(entries: List<Pair<Item, List<PricePoint>>>): List<Long> = db.withTransaction {
        entries.map { (item, history) ->
            val id = items.insert(item.copy(id = 0))
            if (id != -1L) history.forEach { prices.insert(it.copy(id = 0, itemId = id)) }
            id
        }
    }

    /**
     * Sets the target (a changed target forgets the old alert level) and alerts once if the latest
     * known price already meets it.
     */
    suspend fun setTarget(itemId: Long, target: Double?) {
        val alert = db.withTransaction {
            val item = items.getById(itemId) ?: return@withTransaction null
            val lastAlerted = if (target == item.targetPrice) item.lastAlertedPrice else null
            items.setTarget(itemId, target, lastAlerted)
            val last = prices.lastSuccessful(itemId)?.price ?: return@withTransaction null
            val decision = decide(last, previous = null, lowest = null, target = target, lastAlerted = lastAlerted)
            recordAlert(item.copy(targetPrice = target, lastAlertedPrice = lastAlerted), decision)
        }
        alert?.let { notifier.priceAlert(it.first, it.second) }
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
        applyReading(item.id, price, result.currency)
    }

    /** Jsoup parsing is CPU work; callers (AddScreen) run on Main. */
    private suspend fun fetchOffMain(plugin: SitePlugin, url: String): PriceResult =
        withContext(Dispatchers.Default) { fetch(plugin, url) }

    private suspend fun fetch(plugin: SitePlugin, url: String): PriceResult = try {
        plugin.fetchPrice(url)
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        PriceResult(price = null, error = failureMessage(e))
    }

    /** Read-decide-write in one transaction on a fresh row; notify only after it commits. */
    private suspend fun applyReading(itemId: Long, price: Double, currency: String) {
        val alert = db.withTransaction {
            val item = items.getById(itemId) ?: return@withTransaction null
            val previous = prices.lastSuccessful(itemId)?.price
            val lowest = prices.lowest(itemId)
            var decision = decide(price, previous, lowest, item.targetPrice, item.lastAlertedPrice)
            if (decision is Decision.NeedsVerification && confirmsFlagged(price, flaggedPrice(item))) {
                decision = decide(price, null, lowest, item.targetPrice, item.lastAlertedPrice)
            }
            if (decision is Decision.NeedsVerification) {
                prices.insert(failurePoint(itemId, "$NEEDS_VERIFICATION_PREFIX$price"))
                items.setNeedsVerification(itemId, true)
                return@withTransaction null
            }
            prices.insert(PricePoint(itemId = itemId, price = price, currency = currency, timestamp = clock(), error = null))
            if (item.needsVerification) items.setNeedsVerification(itemId, false)
            recordAlert(item, decision)
        }
        alert?.let { notifier.priceAlert(it.first, it.second) }
    }

    /** Most recent held-back reading of a flagged item, even if failed checks came after it. */
    private suspend fun flaggedPrice(item: Item): Double? {
        if (!item.needsVerification) return null
        val error = prices.lastFlagged(item.id)?.error ?: return null
        return error.removePrefix(NEEDS_VERIFICATION_PREFIX).toDoubleOrNull()
    }

    private fun confirmsFlagged(price: Double, flagged: Double?): Boolean =
        flagged != null && flagged > 0 && abs(price - flagged) / flagged <= CONFIRM_TOLERANCE

    /** Persists the alert level and returns what to notify, or null when the decision is no alert. */
    private suspend fun recordAlert(item: Item, decision: Decision): Pair<Item, Decision>? {
        val alerted = when (decision) {
            is Decision.NewLow -> decision.price
            is Decision.TargetHit -> decision.price
            else -> return null
        }
        items.setLastAlertedPrice(item.id, alerted)
        return item.copy(lastAlertedPrice = alerted) to decision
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

    private suspend fun insertWithFailurePoint(item: Item, message: String): AddResult {
        val id = db.withTransaction {
            val newId = items.insert(item)
            if (newId != -1L) prices.insert(failurePoint(newId, message))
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
