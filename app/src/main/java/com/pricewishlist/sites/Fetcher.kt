package com.pricewishlist.sites

import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request

class FetchException(message: String, val httpCode: Int? = null) : IOException(message)

interface Fetcher {
    suspend fun get(url: String): String
}

private const val DESKTOP_USER_AGENT =
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) " +
        "Chrome/124.0.0.0 Safari/537.36"
private const val TIMEOUT_SECONDS = 15L
private const val SMALL_BODY_CHARS = 20_000

private val ROBOT_CHECK_MARKERS = listOf("robot check", "enter the characters you see below")
private val ACCESS_DENIED_TITLE = Regex("""<title>\s*access denied""", RegexOption.IGNORE_CASE)

/** Heuristic: true when the page is a bot-check / captcha wall rather than a real product page. */
fun looksLikeBotCheck(html: String): Boolean {
    val lower = html.lowercase()
    if (ROBOT_CHECK_MARKERS.any { lower.contains(it) }) return true
    if (ACCESS_DENIED_TITLE.containsMatchIn(html)) return true
    return lower.contains("captcha") && html.length < SMALL_BODY_CHARS
}

fun defaultHttpClient(): OkHttpClient = OkHttpClient.Builder()
    .followRedirects(true)
    .followSslRedirects(true)
    .connectTimeout(TIMEOUT_SECONDS, TimeUnit.SECONDS)
    .readTimeout(TIMEOUT_SECONDS, TimeUnit.SECONDS)
    .build()

class OkHttpFetcher(private val client: OkHttpClient = defaultHttpClient()) : Fetcher {
    override suspend fun get(url: String): String = withContext(Dispatchers.IO) {
        val request = Request.Builder()
            .url(url)
            .header("User-Agent", DESKTOP_USER_AGENT)
            .header("Accept-Language", "en-IN,en;q=0.9")
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                throw FetchException("HTTP ${response.code}", response.code)
            }
            val body = response.body.string()
            if (looksLikeBotCheck(body)) throw FetchException("blocked by bot check", response.code)
            body
        }
    }
}
