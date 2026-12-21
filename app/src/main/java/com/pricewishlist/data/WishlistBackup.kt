package com.pricewishlist.data

import java.net.URI
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

class BackupFormatException(message: String) : Exception(message)

data class ImportResult(val added: Int, val skippedDuplicates: Int, val skippedInvalid: Int)

const val BACKUP_VERSION = 1
const val MAX_BACKUP_CHARS = 10 * 1024 * 1024
private const val MAX_ITEMS = 2_000
private const val MAX_HISTORY = 5_000
private const val MAX_TITLE = 300
private const val MAX_URL = 2_048
private const val MAX_SHORT_TEXT = 300
private const val MAX_PRICE = 10_000_000.0
private const val MAX_FUTURE_MS = 24L * 60 * 60 * 1000
private const val DEFAULT_CURRENCY = "INR"

@Serializable
private data class BackupFile(val version: Int, val exportedAt: Long, val items: List<BackupItem>)

@Serializable
private data class BackupItem(
    val title: String,
    val url: String,
    val site: String,
    val imageUrl: String?,
    val targetPrice: Double?,
    val addedAt: Long,
    val needsVerification: Boolean,
    val lastAlertedPrice: Double?,
    val history: List<BackupPoint>,
)

@Serializable
private data class BackupPoint(val price: Double?, val currency: String, val timestamp: Long, val error: String?)

/** A validated item waiting to be inserted. */
private data class Parsed(val item: Item, val history: List<PricePoint>)

/** Export/import of the wishlist. Import treats the file as untrusted and validates everything first. */
object WishlistBackup {
    private val json = Json { encodeDefaults = true; ignoreUnknownKeys = true }

    fun export(items: List<Item>, history: Map<Long, List<PricePoint>>, exportedAt: Long = System.currentTimeMillis()): String {
        val file = BackupFile(
            version = BACKUP_VERSION,
            exportedAt = exportedAt,
            items = items.map { item ->
                BackupItem(
                    title = item.title, url = item.url, site = item.site, imageUrl = item.imageUrl,
                    targetPrice = item.targetPrice, addedAt = item.addedAt,
                    needsVerification = item.needsVerification, lastAlertedPrice = item.lastAlertedPrice,
                    history = history[item.id].orEmpty().map { BackupPoint(it.price, it.currency, it.timestamp, it.error) },
                )
            },
        )
        return json.encodeToString(file)
    }

    suspend fun import(text: String, repo: WishlistRepository, now: Long = System.currentTimeMillis()): ImportResult {
        if (text.length > MAX_BACKUP_CHARS) throw BackupFormatException("Backup file is too large")
        val rawItems = parseItems(text)
        val taken = HashSet<String>()
        var invalid = 0
        val parsed = ArrayList<Parsed>()
        rawItems.forEachIndexed { index, element ->
            val entry = if (index < MAX_ITEMS) parseItem(element, repo, now) else null
            if (entry == null) invalid++ else parsed += entry
        }
        val unique = parsed.filter { taken.add(it.item.url) }
        val ids = repo.insertAllImported(unique.map { it.item to it.history })
        val added = ids.count { it != -1L }
        val duplicates = parsed.size - added
        return ImportResult(added, duplicates, invalid)
    }

    private fun parseItems(text: String): JsonArray {
        val root = try {
            json.parseToJsonElement(text)
        } catch (e: SerializationException) {
            throw BackupFormatException("Not valid JSON")
        } catch (e: IllegalArgumentException) {
            throw BackupFormatException("Not valid JSON")
        }
        val obj = root as? JsonObject ?: throw BackupFormatException("Not a backup file")
        val version = (obj["version"] as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toIntOrNull()
            ?: throw BackupFormatException("Missing backup version")
        if (version != BACKUP_VERSION) throw BackupFormatException("Unsupported backup version $version")
        return obj["items"] as? JsonArray ?: throw BackupFormatException("Missing items")
    }

    private fun parseItem(element: JsonElement, repo: WishlistRepository, now: Long): Parsed? {
        val obj = element as? JsonObject ?: return null
        val rawUrl = obj.string("url")?.trim()?.takeIf { it.isNotEmpty() && it.length <= MAX_URL } ?: return null
        if (!isWebUrl(rawUrl)) return null
        val plugin = repo.registry.forUrl(rawUrl) ?: return null
        val url = plugin.normalizeUrl(rawUrl).takeIf { it.isNotBlank() && isWebUrl(it) } ?: return null
        val title = obj.string("title")?.trim().orEmpty().take(MAX_TITLE).ifBlank { hostOf(url) ?: url }
        val item = Item(
            title = title,
            url = url,
            site = plugin.id,
            imageUrl = obj.string("imageUrl")?.takeIf { it.length <= MAX_URL && isWebUrl(it) },
            targetPrice = obj.number("targetPrice")?.takeIf { isSanePrice(it) },
            needsVerification = (obj["needsVerification"] as? JsonPrimitive)?.takeIf { !it.isString }?.content == "true",
            lastAlertedPrice = obj.number("lastAlertedPrice")?.takeIf { it.isFinite() && it > 0 },
            addedAt = obj.long("addedAt")?.takeIf { it >= 0 }?.coerceAtMost(now + MAX_FUTURE_MS) ?: now,
        )
        return Parsed(item, parseHistory(obj["history"], now))
    }

    private fun parseHistory(element: JsonElement?, now: Long): List<PricePoint> {
        val array = element as? JsonArray ?: return emptyList()
        return array.mapNotNull { parsePoint(it, now) }.sortedBy { it.timestamp }.takeLast(MAX_HISTORY)
    }

    private fun parsePoint(element: JsonElement, now: Long): PricePoint? {
        val obj = element as? JsonObject ?: return null
        val timestamp = obj.long("timestamp")?.takeIf { it >= 0 }?.coerceAtMost(now + MAX_FUTURE_MS) ?: return null
        val priceElement = obj["price"]
        val price = if (priceElement == null || priceElement is JsonNull) null else obj.number("price") ?: return null
        if (price != null && !isSanePrice(price)) return null
        val error = obj.string("error")?.take(MAX_SHORT_TEXT)
        if (price == null && error == null) return null
        return PricePoint(
            itemId = 0,
            price = price,
            currency = obj.string("currency")?.take(MAX_CURRENCY).orEmpty().ifBlank { DEFAULT_CURRENCY },
            timestamp = timestamp,
            error = error,
        )
    }

    private const val MAX_CURRENCY = 8

    private fun isSanePrice(value: Double) = value.isFinite() && value > 0 && value <= MAX_PRICE

    private fun isWebUrl(url: String): Boolean {
        val uri = runCatching { URI(url) }.getOrNull() ?: return false
        val scheme = uri.scheme?.lowercase()
        return (scheme == "http" || scheme == "https") && !uri.host.isNullOrBlank()
    }

    private fun hostOf(url: String): String? = runCatching { URI(url).host }.getOrNull()

    private fun JsonObject.string(key: String): String? =
        (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content

    private fun JsonObject.number(key: String): Double? =
        (this[key] as? JsonPrimitive)?.content?.toDoubleOrNull()

    private fun JsonObject.long(key: String): Long? =
        (this[key] as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toLongOrNull()
}
