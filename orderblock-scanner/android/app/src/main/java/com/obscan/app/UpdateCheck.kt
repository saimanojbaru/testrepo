package com.obscan.app

import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.URI
import java.security.MessageDigest

/** A published app release on GitHub: its tag, its version and its files (file name to download link). */
data class Release(val tag: String, val version: List<Int>, val files: Map<String, String>)

/** What a release's obscan-update.json says about the APK it carries (scripts/release_manifest.py writes it). */
data class UpdateManifest(
    val versionCode: Long,
    val versionName: String,
    val file: String,
    val size: Long,
    val sha256: String,
    val signer: String,
    val minSdk: Int,
    val notes: String,
    val published: String,
)

/** Whether a checked release can be installed over this app. */
enum class Verdict { CURRENT, NEEDS_NEWER_ANDROID, OTHER_KEY, AVAILABLE }

/**
 * The update check's decisions, free of Android so they run as plain JVM tests ([Updater] does the network and the
 * install). Only this app's own releases count: tags "obscan-v<major>.<minor>.<patch>", published, not pre-releases.
 */
object UpdateCheck {
    const val MANIFEST = "obscan-update.json"
    const val MAX_APK_BYTES = 300L * 1024 * 1024
    private const val MAX_NOTES = 4000
    private const val BUFFER = 64 * 1024
    private val TAG = Regex("^obscan-v(\\d{1,3})\\.(\\d{1,3})\\.(\\d{1,3})$")
    private val NAME = Regex("^\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}$")
    private val FILE = Regex("^[A-Za-z0-9._-]{1,80}\\.apk$")
    private val HEX64 = Regex("^[0-9a-f]{64}$")
    private val DATE = Regex("^\\d{4}-\\d{2}-\\d{2}$")
    private val HOSTS = setOf(
        "api.github.com", "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com",
    )

    /** The newest app release in GitHub's release list, or null when none is published yet. */
    fun newestRelease(json: String): Release? {
        val list = JSONArray(json)
        var best: Release? = null
        for (i in 0 until list.length()) {
            val item = list.optJSONObject(i) ?: continue
            if (item.opt("draft") == true || item.opt("prerelease") == true) continue
            val tag = item.opt("tag_name") as? String ?: continue
            val version = TAG.matchEntire(tag)?.groupValues?.drop(1)?.map { it.toInt() } ?: continue
            val current = best
            if (current == null || compareVersions(version, current.version) > 0) {
                best = Release(tag, version, files(item.optJSONArray("assets")))
            }
        }
        return best
    }

    private fun files(assets: JSONArray?): Map<String, String> {
        val out = LinkedHashMap<String, String>()
        for (i in 0 until (assets?.length() ?: 0)) {
            val asset = assets?.optJSONObject(i) ?: continue
            val name = asset.opt("name") as? String ?: continue
            val link = asset.opt("browser_download_url") as? String ?: continue
            if (allowedLink(link)) out[name] = link
        }
        return out
    }

    fun compareVersions(a: List<Int>, b: List<Int>): Int {
        for (i in 0 until maxOf(a.size, b.size)) {
            val diff = a.getOrElse(i) { 0 }.compareTo(b.getOrElse(i) { 0 })
            if (diff != 0) return diff
        }
        return 0
    }

    /** Reads a release's update file; throws [IllegalArgumentException] naming the first missing or wrong field. */
    fun parseManifest(text: String, packageName: String, release: Release): UpdateManifest {
        val o = runCatching { JSONObject(text) }.getOrElse { throw IllegalArgumentException("not JSON") }
        require(whole(o, "schema") == 1L) { "schema" }
        require(o.opt("package") == packageName) { "package" }
        val name = text(o, "versionName")
        require(NAME.matches(name) && release.tag == "obscan-v$name") { "versionName" }
        val file = text(o, "file")
        require(FILE.matches(file) && file in release.files) { "file" }
        val size = whole(o, "size")
        require(size != null && size in 1..MAX_APK_BYTES) { "size" }
        val code = whole(o, "versionCode")
        require(code != null && code > 0) { "versionCode" }
        val minSdk = whole(o, "minSdk")
        require(minSdk != null && minSdk in 1..100) { "minSdk" }
        val sha = text(o, "sha256")
        require(HEX64.matches(sha)) { "sha256" }
        val signer = text(o, "signer")
        require(HEX64.matches(signer)) { "signer" }
        val published = (o.opt("published") as? String).orEmpty()
        require(published.isEmpty() || DATE.matches(published)) { "published" }
        val notes = (o.opt("notes") as? String).orEmpty().trim().take(MAX_NOTES)
        return UpdateManifest(code, name, file, size, sha, signer, minSdk.toInt(), notes, published)
    }

    private fun text(o: JSONObject, key: String): String = o.opt(key) as? String ?: ""

    /** A whole number, or null: JSON readers differ on Integer or Long, so any integral Number counts. */
    private fun whole(o: JSONObject, key: String): Long? {
        val n = o.opt(key) as? Number ?: return null
        return n.toLong().takeIf { it.toDouble() == n.toDouble() }
    }

    /** Only https links on GitHub's own hosts, with no other port or login in them. */
    fun allowedLink(url: String): Boolean = runCatching {
        val uri = URI(url)
        uri.scheme == "https" && uri.host in HOSTS && uri.rawUserInfo == null && (uri.port == -1 || uri.port == 443)
    }.getOrDefault(false)

    /** Whether [manifest] can be installed over the app installed now ([signers]: its certificates' SHA-256). */
    fun verdict(manifest: UpdateManifest, installedCode: Long, signers: Set<String>, sdk: Int): Verdict = when {
        manifest.versionCode <= installedCode -> Verdict.CURRENT
        manifest.minSdk > sdk -> Verdict.NEEDS_NEWER_ANDROID
        signers.isNotEmpty() && manifest.signer !in signers -> Verdict.OTHER_KEY
        else -> Verdict.AVAILABLE
    }

    /** Copies [input] to [output] and returns its SHA-256; throws once more than [limit] bytes arrive. */
    fun copyHashed(input: InputStream, output: OutputStream, limit: Long, progress: (Long) -> Unit = {}): String {
        val digest = MessageDigest.getInstance("SHA-256")
        val buffer = ByteArray(BUFFER)
        var total = 0L
        while (true) {
            val n = input.read(buffer)
            if (n < 0) break
            total += n
            if (total > limit) throw IOException("the file is larger than its release says")
            digest.update(buffer, 0, n)
            output.write(buffer, 0, n)
            progress(total)
        }
        return hex(digest.digest())
    }

    /** Reads [input] to the end, refusing more than [limit] bytes (a reply is never trusted to be small). */
    fun readCapped(input: InputStream, limit: Int): ByteArray {
        val out = ByteArrayOutputStream()
        val buffer = ByteArray(BUFFER)
        while (true) {
            val n = input.read(buffer)
            if (n < 0) break
            out.write(buffer, 0, n)
            if (out.size() > limit) throw IOException("the reply is larger than expected")
        }
        return out.toByteArray()
    }

    fun sha256(bytes: ByteArray): String = hex(MessageDigest.getInstance("SHA-256").digest(bytes))

    private fun hex(bytes: ByteArray): String = bytes.joinToString("") { "%02x".format(it) }
}
