package com.obscan.app

import java.net.URI
import java.net.URLDecoder

/** Recognises the broker's redirect back to the app's redirect URL (pure JVM, unit-tested). */
object Redirects {
    fun query(url: String): Map<String, String> {
        val raw = runCatching { URI(url).rawQuery }.getOrNull() ?: return emptyMap()
        return raw.split("&").filter { it.isNotEmpty() }.associate { part ->
            val (key, value) = (part.split("=", limit = 2) + "").take(2)
            URLDecoder.decode(key, "UTF-8") to URLDecoder.decode(value, "UTF-8")
        }
    }

    /**
     * Kite: any non-Zerodha page carrying a `request_token`. Upstox: the registered redirect URL
     * (taken from the login URL's `redirect_uri`) carrying a `code`.
     */
    fun isRedirect(broker: String, url: String, upstoxRedirect: String?): Boolean {
        val host = runCatching { URI(url).host }.getOrNull() ?: return false
        val params = query(url)
        return when (broker) {
            "kite" -> params.containsKey("request_token") && !host.endsWith("zerodha.com")
            "upstox" -> upstoxRedirect != null && url.startsWith(upstoxRedirect) && params.containsKey("code")
            else -> false
        }
    }
}
