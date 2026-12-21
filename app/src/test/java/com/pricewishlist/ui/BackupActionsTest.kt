package com.pricewishlist.ui

import com.pricewishlist.data.BackupFormatException
import java.io.InputStream
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class BackupActionsTest {
    private class CountingStream(private val total: Long) : InputStream() {
        var served = 0L
        var closed = false
        override fun read(): Int = if (served >= total) -1 else { served++; 'x'.code }
        override fun read(b: ByteArray, off: Int, len: Int): Int {
            if (served >= total) return -1
            val n = minOf(len.toLong(), total - served).toInt()
            served += n
            return n
        }
        override fun close() { closed = true }
    }

    @Test
    fun streamOverCapIsRejectedWithoutReadingEverything() {
        val stream = CountingStream(total = 1_000_000_000L)
        try {
            readCapped(stream, maxBytes = 100_000)
            fail("expected BackupFormatException")
        } catch (e: BackupFormatException) {
            // expected
        }
        assertTrue("read ${stream.served}", stream.served < 200_000)
        assertTrue(stream.closed)
    }

    @Test
    fun streamWithinCapIsReadFully() {
        val stream = CountingStream(total = 50_000)
        assertEquals(50_000, readCapped(stream, maxBytes = 100_000).size)
    }
}
