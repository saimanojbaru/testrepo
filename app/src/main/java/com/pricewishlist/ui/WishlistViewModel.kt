package com.pricewishlist.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.pricewishlist.data.AddResult
import com.pricewishlist.data.Item
import com.pricewishlist.data.PricePoint
import com.pricewishlist.data.WishlistRepository
import com.pricewishlist.sites.SearchResult
import com.pricewishlist.sites.SitePlugin
import com.pricewishlist.sites.SiteRegistry
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.supervisorScope
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

private const val SUBSCRIPTION_TIMEOUT_MS = 5_000L
private val URL_PATTERN = Regex("""https?://\S+""", RegexOption.IGNORE_CASE)
private const val TRAILING_PUNCTUATION = ".,;:!?)]}>\"'"

enum class Trend { UP, DOWN, FLAT, UNKNOWN }

data class ItemRow(
    val item: Item,
    val current: Double?,
    val lowest: Double?,
    val trend: Trend,
    val priceUnavailable: Boolean,
)

data class SiteResults(val site: String, val displayName: String, val results: List<SearchResult>, val error: String?)

data class SearchState(val results: List<SiteResults>, val loading: Boolean)

/** First http/https URL in [text] with trailing punctuation trimmed, or null. Used by the share receiver. */
fun extractFirstUrl(text: String): String? =
    URL_PATTERN.find(text)?.value?.trimEnd { it in TRAILING_PUNCTUATION }?.takeIf { it.length > "https://".length }

/** [points] must be ordered oldest first. */
fun buildRow(item: Item, points: List<PricePoint>): ItemRow {
    val successful = points.mapNotNull { it.price }
    val current = successful.lastOrNull()
    val trend = if (successful.size < 2) Trend.UNKNOWN else when {
        successful.last() > successful[successful.size - 2] -> Trend.UP
        successful.last() < successful[successful.size - 2] -> Trend.DOWN
        else -> Trend.FLAT
    }
    return ItemRow(item, current, successful.minOrNull(), trend, priceUnavailable = points.lastOrNull()?.price == null && points.isNotEmpty())
}

class WishlistViewModel(
    private val repository: WishlistRepository,
    private val registry: SiteRegistry,
    private val dispatcher: CoroutineDispatcher = Dispatchers.IO,
) : ViewModel() {

    /** Null until the first database emission, so the UI can show progress instead of a false empty state. */
    val items: StateFlow<List<ItemRow>?> = combine(repository.observeItems(), repository.observeAllPoints()) { items, points ->
        val byItem = points.groupBy { it.itemId }
        items.map { buildRow(it, byItem[it.id].orEmpty()) }
    }.flowOn(dispatcher).stateIn(viewModelScope, SharingStarted.WhileSubscribed(SUBSCRIPTION_TIMEOUT_MS), null)

    private val messageChannel = Channel<String>(Channel.BUFFERED)

    /** One-shot messages (e.g. "Added") shown by the wishlist screen after the Add screen closes. */
    val messages: Flow<String> = messageChannel.receiveAsFlow()

    private val busyState = MutableStateFlow(false)

    /** True while an export/import runs; the Settings buttons are disabled meanwhile. */
    val busy: StateFlow<Boolean> = busyState

    /**
     * Runs [task] (export/import) in the ViewModel's scope so it survives rotation, and never
     * cancelled half-way. Ignored while another one runs. Its returned text is posted as a message.
     */
    fun runBackup(task: suspend () -> String) {
        if (!busyState.compareAndSet(false, true)) return
        viewModelScope.launch(dispatcher) {
            try {
                val message = withContext(NonCancellable) { task() }
                postMessage(message)
            } finally {
                busyState.value = false
            }
        }
    }

    fun postMessage(message: String) {
        messageChannel.trySend(message)
    }

    fun item(id: Long): Flow<Item?> = repository.observeItem(id)

    fun history(itemId: Long): Flow<List<PricePoint>> = repository.history(itemId)

    /** Queries every site in parallel; a site that fails reports its own error and the others still show. */
    fun search(query: String): Flow<SearchState> {
        val trimmed = query.trim()
        if (trimmed.isEmpty()) return flowOf(SearchState(emptyList(), loading = false))
        val plugins = registry.plugins
        return channelFlow {
            send(SearchState(emptyList(), loading = plugins.isNotEmpty()))
            val lock = Mutex()
            var collected = emptyList<SiteResults>()
            supervisorScope {
                for (plugin in plugins) {
                    launch {
                        val outcome = searchSite(plugin, trimmed)
                        lock.withLock {
                            collected = (collected + outcome).sortedBy { r -> plugins.indexOfFirst { it.id == r.site } }
                            send(SearchState(collected, loading = collected.size < plugins.size))
                        }
                    }
                }
            }
        }.flowOn(dispatcher)
    }

    private suspend fun searchSite(plugin: SitePlugin, query: String): SiteResults = try {
        SiteResults(plugin.id, plugin.displayName, plugin.search(query), error = null)
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        SiteResults(plugin.id, plugin.displayName, emptyList(), e.message?.takeIf { it.isNotBlank() } ?: e.javaClass.simpleName)
    }

    suspend fun addFromUrl(url: String): AddResult = repository.addFromUrl(url)

    suspend fun addFromSearch(result: SearchResult, site: String): AddResult = repository.addFromSearch(result, site)

    fun setTarget(itemId: Long, target: Double?) {
        viewModelScope.launch(dispatcher) { repository.setTarget(itemId, target) }
    }

    fun delete(item: Item) {
        viewModelScope.launch(dispatcher) { repository.delete(item) }
    }
}
