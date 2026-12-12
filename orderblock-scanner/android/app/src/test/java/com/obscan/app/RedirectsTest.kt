package com.obscan.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class RedirectsTest {
    private val upstoxRedirect = "https://127.0.0.1/obscan-login"

    @Test
    fun kiteRedirectWithRequestTokenIsCaught() {
        val url = "https://127.0.0.1/obscan-login?action=login&type=login&status=success&request_token=abc123"
        assertTrue(Redirects.isRedirect("kite", url, null))
    }

    @Test
    fun kiteOwnPagesAreNotCaught() {
        assertFalse(Redirects.isRedirect("kite", "https://kite.zerodha.com/connect/finish?request_token=abc", null))
        assertFalse(Redirects.isRedirect("kite", "https://kite.zerodha.com/connect/login?api_key=k&v=3", null))
        assertFalse(Redirects.isRedirect("kite", "https://127.0.0.1/obscan-login?status=cancelled", null))
    }

    @Test
    fun upstoxRedirectNeedsMatchingUrlAndCode() {
        assertTrue(Redirects.isRedirect("upstox", "$upstoxRedirect?code=xyz", upstoxRedirect))
        assertFalse(Redirects.isRedirect("upstox", "$upstoxRedirect?error=denied", upstoxRedirect))
        assertFalse(Redirects.isRedirect("upstox", "https://login.upstox.com/?code=xyz", upstoxRedirect))
        assertFalse(Redirects.isRedirect("upstox", "$upstoxRedirect?code=xyz", null))
    }

    @Test
    fun oddUrlsNeverMatch() {
        assertFalse(Redirects.isRedirect("kite", "about:blank", null))
        assertFalse(Redirects.isRedirect("kite", "not a url ?request_token=1", null))
        assertFalse(Redirects.isRedirect("angel", "https://127.0.0.1/?code=1", upstoxRedirect))
    }

    @Test
    fun queryDecodesValues() {
        assertEquals(mapOf("a" to "1 2", "b" to "", "c" to "x=y"), Redirects.query("https://h/p?a=1+2&b&c=x%3Dy"))
        assertEquals(emptyMap<String, String>(), Redirects.query("https://h/p"))
    }
}
