package com.pricewishlist.sites

data class SearchResult(
    val title: String,
    val url: String,
    val imageUrl: String?,
    val price: Double?,
)

data class PriceResult(
    val price: Double?,
    val currency: String = "INR",
    val title: String? = null,
    val imageUrl: String? = null,
    val error: String? = null,
)

interface SitePlugin {
    val id: String
    val displayName: String
    fun matches(url: String): Boolean
    fun normalizeUrl(url: String): String
    suspend fun search(query: String): List<SearchResult>
    suspend fun fetchPrice(url: String): PriceResult
}
