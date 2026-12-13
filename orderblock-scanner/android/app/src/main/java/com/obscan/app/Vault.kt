package com.obscan.app

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.GeneralSecurityException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Seals the broker and Telegram secrets in settings.json with AES-256-GCM.
 *
 * On the phone the key lives in the Android Keystore: it never leaves it, and it is gone if the
 * app is uninstalled, so a copied settings file or a backup does not give the secrets away. Tests
 * pass a software key. A sealed value reads "enc:v1:<iv hex>:<ciphertext and tag hex>".
 */
class Vault(private val key: () -> SecretKey) {
    fun seal(plain: String): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val sealed = cipher.doFinal(plain.toByteArray(Charsets.UTF_8))
        return PREFIX + hex(cipher.iv) + ":" + hex(sealed)
    }

    /** The plain text; "" when the value cannot be opened (a new key after a reinstall, or tampering). */
    fun open(token: String): String {
        if (!token.startsWith(PREFIX)) return token
        val parts = token.removePrefix(PREFIX).split(":")
        if (parts.size != 2) return ""
        return try {
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(TAG_BITS, unhex(parts[0])))
            String(cipher.doFinal(unhex(parts[1])), Charsets.UTF_8)
        } catch (e: GeneralSecurityException) {
            ""
        } catch (e: IllegalArgumentException) {
            ""
        }
    }

    companion object {
        const val PREFIX = "enc:v1:"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val TAG_BITS = 128
        private const val KEY_BITS = 256
        private const val ALIAS = "obscan-settings-v1"
        private const val PROVIDER = "AndroidKeyStore"

        fun androidKeystore(): Vault = Vault(::keystoreKey)

        private fun keystoreKey(): SecretKey {
            val store = KeyStore.getInstance(PROVIDER).apply { load(null) }
            (store.getKey(ALIAS, null) as? SecretKey)?.let { return it }
            val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER)
            generator.init(
                KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(KEY_BITS)
                    .build()
            )
            return generator.generateKey()
        }

        fun hex(bytes: ByteArray): String = bytes.joinToString("") { "%02x".format(it) }

        fun unhex(text: String): ByteArray {
            require(text.length % 2 == 0) { "hex text must have an even length" }
            return ByteArray(text.length / 2) { i -> text.substring(2 * i, 2 * i + 2).toInt(16).toByte() }
        }
    }
}
