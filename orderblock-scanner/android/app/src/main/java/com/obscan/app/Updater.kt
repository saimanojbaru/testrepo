package com.obscan.app

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.os.Build
import android.os.SystemClock
import android.util.Log
import androidx.core.content.edit
import androidx.core.content.pm.PackageInfoCompat
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/**
 * Settings, App updates: checks this app's GitHub releases for a newer version and installs it in place. An update
 * keeps the app's data (settings, logins, journal) only if it is signed with the same key, so the release's signer
 * is compared before anything is downloaded, the download is checked against its size and SHA-256, the file's own
 * signer is read before installing, and Android checks the key again as it installs. The page sees each step as a
 * JSON state through [sink] (window.__obscanUpdate).
 */
object Updater {
    private const val TAG = "obscan-update"
    private const val RELEASES = "https://api.github.com/repos/saimanojbaru/testrepo/releases?per_page=50"
    private const val USER_AGENT = "Android-Updater/1"
    private const val PREFS = "updates"
    private const val AUTO = "auto"
    private const val CHECKED_AT = "checked_at"
    private const val AUTO_EVERY_MS = 6 * 60 * 60 * 1000L
    private const val MAX_HOPS = 5
    private const val MAX_LIST_BYTES = 4 * 1024 * 1024
    private const val MAX_MANIFEST_BYTES = 64 * 1024
    private const val DOWNLOADS = "updates"
    private const val PUSH_EVERY_MS = 300L
    private const val NOTE_CHARS = 200

    private val worker = Executors.newSingleThreadExecutor()

    /** The open page, while it is shown; set and cleared by [MainActivity]. */
    @Volatile
    var sink: ((String) -> Unit)? = null

    /** Starts an activity while [MainActivity] is in front; Android's confirm screen waits for it otherwise. */
    @Volatile
    var launcher: ((Intent) -> Unit)? = null

    private class Offer(val release: Release, val manifest: UpdateManifest)

    // Guarded by this object's lock.
    private var phase = "idle"
    private var message = ""
    private var progress = 0.0
    private var needsPermission = false
    private var offer: Offer? = null
    private var confirm: Intent? = null

    @Synchronized
    fun state(context: Context): String {
        val info = installed(context)
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val latest = offer?.manifest?.let {
            JSONObject().put("name", it.versionName).put("code", it.versionCode).put("size", it.size)
                .put("notes", it.notes).put("published", it.published)
        }
        return JSONObject()
            .put("installed", JSONObject().put("name", info.versionName.orEmpty())
                .put("code", PackageInfoCompat.getLongVersionCode(info)))
            .put("auto", prefs.getBoolean(AUTO, true))
            .put("checked_at", prefs.getLong(CHECKED_AT, 0L).takeIf { it > 0 } ?: JSONObject.NULL)
            .put("phase", phase).put("message", message).put("progress", progress)
            .put("permission", needsPermission).put("latest", latest ?: JSONObject.NULL)
            .toString()
    }

    fun check(context: Context, auto: Boolean = false) {
        val app = context.applicationContext
        worker.execute { runCheck(app, auto) }
    }

    /** The check on opening the app: at most every 6 hours, and never while a download or install is running. */
    fun autoCheck(context: Context) {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val due = System.currentTimeMillis() - prefs.getLong(CHECKED_AT, 0L) > AUTO_EVERY_MS
        if (prefs.getBoolean(AUTO, true) && due && idle()) check(context, auto = true)
    }

