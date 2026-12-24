package com.obscan.app

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException

class UpdateCheckTest {
    private val pkg = "com.obscan.app"
    private val signer = "669f979262fe9fa788fd8e0f490f64cb72547effe39e63d31867bd33962413cc"
    private val fixture = javaClass.classLoader!!.getResource("obscan-update.json")!!.readText()

    private fun release(tag: String, draft: Boolean = false, pre: Boolean = false, files: List<String> = listOf()) =
        JSONObject().put("tag_name", tag).put("draft", draft).put("prerelease", pre).put("assets", JSONArray(files.map {
            JSONObject().put("name", it)
                .put("browser_download_url", "https://github.com/o/r/releases/download/$tag/$it")
        }))

    private val r0181 = Release("obscan-v0.18.1", listOf(0, 18, 1), mapOf(
        "obscan-0.18.1.apk" to "https://github.com/o/r/releases/download/obscan-v0.18.1/obscan-0.18.1.apk",
        UpdateCheck.MANIFEST to "https://github.com/o/r/releases/download/obscan-v0.18.1/obscan-update.json",
    ))

    private fun manifest(edit: (JSONObject) -> Unit): String = JSONObject(fixture).also(edit).toString()

    @Test
    fun newestAppReleaseIsPickedAndOthersAreSkipped() {
        val list = JSONArray(listOf(
            release("apk-claude/offline-upi-payment-app-WMuOl-17", pre = true, files = listOf("other.apk")),
            release("obscan-v0.9.9", files = listOf("obscan-0.9.9.apk")),
            release("obscan-v0.18.0", files = listOf("obscan-0.18.0.apk", UpdateCheck.MANIFEST)),
            release("obscan-v0.19.0", draft = true),
            release("obscan-v0.20.0", pre = true),
            release("obscan-v1.0", files = listOf("x.apk")),
            release("obscan-v0.18.1-rc1"),
        ))
        val newest = UpdateCheck.newestRelease(list.toString())!!
        assertEquals("obscan-v0.18.0", newest.tag)  // 0.18 is newer than 0.9.9: numbers, not text
        assertEquals(listOf(0, 18, 0), newest.version)
        assertEquals(setOf("obscan-0.18.0.apk", UpdateCheck.MANIFEST), newest.files.keys)
    }

    @Test
    fun noAppReleaseGivesNothing() {
        assertNull(UpdateCheck.newestRelease("[]"))
        assertNull(UpdateCheck.newestRelease(JSONArray(listOf(release("apk-claude/x-1"))).toString()))
    }

    @Test
    fun linksOutsideGithubAreDroppedFromTheRelease() {
        val item = release("obscan-v0.18.1").put("assets", JSONArray(listOf(
            JSONObject().put("name", "a.apk").put("browser_download_url", "http://github.com/a.apk"),
            JSONObject().put("name", "b.apk").put("browser_download_url", "https://example.com/b.apk"),
            JSONObject().put("name", "c.apk").put("browser_download_url", "https://github.com/c.apk"),
        )))
        assertEquals(setOf("c.apk"), UpdateCheck.newestRelease(JSONArray(listOf(item)).toString())!!.files.keys)
    }

    @Test
    fun theSharedUpdateFileIsRead() {
        val m = UpdateCheck.parseManifest(fixture, pkg, r0181)
        assertEquals(22L, m.versionCode)
        assertEquals("0.18.1", m.versionName)
        assertEquals("obscan-0.18.1.apk", m.file)
        assertEquals(31457280L, m.size)
        assertEquals(signer, m.signer)
        assertEquals(24, m.minSdk)
        assertEquals("2026-12-24", m.published)
        assertTrue(m.notes.startsWith("Same as 0.18.0"))
    }

    @Test
    fun aWrongUpdateFileNamesTheFieldAndIsRefused() {
        val bad = mapOf<String, (JSONObject) -> Unit>(
            "schema" to { it.put("schema", 2) },
            "package" to { it.put("package", "com.other.app") },
            "versionName" to { it.put("versionName", "0.18.2") },  // not the release's tag
            "file" to { it.put("file", "obscan-0.18.2.apk") },  // not among the release's files
            "size" to { it.put("size", UpdateCheck.MAX_APK_BYTES + 1) },
            "versionCode" to { it.put("versionCode", 21.5) },
            "minSdk" to { it.remove("minSdk") },
            "sha256" to { it.put("sha256", "ABC") },
            "signer" to { it.put("signer", signer.uppercase()) },
            "published" to { it.put("published", "24 Dec") },
        )
        for ((field, edit) in bad) {
            val error = assertThrows(IllegalArgumentException::class.java) {
                UpdateCheck.parseManifest(manifest(edit), pkg, r0181)
            }
            assertEquals(field, error.message)
        }
        assertThrows(IllegalArgumentException::class.java) { UpdateCheck.parseManifest("<html>", pkg, r0181) }
    }

    @Test
    fun onlyGithubHttpsLinksAreFollowed() {
        assertTrue(UpdateCheck.allowedLink("https://api.github.com/repos/o/r/releases?per_page=50"))
        assertTrue(UpdateCheck.allowedLink("https://release-assets.githubusercontent.com/github-production/x?sig=1"))
        assertTrue(UpdateCheck.allowedLink("https://objects.githubusercontent.com/x"))
        assertFalse(UpdateCheck.allowedLink("http://github.com/o/r"))
        assertFalse(UpdateCheck.allowedLink("https://github.com.evil.example/o/r"))
        assertFalse(UpdateCheck.allowedLink("https://user:pass@github.com/o/r"))
        assertFalse(UpdateCheck.allowedLink("https://github.com:8443/o/r"))
        assertFalse(UpdateCheck.allowedLink("not a link"))
    }

    @Test
    fun theVerdictComparesVersionAndroidAndKey() {
        val m = UpdateCheck.parseManifest(fixture, pkg, r0181)
        assertEquals(Verdict.CURRENT, UpdateCheck.verdict(m, 22, setOf(signer), 35))
        assertEquals(Verdict.AVAILABLE, UpdateCheck.verdict(m, 21, setOf(signer), 35))
        assertEquals(Verdict.NEEDS_NEWER_ANDROID, UpdateCheck.verdict(m, 21, setOf(signer), 23))
        assertEquals(Verdict.OTHER_KEY, UpdateCheck.verdict(m, 21, setOf("0".repeat(64)), 35))
        assertEquals(Verdict.AVAILABLE, UpdateCheck.verdict(m, 21, emptySet(), 35))  // Android still checks the key
    }

    @Test
    fun theDownloadIsHashedAndCapped() {
        val out = ByteArrayOutputStream()
        val seen = mutableListOf<Long>()
        val sha = UpdateCheck.copyHashed(ByteArrayInputStream("abc".toByteArray()), out, 3) { seen += it }
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", sha)
        assertEquals("abc", out.toString())
        assertEquals(3L, seen.last())
        assertThrows(IOException::class.java) {
            UpdateCheck.copyHashed(ByteArrayInputStream(ByteArray(10)), ByteArrayOutputStream(), 9)
        }
        assertEquals(5, UpdateCheck.readCapped(ByteArrayInputStream(ByteArray(5)), 5).size)
        assertThrows(IOException::class.java) { UpdateCheck.readCapped(ByteArrayInputStream(ByteArray(6)), 5) }
    }
}
