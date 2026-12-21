package com.pricewishlist.data

import com.pricewishlist.sites.defaultHttpClient
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request

/** Follows redirects of short links. Never throws on network failure: returns the input instead. */
interface UrlResolver {
    suspend fun resolve(url: String): String
}

class OkHttpUrlResolver(private val client: OkHttpClient = defaultHttpClient()) : UrlResolver {
    override suspend fun resolve(url: String): String = withContext(Dispatchers.IO) {
        try {
            val request = Request.Builder().url(url).head().build()
            client.newCall(request).execute().use { it.request.url.toString() }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            url
        }
    }
}
