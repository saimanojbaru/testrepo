package com.pricewishlist.sites

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class OkHttpFetcherTest {
    private fun withServer(vararg responses: MockResponse, block: (MockWebServer) -> Unit) {
        MockWebServer().use { server ->
            responses.forEach { server.enqueue(it) }
            server.start()
            block(server)
        }
    }

    @Test
    fun returnsBodyAndSendsBrowserUserAgent() = withServer(MockResponse().setBody("<html>ok</html>")) { s ->
        val body = runBlocking { OkHttpFetcher().get(s.url("/p").toString()) }
        assertEquals("<html>ok</html>", body)
        assertTrue(s.takeRequest().getHeader("User-Agent")!!.contains("Mozilla"))
    }

    @Test
    fun followsRedirects() = withServer(
        MockResponse().setResponseCode(302).setHeader("Location", "/final"),
        MockResponse().setBody("final"),
    ) { s ->
        assertEquals("final", runBlocking { OkHttpFetcher().get(s.url("/start").toString()) })
    }

    @Test
    fun throwsFetchExceptionOnHttpError() = withServer(MockResponse().setResponseCode(503)) { s ->
        try {
            runBlocking { OkHttpFetcher().get(s.url("/").toString()) }
            fail("expected FetchException")
        } catch (e: FetchException) {
            assertEquals(503, e.httpCode)
        }
    }

    @Test
    fun throwsFetchExceptionOnBotCheckPage() =
        withServer(MockResponse().setBody("<html><title>Robot Check</title></html>")) { s ->
            try {
                runBlocking { OkHttpFetcher().get(s.url("/").toString()) }
                fail("expected FetchException")
            } catch (e: FetchException) {
                assertTrue(e.message!!.contains("bot"))
            }
        }
}
