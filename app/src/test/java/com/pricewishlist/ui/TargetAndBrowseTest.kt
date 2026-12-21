package com.pricewishlist.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class TargetAndBrowseTest {
    @Test
    fun parseTargetAcceptsOnlyUnambiguousPrices() {
        val valid = mapOf(
            "1299" to 1299.0, " 1299 " to 1299.0, "1299.50" to 1299.5, "1,299" to 1299.0,
            "1,29,999" to 129999.0, "1,299,000" to 1299000.0, "0.5" to 0.5, "10000000" to 10_000_000.0,
        )
        for ((text, expected) in valid) assertEquals("input '$text'", expected, parseTarget(text) ?: Double.NaN, 0.0)
    }

    @Test
    fun parseTargetRejectsAmbiguousOrMalformedInput() {
        val invalid = listOf(
            "", "   ", "0", "0.0", "-5", "1e5", "1E5", "1f", "1d", "1,5", "1.234,50", "1,2999", "12,34",
            "NaN", "Infinity", "abc", "1.2.3", ".5", "5.", "1 299", "10000001", "99999999999999999999", "₹100",
        )
        for (text in invalid) assertNull("input '$text'", parseTarget(text))
    }

    @Test
    fun safeBrowseUrlAllowsOnlyHttpAndHttps() {
        assertEquals("https://www.amazon.in/dp/B0ABC12345", safeBrowseUrl("https://www.amazon.in/dp/B0ABC12345"))
        assertEquals("http://shop.test/p/1", safeBrowseUrl("  http://shop.test/p/1 "))
        assertEquals("HTTPS://shop.test/p", safeBrowseUrl("HTTPS://shop.test/p"))
        for (bad in listOf(
            "javascript:alert(1)", "file:///etc/passwd", "intent://x#Intent;scheme=http;end", "content://sms/inbox",
            "", "   ", "www.amazon.in/dp/1", "//amazon.in/dp/1", "https://", "https:///path", "http://exa mple.com",
        )) assertNull("input '$bad'", safeBrowseUrl(bad))
    }
}
