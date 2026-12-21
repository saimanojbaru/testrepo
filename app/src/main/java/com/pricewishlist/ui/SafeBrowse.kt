package com.pricewishlist.ui

import java.net.URI

/**
 * [url] trimmed if it is an absolute http/https URL with a host, else null. Stored item URLs come from
 * scraped pages/imports, so only web schemes may ever reach an ACTION_VIEW intent.
 */
fun safeBrowseUrl(url: String): String? {
    val trimmed = url.trim()
    val uri = runCatching { URI(trimmed) }.getOrNull() ?: return null
    val scheme = uri.scheme?.lowercase()
    if (scheme != "http" && scheme != "https") return null
    return trimmed.takeIf { !uri.host.isNullOrBlank() }
}