    fun setAuto(context: Context, on: Boolean) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit { putBoolean(AUTO, on) }
        push(context)
    }

    fun install(context: Context) {
        val app = context.applicationContext
        worker.execute { runInstall(app) }
    }

    /** Android's confirm screen, if one is waiting for the app to come to the front. */
    @Synchronized
    fun takeConfirm(): Intent? = confirm.also { confirm = null }

    @Synchronized
    private fun idle() = phase !in setOf("checking", "downloading", "installing", "confirm")

    private fun runCheck(context: Context, auto: Boolean) {
        if (!idle()) return
        set(context, "checking", "Checking GitHub for a newer version…")
        val outcome = runCatching { findOffer(context) }
        outcome.exceptionOrNull()?.let { error ->
            Log.w(TAG, "update check failed", error)
            // A check made on opening the app stays quiet when it fails; one asked for says why.
            if (auto) set(context, "idle", "") else set(context, "failed", explain(error))
            return
        }
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit {
            putLong(CHECKED_AT, System.currentTimeMillis())
        }
        val (found, text) = outcome.getOrThrow()
        synchronized(this) { offer = found }
        set(context, if (found != null) "available" else "current", text)
    }

    /** The release to offer, or null, and what to tell the user about it. */
    private fun findOffer(context: Context): Pair<Offer?, String> {
        val release = UpdateCheck.newestRelease(read(RELEASES, "application/vnd.github+json", MAX_LIST_BYTES))
            ?: return null to "No app release is published on GitHub yet."
        val link = release.files[UpdateCheck.MANIFEST]
            ?: throw UpdateError("The newest release (${release.tag}) has no update file, so nothing can be installed.")
        val manifest = try {
            UpdateCheck.parseManifest(read(link, "application/json", MAX_MANIFEST_BYTES), context.packageName, release)
        } catch (e: IllegalArgumentException) {
            throw UpdateError("The newest release's update file is damaged (${e.message}): nothing was downloaded.")
        }
        val info = installed(context)
        val verdict = UpdateCheck.verdict(manifest, PackageInfoCompat.getLongVersionCode(info), signers(info),
            Build.VERSION.SDK_INT)
        val name = manifest.versionName
        return when (verdict) {
            Verdict.CURRENT -> null to "This is the newest version."
            Verdict.NEEDS_NEWER_ANDROID -> null to "$name needs a newer Android (version code ${manifest.minSdk})."
            Verdict.OTHER_KEY -> null to "$name is signed with a different key, so Android will not install it over " +
                "this app: installing it means uninstalling first, which deletes the app's settings, logins and journal."
            Verdict.AVAILABLE -> Offer(release, manifest) to "$name is ready to install."
        }
    }

    private fun runInstall(context: Context) {
        val chosen = synchronized(this) { offer.takeIf { phase == "available" || phase == "failed" } } ?: return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !context.packageManager.canRequestPackageInstalls()) {
            synchronized(this) { needsPermission = true }
            set(context, "available", "First allow installs from this app: tap Allow, switch it on, come back, " +
                "then tap Download and install again.")
            return
        }
        synchronized(this) { needsPermission = false }
        val apk = try {
            download(context, chosen)
        } catch (e: Exception) {
            Log.w(TAG, "update download failed", e)
            set(context, "failed", explain(e))
            return
        }
        set(context, "installing", "Installing ${chosen.manifest.versionName}: the app closes when it is done. " +
            "With Auto-run on, the scanner starts again by itself; otherwise open the app again.")
        try {
            commit(context, apk)
        } catch (e: Exception) {
            Log.w(TAG, "update install failed", e)
            set(context, "failed", "Android could not start the install (${e.javaClass.simpleName}).")
        }
    }

    private fun download(context: Context, chosen: Offer): File {
        val m = chosen.manifest
        val link = chosen.release.files[m.file] ?: throw UpdateError("The release no longer has ${m.file}.")
        val dir = File(context.cacheDir, DOWNLOADS).apply { mkdirs() }
        dir.listFiles()?.forEach { it.delete() }  // one download at a time, nothing piles up
        val part = File(dir, "${m.file}.part")
        set(context, "downloading", "Downloading ${m.versionName}…", 0.0)
        var lastPush = 0L
        val sha = open(link, "application/octet-stream").let { conn ->
            try {
                conn.inputStream.use { input ->
                    part.outputStream().use { out ->
                        UpdateCheck.copyHashed(input, out, m.size) { done ->
                            val now = SystemClock.elapsedRealtime()
                            if (now - lastPush >= PUSH_EVERY_MS) {
                                lastPush = now
                                set(context, "downloading", "Downloading ${m.versionName}…", done.toDouble() / m.size)
                            }
                        }
                    }
                }
            } finally {
                conn.disconnect()
            }
        }
        if (part.length() != m.size || sha != m.sha256) {
            part.delete()
            throw UpdateError("The download does not match its release (damaged or changed): nothing was installed.")
        }
        val apk = File(dir, m.file)
        if (!part.renameTo(apk)) throw IOException("could not keep the download")
        checkArchive(context, apk, m)
        return apk
    }

    /** The downloaded file itself: this app's package, the promised version and the same key as the app installed. */
    private fun checkArchive(context: Context, apk: File, m: UpdateManifest) {
        val info = archive(context, apk)
        val ok = info != null && info.packageName == context.packageName &&
            PackageInfoCompat.getLongVersionCode(info) == m.versionCode
        val mine = signers(installed(context))
        val theirs = signers(info)
        if (!ok || (mine.isNotEmpty() && theirs.isNotEmpty() && theirs != mine)) {
            apk.delete()
            throw UpdateError("The downloaded file is not this app's ${m.versionName} signed with its key: " +
                "nothing was installed.")
        }
    }

    private fun commit(context: Context, apk: File) {
        val installer = context.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(context.packageName)
            setSize(apk.length())
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                // An app updating itself may skip Android's confirm screen; it still shows one when Android asks.
                setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
            }
        }
        val id = installer.createSession(params)
        try {
            installer.openSession(id).use { session ->
                apk.inputStream().use { input ->
                    session.openWrite("base.apk", 0, apk.length()).use { out ->
                        input.copyTo(out)
                        session.fsync(out)
                    }
                }
                // The status comes back to UpdateReceiver; Android fills the intent in, so it must be mutable.
                val flags = PendingIntent.FLAG_UPDATE_CURRENT or
                    (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0)
                val status = Intent(context, UpdateReceiver::class.java).setAction(UpdateReceiver.ACTION)
                session.commit(PendingIntent.getBroadcast(context, id, status, flags).intentSender)
            }
        } catch (e: Exception) {
            runCatching { installer.abandonSession(id) }
            throw e
        }
    }

    /** From [UpdateReceiver]: Android wants the user to confirm the install on its own screen. */
    fun onConfirm(context: Context, intent: Intent) {
        set(context, "confirm", "Confirm the update on the screen Android shows.")
        val now = launcher
        if (now != null) now(intent) else synchronized(this) { confirm = intent }
    }

    /** From [UpdateReceiver] in the new version's process, once the update is in. */
    fun onInstalled(context: Context) {
        File(context.cacheDir, DOWNLOADS).listFiles()?.forEach { it.delete() }
        Notifications.updated(context, installed(context).versionName.orEmpty())
    }

    /** From [UpdateReceiver]: the install did not happen. */
    fun onFailed(context: Context, status: Int, detail: String?) {
        val why = when (status) {
            PackageInstaller.STATUS_FAILURE_ABORTED -> "The update was cancelled: nothing changed."
            PackageInstaller.STATUS_FAILURE_BLOCKED -> "Android blocked the install."
            PackageInstaller.STATUS_FAILURE_CONFLICT -> "Android refused: the update conflicts with the app installed."
            PackageInstaller.STATUS_FAILURE_INCOMPATIBLE -> "This phone cannot run the update."
            PackageInstaller.STATUS_FAILURE_INVALID -> "Android found the downloaded file invalid."
            PackageInstaller.STATUS_FAILURE_STORAGE -> "Not enough free storage to install the update."
            else -> "The install failed."
        }
        val note = detail?.takeIf { it.isNotBlank() }?.take(NOTE_CHARS)?.let { " ($it)" }.orEmpty()
        set(context, "failed", why + note)
    }

    private fun set(context: Context, phase: String, message: String, progress: Double = 0.0) {
        synchronized(this) {
            this.phase = phase
            this.message = message
            this.progress = progress
        }
        push(context)
    }

    private fun push(context: Context) {
        val out = sink ?: return
        out(state(context))
    }

    /** Reads a small reply in full, capped at [limit] bytes. */
    private fun read(url: String, accept: String, limit: Int): String {
        val conn = open(url, accept)
        try {
            return String(conn.inputStream.use { UpdateCheck.readCapped(it, limit) }, Charsets.UTF_8)
        } finally {
            conn.disconnect()
        }
    }

    /** Opens [url], following GitHub's redirects by hand so every hop stays on GitHub's own https hosts. */
    private fun open(url: String, accept: String): HttpURLConnection {
        var next = url
        repeat(MAX_HOPS) {
            if (!UpdateCheck.allowedLink(next)) throw UpdateError("A link led outside GitHub: stopped.")
            val conn = (URL(next).openConnection() as HttpURLConnection).apply {
                instanceFollowRedirects = false
                connectTimeout = 15_000
                readTimeout = 30_000
                setRequestProperty("User-Agent", USER_AGENT)
                setRequestProperty("Accept", accept)
            }
            val code = conn.responseCode
            when {
                code == HttpURLConnection.HTTP_OK -> return conn
                code in 300..399 -> {
                    val target = conn.getHeaderField("Location")
                    conn.disconnect()
                    next = URL(URL(next), target ?: throw IOException("a redirect without a target")).toString()
                }
                code == 429 || (code == 403 && conn.getHeaderField("X-RateLimit-Remaining") == "0") -> {
                    val reset = conn.getHeaderField("X-RateLimit-Reset")?.toLongOrNull()
                    conn.disconnect()
                    throw UpdateError(limitText(reset))
                }
                code == HttpURLConnection.HTTP_NOT_FOUND -> {
                    conn.disconnect()
                    throw UpdateError("GitHub has no such release page: the repository may be private or moved.")
                }
                else -> {
                    conn.disconnect()
                    throw UpdateError("GitHub answered $code: try again later.")
                }
            }
        }
        throw UpdateError("Too many redirects: stopped.")
    }

    private fun limitText(reset: Long?): String {
        val minutes = reset?.let { ((it * 1000 - System.currentTimeMillis()) / 60_000).coerceAtLeast(1) }
        val wait = minutes?.let { "in about $it min" } ?: "later"
        return "GitHub allows 60 checks an hour from one network: try again $wait."
    }

    private fun explain(error: Throwable): String = when (error) {
        is UpdateError -> error.message.orEmpty()
        is IOException -> "Could not reach GitHub: check the connection and try again."
        else -> "The update stopped (${error.javaClass.simpleName})."
    }

    private fun installed(context: Context): PackageInfo {
        val pm = context.packageManager
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.getPackageInfo(context.packageName, PackageManager.PackageInfoFlags.of(signatureFlag().toLong()))
        } else {
            @Suppress("DEPRECATION")
            pm.getPackageInfo(context.packageName, signatureFlag())
        }
    }

    private fun archive(context: Context, apk: File): PackageInfo? {
        val pm = context.packageManager
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.getPackageArchiveInfo(apk.path, PackageManager.PackageInfoFlags.of(signatureFlag().toLong()))
        } else {
            @Suppress("DEPRECATION")
            pm.getPackageArchiveInfo(apk.path, signatureFlag())
        }
    }

    // Before Android 9 only GET_SIGNATURES exists; the whole certificate is compared, never just one field of it.
    @SuppressLint("PackageManagerGetSignatures")
    @Suppress("DEPRECATION")
    private fun signatureFlag(): Int = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
        PackageManager.GET_SIGNING_CERTIFICATES
    } else {
        PackageManager.GET_SIGNATURES
    }

    /** SHA-256 of the certificates a package is signed with now (the last one of a rotated key's history). */
    @Suppress("DEPRECATION")
    private fun signers(info: PackageInfo?): Set<String> {
        if (info == null) return emptySet()
        val certs = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            val signing = info.signingInfo ?: return emptySet()
            if (signing.hasMultipleSigners()) {
                signing.apkContentsSigners?.toList()
            } else {
                signing.signingCertificateHistory?.takeLast(1)
            }
        } else {
            info.signatures?.toList()
        }
        return certs.orEmpty().map { UpdateCheck.sha256(it.toByteArray()) }.toSet()
    }
}

/** A reason the update stopped, already in plain words for the page. */
class UpdateError(message: String) : IOException(message)
