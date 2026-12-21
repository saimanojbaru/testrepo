package com.pricewishlist.data

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.pricewishlist.FakeNotifier
import com.pricewishlist.FakeResolver
import com.pricewishlist.sites.Fetcher
import com.pricewishlist.sites.SiteRegistry
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

private const val AMAZON = "https://www.amazon.in/dp/B0ABCDEFGH"
private const val MYNTRA = "https://www.myntra.com/shirts/brand/shirt/123/buy"

@RunWith(RobolectricTestRunner::class)
class WishlistBackupTest {
    private lateinit var db: AppDatabase
    private lateinit var repo: WishlistRepository

    @Before
    fun setUp() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        db = Room.inMemoryDatabaseBuilder(context, AppDatabase::class.java).allowMainThreadQueries().build()
        val fetcher = object : Fetcher { override suspend fun get(url: String) = "" }
        repo = WishlistRepository(db, SiteRegistry.default(fetcher), FakeNotifier(), FakeResolver())
    }

    @After
    fun tearDown() = db.close()

    private fun item(url: String, title: String = "T", target: Double? = null) = Item(
        title = title, url = url, site = "x", imageUrl = null, targetPrice = target,
        needsVerification = false, lastAlertedPrice = null, addedAt = 5L,
    )

    private fun point(price: Double?, ts: Long, error: String? = null) =
        PricePoint(itemId = 0, price = price, currency = "INR", timestamp = ts, error = error)

    private fun backup(vararg itemJson: String, version: String = "1") =
        """{"version":$version,"exportedAt":1,"items":[${itemJson.joinToString(",")}]}"""

    private fun entry(url: String, extra: String = "") = """{"title":"T","url":"$url"$extra}"""

    private fun import(json: String) = runBlocking { WishlistBackup.import(json, repo) }

    private fun items() = runBlocking { repo.observeItems().first() }

    private fun pointsOf(id: Long) = runBlocking { repo.history(id).first() }

    @Test
    fun roundTripPreservesItemsTargetsAndHistory() {
        val a = item(AMAZON, "Phone", target = 999.5).copy(id = 7, needsVerification = true, lastAlertedPrice = 1200.0)
        val history = mapOf(7L to listOf(point(1500.0, 10), point(null, 20, "boom"), point(1200.0, 30)))
        val json = WishlistBackup.export(listOf(a), history)

        val result = import(json)

        assertEquals(ImportResult(1, 0, 0), result)
        val saved = items().single()
        assertEquals("Phone", saved.title)
        assertEquals(AMAZON, saved.url)
        assertEquals("amazon", saved.site)
        assertEquals(999.5, saved.targetPrice!!, 0.0)
        assertEquals(1200.0, saved.lastAlertedPrice!!, 0.0)
        assertTrue(saved.needsVerification)
        assertEquals(5L, saved.addedAt)
        val pts = pointsOf(saved.id)
        assertEquals(listOf<Double?>(1500.0, null, 1200.0), pts.map { it.price })
        assertEquals("boom", pts[1].error)
    }

    @Test
    fun importSkipsExistingUrls() {
        runBlocking { repo.insertImported(item(AMAZON), emptyList()) }
        val result = import(backup(entry(AMAZON), entry(MYNTRA)))
        assertEquals(ImportResult(1, 1, 0), result)
        assertEquals(2, items().size)
    }

    @Test
    fun importNormalisesUrlSoShortAndFullFormsDedupe() {
        runBlocking { repo.insertImported(item(AMAZON), emptyList()) }
        val result = import(backup(entry("https://www.amazon.in/Some-Title/dp/B0ABCDEFGH/ref=sr_1?tag=x&utm=y")))
        assertEquals(ImportResult(0, 1, 0), result)
        assertEquals(1, items().size)
    }

    @Test
    fun duplicatesWithinTheFileAreCounted() {
        val result = import(backup(entry(AMAZON), entry("$AMAZON?tag=1")))
        assertEquals(ImportResult(1, 1, 0), result)
    }

    @Test
    fun malformedJsonThrowsBackupFormatException() {
        for (bad in listOf("not json", "{", "[]", "{\"version\":1}", "{\"items\":[]}", "")) {
            try {
                import(bad)
                fail("expected failure for: $bad")
            } catch (e: BackupFormatException) {
                // expected
            }
        }
    }

    @Test
    fun futureVersionRejected() {
        for (v in listOf("2", "0", "\"1\"", "99")) {
            try {
                import(backup(version = v))
                fail("expected failure for version $v")
            } catch (e: BackupFormatException) {
                // expected
            }
        }
    }

    @Test
    fun importRejectsNonHttpUrls() {
        val result = import(backup(
            entry("javascript:alert(1)"), entry("file:///etc/passwd"), entry("intent://x#Intent;end"),
            entry("https://"), entry(""),
        ))
        assertEquals(ImportResult(0, 0, 5), result)
        assertTrue(items().isEmpty())
    }

    @Test
    fun importRejectsUnknownSiteUrls() {
        val result = import(backup(entry("https://evil.example/p/1"), entry("https://amazon.in.evil.example/dp/B0ABCDEFGH")))
        assertEquals(0, result.added)
        assertEquals(2, result.skippedInvalid)
    }

    @Test
    fun siteComesFromPluginNotFile() {
        import(backup(entry(MYNTRA, ""","site":"amazon"""")))
        assertEquals("myntra", items().single().site)
    }

    @Test
    fun importDropsInvalidTargetAndPriceEntries() {
        val history = ""","history":[
            {"price":0,"currency":"INR","timestamp":1},
            {"price":-5,"currency":"INR","timestamp":2},
            {"price":"NaN","currency":"INR","timestamp":3},
            {"price":1e12,"currency":"INR","timestamp":4},
            {"price":100,"currency":"INR","timestamp":5},
            {"price":null,"currency":"INR","timestamp":6,"error":"down"},
            {"price":null,"currency":"INR","timestamp":7}
        ]"""
        for (target in listOf("0", "-1", "\"NaN\"", "1e12", "\"Infinity\"")) {
            val r = import(backup(entry(AMAZON, ""","targetPrice":$target$history""")))
            assertEquals(1, r.added)
            val saved = items().single()
            assertNull("target $target", saved.targetPrice)
            assertEquals(listOf<Double?>(100.0, null), pointsOf(saved.id).map { it.price })
            runBlocking { repo.delete(saved) }
        }
    }

    @Test
    fun validTargetAndLastAlertedKeptOthersNulled() {
        import(backup(entry(AMAZON, ""","targetPrice":500,"lastAlertedPrice":-2""")))
        val saved = items().single()
        assertEquals(500.0, saved.targetPrice!!, 0.0)
        assertNull(saved.lastAlertedPrice)
    }

    @Test
    fun titleTrimmedCappedAndBlankFallsBackToHost() {
        val long = "x".repeat(500)
        import(backup(
            """{"title":"  $long  ","url":"$AMAZON"}""",
            """{"title":"   ","url":"$MYNTRA"}""",
        ))
        val byUrl = items().associateBy { it.url }
        assertEquals(300, byUrl.getValue(AMAZON).title.length)
        assertEquals("www.myntra.com", byUrl.values.first { it.site == "myntra" }.title)
    }

    @Test
    fun importCapsHistoryLength() {
        val points = (1..5_100).joinToString(",") { """{"price":10,"currency":"INR","timestamp":$it}""" }
        import(backup(entry(AMAZON, ""","history":[$points]""")))
        val pts = pointsOf(items().single().id)
        assertEquals(5_000, pts.size)
        assertEquals(5_100L, pts.maxOf { it.timestamp })
        assertEquals(101L, pts.minOf { it.timestamp })
    }

    @Test
    fun importCapsTotalItems() {
        val many = (1..2_005).map { entry("https://www.amazon.in/dp/B0${"%08d".format(it)}") }
        val r = import(backup(*many.toTypedArray()))
        assertEquals(ImportResult(2_000, 0, 5), r)
    }

    @Test
    fun oversizeInputRejected() {
        val big = "x".repeat(10 * 1024 * 1024 + 1)
        try {
            import(big)
            fail("expected BackupFormatException")
        } catch (e: BackupFormatException) {
            // expected
        }
    }

    @Test
    fun unknownKeysIgnored() {
        val json = """{"version":1,"exportedAt":1,"extra":{"a":1},"items":[{"title":"T","url":"$AMAZON","zzz":[1,2],"id":999}]}"""
        assertEquals(ImportResult(1, 0, 0), import(json))
        assertTrue(items().single().id != 999L)
    }

    @Test
    fun emptyItemsArrayIsFineAndReportsZero() {
        assertEquals(ImportResult(0, 0, 0), import(backup()))
    }

    private fun assertFormatErrorAndUnchanged(json: String) {
        try {
            import(json)
            fail("expected BackupFormatException")
        } catch (e: BackupFormatException) {
            // expected
        }
        assertTrue(items().isEmpty())
    }

    @Test
    fun truncatedDocumentAfterValidItemsChangesNothing() {
        assertFormatErrorAndUnchanged("""{"version":1,"exportedAt":1,"items":[{"title":"T","url":"$AMAZON"},""")
    }

    @Test
    fun wrongVersionAfterItemsAppearChangesNothing() {
        assertFormatErrorAndUnchanged("""{"items":[{"title":"T","url":"$AMAZON"}],"exportedAt":1,"version":2}""")
    }

    @Test
    fun itemsNotAnArrayChangesNothing() {
        assertFormatErrorAndUnchanged("""{"version":1,"exportedAt":1,"items":{"a":{"url":"$AMAZON"}}}""")
    }

    @Test
    fun databaseFailureMidImportRollsEverythingBack() {
        db.openHelper.writableDatabase.execSQL(
            "CREATE TRIGGER boom BEFORE INSERT ON price_points WHEN NEW.currency = 'BOOM' " +
                "BEGIN SELECT RAISE(ABORT, 'boom'); END",
        )
        val good = entry(AMAZON, ""","history":[{"price":5,"currency":"INR","timestamp":1}]""")
        val bad = entry(MYNTRA, ""","history":[{"price":5,"currency":"BOOM","timestamp":1}]""")
        try {
            import(backup(good, bad))
            fail("expected the database failure to propagate")
        } catch (e: BackupFormatException) {
            fail("not a format error")
        } catch (e: Exception) {
            // expected
        }
        assertTrue(items().isEmpty())
    }

    @Test
    fun validItemsKeptWhenALaterItemIsInvalidInOneTransaction() {
        val r = import(backup(entry(AMAZON), "{\"url\":5}", entry(MYNTRA)))
        assertEquals(ImportResult(2, 0, 1), r)
        assertEquals(2, items().size)
    }

    @Test
    fun futureTimestampsAreClampedAndNegativeOnesDropped() {
        val now = System.currentTimeMillis()
        val far = now + 365L * 24 * 3_600_000
        val history = ""","addedAt":$far,"history":[
            {"price":100,"currency":"INR","timestamp":$now},
            {"price":1,"currency":"INR","timestamp":$far},
            {"price":2,"currency":"INR","timestamp":-5}
        ]"""
        import(backup(entry(AMAZON, history)))
        val saved = items().single()
        val limit = System.currentTimeMillis() + 24L * 3_600_000
        assertTrue(saved.addedAt <= limit)
        val pts = pointsOf(saved.id)
        assertEquals(2, pts.size)
        assertTrue(pts.all { it.timestamp in 0..limit })
    }

    @Test
    fun negativeAddedAtFallsBackToNow() {
        val before = System.currentTimeMillis()
        import(backup(entry(AMAZON, ""","addedAt":-1""")))
        assertTrue(items().single().addedAt >= before)
    }

    @Test
    fun unsortedHistoryKeepsMostRecentAfterSorting() {
        val stamps = (1..5_010).toList().shuffled(java.util.Random(1))
        val points = stamps.joinToString(",") { """{"price":10,"currency":"INR","timestamp":$it}""" }
        import(backup(entry(AMAZON, ""","history":[$points]""")))
        val pts = pointsOf(items().single().id)
        assertEquals(5_000, pts.size)
        assertEquals(11L, pts.minOf { it.timestamp })
        assertEquals(pts.map { it.timestamp }.sorted(), pts.map { it.timestamp })
    }

    @Test
    fun nonObjectItemsCountAsInvalid() {
        val r = import(backup("1", "\"x\"", "null", entry(AMAZON)))
        assertEquals(ImportResult(1, 0, 3), r)
    }
}
