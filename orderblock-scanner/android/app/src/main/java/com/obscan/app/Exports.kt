package com.obscan.app

import java.io.File
import java.io.RandomAccessFile

/** Files the app hands to the share sheet, copied into the cache's exports folder first. */
object Exports {
    /** A day of the NIFTY option-chain recorder (files/chain/), and nothing else: no paths, no other file. */
    val CHAIN_NAME = Regex("^nifty-chain-\\d{4}-\\d{2}-\\d{2}\\.csv$")

    /** The Events tab's export (files/news/export/): the saved news and its price record, and nothing else. */
    val NEWS_NAME = Regex("^obscan-news-(prices-)?\\d{4}-\\d{2}-\\d{2}-to-\\d{4}-\\d{2}-\\d{2}\\.csv$")

    /** The most files one news share sends: the news and its price record. */
    const val MAX_NEWS_FILES = 2

    /**
     * The files the Events tab asks to share, one name a line: one or two export files, each once, in the order
     * given. Anything else shares nothing.
     */
    fun newsNames(text: String): List<String> {
        val names = text.split("\n")
        val allowed = names.size <= MAX_NEWS_FILES && names.toSet().size == names.size &&
            names.all { NEWS_NAME.matches(it) }
        return if (allowed) names else emptyList()
    }

    /**
     * Copies [source] to [dest] up to its last complete line: the engine may be appending a snapshot while the file
     * is read, and a shared file must not end in half a row. Returns the bytes kept.
     */
    fun copyWholeLines(source: File, dest: File): Long {
        source.inputStream().use { input -> dest.outputStream().use { input.copyTo(it) } }
        RandomAccessFile(dest, "rw").use { file ->
            var end = file.length()
            while (end > 0) {
                file.seek(end - 1)
                if (file.read() == '\n'.code) break
                end--
            }
            file.setLength(end)
            return end
        }
    }
}
