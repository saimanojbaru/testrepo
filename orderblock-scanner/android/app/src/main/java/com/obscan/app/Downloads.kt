package com.obscan.app

import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.annotation.RequiresApi
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File

/**
 * Settings, Tools: the expired option history's zips, copied from the engine's files/expired/out/ to the phone's
 * Download/upstox_expired (Android 10 and later, without any storage permission), where Files and the share sheet
 * reach them. Older Android keeps them in the app's own Download folder and shares them through the app's provider.
 */
object Downloads {
    const val FOLDER = "upstox_expired"
    const val OUT_DIR = "expired/out"  // beside settings.json: obscan/expireddesk.py writes the zips there
    const val MAX_SHARE = 50

    /** {UNDERLYING}_{expiry}_pNN.zip or ..._test.zip (obscan/expired.py names them): nothing else is copied out. */
    val ZIP_NAME = Regex("^[A-Z]{2,16}_\\d{4}-\\d{2}-\\d{2}_(p\\d{2}|test)\\.zip$")

    /** [file] is one of the engine's finished zips: right name, directly in [outDir], no other path. */
    fun allowed(file: File, outDir: File, name: String): Boolean =
        ZIP_NAME.matches(name) && file.name == name && file.isFile &&
            file.canonicalFile.parentFile == outDir.canonicalFile

    /** Only what [save] hands back may go to the share sheet: a Downloads item, or this app's own zip. */
    fun shareable(uri: String, packageName: String): Boolean =
        Regex("^content://media/[a-z0-9_]+/downloads/\\d+$").matches(uri) ||
            Regex("^content://${Regex.escape(packageName)}\\.exports/downloads/([^/]+)$").matchEntire(uri)
                ?.let { ZIP_NAME.matches(it.groupValues[1]) } == true

    /** Copies one zip; returns {"ok": true, "uri", "where"} or {"ok": false, "error"} as JSON for the engine. */
    fun save(context: Context, path: String, name: String): String {
        val file = File(path)
        if (!allowed(file, File(context.filesDir, OUT_DIR), name)) return failure("not a zip of the expired-history tool")
        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) toDownloads(context, file) else toAppFolder(context, file)
        } catch (e: Exception) {
            failure(e.message ?: e.javaClass.simpleName)
        }
    }

    @RequiresApi(Build.VERSION_CODES.Q)
    private fun toDownloads(context: Context, file: File): String {
        val resolver = context.contentResolver
        val collection = MediaStore.Downloads.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
        val folder = "${Environment.DIRECTORY_DOWNLOADS}/$FOLDER"
        // A zip saved before under the same name (a Resume packs an expiry again) is replaced, not doubled.
        val earlier = resolver.query(
            collection, arrayOf(MediaStore.MediaColumns._ID),
            "${MediaStore.MediaColumns.RELATIVE_PATH}=? AND ${MediaStore.MediaColumns.DISPLAY_NAME}=?",
            arrayOf("$folder/", file.name), null,
        )?.use { if (it.moveToFirst()) ContentUris.withAppendedId(collection, it.getLong(0)) else null }
        val uri: Uri = earlier ?: resolver.insert(collection, ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, file.name)
            put(MediaStore.MediaColumns.MIME_TYPE, "application/zip")
            put(MediaStore.MediaColumns.RELATIVE_PATH, folder)
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }) ?: return failure("Android did not make a file in Download")
        val out = resolver.openOutputStream(uri, "wt") ?: return failure("Android did not open the file in Download")
        out.use { sink -> file.inputStream().use { it.copyTo(sink) } }
        resolver.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
        return JSONObject().put("ok", true).put("uri", uri.toString()).put("where", "Download/$FOLDER/${file.name}")
            .toString()
    }

    private fun toAppFolder(context: Context, file: File): String {
        val base = context.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS)
            ?: return failure("the phone's storage is not available")
        val dest = File(File(base, FOLDER).apply { mkdirs() }, file.name)
        file.copyTo(dest, overwrite = true)
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.exports", dest)
        return JSONObject().put("ok", true).put("uri", uri.toString())
            .put("where", "Android/data/${context.packageName}/files/Download/$FOLDER/${file.name}").toString()
    }

    private fun failure(why: String): String = JSONObject().put("ok", false).put("error", why).toString()
}
