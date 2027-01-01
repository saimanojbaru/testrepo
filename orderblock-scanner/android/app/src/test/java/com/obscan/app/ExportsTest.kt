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

    @Test
    fun onlyTheNewsExportCanBeSharedFromTheNewsFolder() {
        assertTrue(Exports.NEWS_NAME.matches("obscan-news-2026-12-26-to-2027-01-01.csv"))
        assertFalse(Exports.NEWS_NAME.matches("2027-01-01.jsonl"))  // the saved day files themselves: no
        assertFalse(Exports.NEWS_NAME.matches("coverage.json"))
        assertFalse(Exports.NEWS_NAME.matches("../../settings.json"))
        assertFalse(Exports.NEWS_NAME.matches("obscan-news-2026-12-26-to-2027-01-01.csv.part"))  // still being written
        assertFalse(Exports.NEWS_NAME.matches("obscan-news-2026-12-26-to-2027-01-01.csv/../../settings.json"))
        assertFalse(Exports.NEWS_NAME.matches("obscan-news-2026-12-26-to-2027-01-01.csv\n"))
        assertFalse(Exports.CHAIN_NAME.matches("obscan-news-2026-12-26-to-2027-01-01.csv"))  // each folder its own
    }

    @Test
    fun theNewsShareSendsTheNewsAndItsPriceRecordAndNothingElse() {
        val news = "obscan-news-2026-12-26-to-2027-01-01.csv"
        val prices = "obscan-news-prices-2026-12-26-to-2027-01-01.csv"
        assertTrue(Exports.NEWS_NAME.matches(prices))
        assertFalse(Exports.NEWS_NAME.matches("obscan-news-price-2026-12-26-to-2027-01-01.csv"))
        assertFalse(Exports.NEWS_NAME.matches("$prices.part"))
        assertEquals(listOf(news, prices), Exports.newsNames("$news\n$prices"))
        assertEquals(listOf(news), Exports.newsNames(news))  // a week with no price check: the news alone
        for (bad in listOf("", "$news\n$news", "$news\n$prices\n$news", "$news\n", "$news\n../../settings.json",
                "$news\nnifty-chain-2027-01-01.csv", "$news\r\n$prices")) {
            assertEquals(bad, emptyList<String>(), Exports.newsNames(bad))  // one bad name spoils the share
        }
    }
}
