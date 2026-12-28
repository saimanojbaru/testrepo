package com.obscan.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

class ExportsTest {
    @get:Rule
    val tmp = TemporaryFolder()

    @Test
    fun aRowBeingWrittenIsLeftOut() {
        val source = tmp.newFile("nifty-chain-2026-12-29.csv")
        source.writeText("time,epoch\n09:15:00,1\n09:15:05,17")
        val dest = File(tmp.root, "shared.csv")
        val kept = Exports.copyWholeLines(source, dest)
        assertEquals("time,epoch\n09:15:00,1\n", dest.readText())
        assertEquals(dest.length(), kept)
        assertEquals("time,epoch\n09:15:00,1\n09:15:05,17", source.readText())  // the engine's file is untouched
    }

    @Test
    fun aFinishedFileIsCopiedWhole() {
        val source = tmp.newFile("nifty-chain-2026-12-28.csv")
        source.writeText("time,epoch\n15:30:00,2\n")
        val dest = File(tmp.root, "shared.csv")
        Exports.copyWholeLines(source, dest)
        assertEquals("time,epoch\n15:30:00,2\n", dest.readText())
        val empty = tmp.newFile("nifty-chain-2026-12-27.csv")
        assertEquals(0L, Exports.copyWholeLines(empty, File(tmp.root, "none.csv")))
    }

    @Test
    fun onlyTheRecordersDayFilesCanBeShared() {
        assertTrue(Exports.CHAIN_NAME.matches("nifty-chain-2026-12-29.csv"))
        assertFalse(Exports.CHAIN_NAME.matches("settings.json"))
        assertFalse(Exports.CHAIN_NAME.matches("../settings.json"))
        assertFalse(Exports.CHAIN_NAME.matches("nifty-chain-2026-12-29.csv/../../settings.json"))
        assertFalse(Exports.CHAIN_NAME.matches("nifty-chain-2026-12-29.csv\n"))
    }
}
