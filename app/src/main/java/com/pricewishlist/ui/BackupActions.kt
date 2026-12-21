package com.pricewishlist.ui

import android.content.ContentResolver
import android.net.Uri
import com.pricewishlist.data.BackupFormatException
import com.pricewishlist.data.MAX_BACKUP_CHARS
import com.pricewishlist.data.WishlistBackup
import com.pricewishlist.data.WishlistRepository
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withContext

const val INVALID_BACKUP_MESSAGE = "That file isn't a valid Price Wishlist backup"
const val IMPORT_FAILED_MESSAGE = "Couldn't import that file — nothing was changed"
private const val IO_FAILED_MESSAGE = "Couldn't read or write that file"
private const val MAX_BACKUP_BYTES = MAX_BACKUP_CHARS * 4L
private const val BUFFER_BYTES = 8 * 1024

/** Does the file IO for export/import off the main thread and returns the message to show. */
class BackupActions(private val repo: WishlistRepository, private val resolver: ContentResolver) {

    suspend fun export(uri: Uri): String = withContext(Dispatchers.IO) {
        try {
            val items = repo.observeItems().first()
            val points = repo.observeAllPoints().first().groupBy { it.itemId }
            val text = WishlistBackup.export(items, points)
            val out = resolver.openOutputStream(uri, "wt") ?: throw IOException("no stream")
            out.use { it.write(text.toByteArray(Charsets.UTF_8)) }
            "Exported ${items.size} items"
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            IO_FAILED_MESSAGE
        }
    }

    suspend fun import(uri: Uri): String = withContext(Dispatchers.IO) {
        try {
            val bytes = readCapped(resolver.openInputStream(uri) ?: throw IOException("no stream"))
            val r = WishlistBackup.import(String(bytes, Charsets.UTF_8), repo)
            "Imported ${r.added} items (${r.skippedDuplicates} already in your list, ${r.skippedInvalid} skipped)"
        } catch (e: CancellationException) {
            throw e
        } catch (e: BackupFormatException) {
            INVALID_BACKUP_MESSAGE
        } catch (e: IOException) {
            IO_FAILED_MESSAGE
        } catch (e: Exception) {
            IMPORT_FAILED_MESSAGE
        }
    }

}

/** Reads [stream] fully but rejects (without reading further) once it exceeds [maxBytes]. */
internal fun readCapped(stream: InputStream, maxBytes: Long = MAX_BACKUP_BYTES): ByteArray {
    stream.use { input ->
        val out = ByteArrayOutputStream()
        val buffer = ByteArray(BUFFER_BYTES)
        while (true) {
            val n = input.read(buffer)
            if (n < 0) break
            out.write(buffer, 0, n)
            if (out.size() > maxBytes) throw BackupFormatException("Backup file is too large")
        }
        return out.toByteArray()
    }
}
