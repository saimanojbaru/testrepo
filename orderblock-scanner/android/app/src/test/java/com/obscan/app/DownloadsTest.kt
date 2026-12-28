package com.obscan.app

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

class DownloadsTest {
    @get:Rule
    val tmp = TemporaryFolder()

    @Test
    fun onlyTheToolsZipNamesAreCopiedOut() {
        for (name in listOf("NIFTY_2026-07-07_p01.zip", "BANKNIFTY_2026-07-28_p12.zip", "NIFTYFUT_2026-05-26_p01.zip",
            "NIFTY_2026-09-29_test.zip")) {
            assertTrue(name, Downloads.ZIP_NAME.matches(name))
        }
        for (name in listOf("settings.json", "state.json", "../NIFTY_2026-07-07_p01.zip", "NIFTY_2026-07-07_p1.zip",
            "nifty_2026-07-07_p01.zip", "NIFTY_2026-07-07_p01.zip.tmp", "NIFTY_2026-07-07_p01.csv")) {
            assertFalse(name, Downloads.ZIP_NAME.matches(name))
        }
    }

    @Test
    fun aZipMustSitDirectlyInTheEnginesOutFolder() {
        val out = tmp.newFolder("expired", "out")
        val zip = File(out, "NIFTY_2026-07-07_p01.zip").apply { writeText("zip") }
        assertTrue(Downloads.allowed(zip, out, zip.name))
        assertFalse(Downloads.allowed(zip, out, "NIFTY_2026-07-14_p01.zip"))  // the name it claims must be its own
        val work = tmp.newFolder("expired", "work")
        val elsewhere = File(work, "NIFTY_2026-07-07_p01.zip").apply { writeText("zip") }
        assertFalse(Downloads.allowed(elsewhere, out, elsewhere.name))
        val sneaky = File(out, "../work/NIFTY_2026-07-07_p01.zip")
        assertFalse(Downloads.allowed(sneaky, out, sneaky.name))
        val settings = File(tmp.root, "settings.json").apply { writeText("{}") }
        assertFalse(Downloads.allowed(settings, out, settings.name))
        assertFalse(Downloads.allowed(File(out, "NIFTY_2026-07-28_p01.zip"), out, "NIFTY_2026-07-28_p01.zip"))  // absent
    }

    @Test
    fun onlySavedZipsGoToTheShareSheet() {
        val app = "com.obscan.app"
        assertTrue(Downloads.shareable("content://media/external_primary/downloads/1234", app))
        assertTrue(Downloads.shareable("content://com.obscan.app.exports/downloads/NIFTY_2026-07-07_p01.zip", app))
        assertFalse(Downloads.shareable("content://media/external_primary/images/media/1234", app))
        assertFalse(Downloads.shareable("content://com.obscan.app.exports/exports/obscan-trades.csv", app))
        assertFalse(Downloads.shareable("content://com.obscan.app.exports/downloads/settings.json", app))
        assertFalse(Downloads.shareable("content://com.other.app.exports/downloads/NIFTY_2026-07-07_p01.zip", app))
        assertFalse(Downloads.shareable("file:///data/data/com.obscan.app/files/settings.json", app))
        assertFalse(Downloads.shareable("content://media/external_primary/downloads/12/../../files", app))
    }
}
