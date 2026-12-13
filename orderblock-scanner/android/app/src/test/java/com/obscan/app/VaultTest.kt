package com.obscan.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import javax.crypto.KeyGenerator

class VaultTest {
    private val key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    private val vault = Vault { key }

    @Test
    fun sealThenOpenRoundTrips() {
        val sealed = vault.seal("123456:ABC-secret")
        assertTrue(sealed.startsWith(Vault.PREFIX))
        assertFalse(sealed.contains("secret"))
        assertEquals("123456:ABC-secret", vault.open(sealed))
    }

    @Test
    fun everySealUsesAFreshIv() {
        assertNotEquals(vault.seal("same"), vault.seal("same"))
    }

    @Test
    fun plainValuesPassThroughAndDamagedOnesOpenEmpty() {
        assertEquals("plain", vault.open("plain"))
        val sealed = vault.seal("token")
        val flipped = sealed.dropLast(1) + (if (sealed.last() == '0') '1' else '0')
        assertEquals("", vault.open(flipped))
        assertEquals("", vault.open(Vault.PREFIX + "zz:00"))
        assertEquals("", vault.open(Vault.PREFIX + "nocolon"))
        val otherKey = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
        assertEquals("", Vault { otherKey }.open(sealed))
    }

    @Test
    fun hexRoundTripsSignedBytes() {
        val bytes = byteArrayOf(0, 1, -1, 127, -128)
        assertEquals("0001ff7f80", Vault.hex(bytes))
        assertTrue(bytes.contentEquals(Vault.unhex("0001ff7f80")))
    }
}
