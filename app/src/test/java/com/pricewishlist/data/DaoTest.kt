package com.pricewishlist.data

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@RunWith(RobolectricTestRunner::class)
class DaoTest {
    private lateinit var db: AppDatabase

    @Before
    fun setUp() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        db = Room.inMemoryDatabaseBuilder(context, AppDatabase::class.java)
            .allowMainThreadQueries()
            .build()
    }

    @After
    fun tearDown() {
        db.close()
    }

    private fun newItem(url: String) = Item(
        title = "Thing",
        url = url,
        site = "amazon",
        imageUrl = null,
        targetPrice = null,
        needsVerification = false,
        lastAlertedPrice = null,
        addedAt = 1L,
    )

    private fun point(itemId: Long, price: Double?, ts: Long) = PricePoint(
        itemId = itemId,
        price = price,
        currency = "INR",
        timestamp = ts,
        error = if (price == null) "fetch failed" else null,
    )

    @Test
    fun duplicateUrlInsertReturnsMinusOne() = runBlocking {
        val first = db.itemDao().insert(newItem("https://x.test/p/1"))
        val second = db.itemDao().insert(newItem("https://x.test/p/1"))

        assertTrue(first > 0)
        assertEquals(-1L, second)
    }

    @Test
    fun lowestIgnoresFailedChecks() = runBlocking {
        val id = db.itemDao().insert(newItem("https://x.test/p/2"))
        db.priceDao().insert(point(id, 500.0, 1))
        db.priceDao().insert(point(id, null, 2))
        db.priceDao().insert(point(id, 450.0, 3))

        assertEquals(450.0, db.priceDao().lowest(id)!!, 0.0)
    }

    @Test
    fun lastSuccessfulSkipsFailures() = runBlocking {
        val id = db.itemDao().insert(newItem("https://x.test/p/3"))
        db.priceDao().insert(point(id, 450.0, 2))
        db.priceDao().insert(point(id, 500.0, 1))
        db.priceDao().insert(point(id, null, 3))

        val last = db.priceDao().lastSuccessful(id)

        assertEquals(450.0, last!!.price!!, 0.0)
        assertNull(db.priceDao().lastSuccessful(id + 99))
    }

    @Test
    fun deletingItemCascadesToPricePoints() = runBlocking {
        val item = newItem("https://x.test/p/4")
        val id = db.itemDao().insert(item)
        db.priceDao().insert(point(id, 500.0, 1))
        db.priceDao().insert(point(id, 450.0, 2))

        db.itemDao().delete(item.copy(id = id))

        assertTrue(db.priceDao().history(id).first().isEmpty())
        assertNull(db.priceDao().lastSuccessful(id))
    }

    @Test
    fun historyIsOrderedByTimestampThenId() = runBlocking {
        val id = db.itemDao().insert(newItem("https://x.test/p/5"))
        db.priceDao().insert(point(id, 300.0, 30))
        db.priceDao().insert(point(id, 100.0, 10))
        db.priceDao().insert(point(id, 200.0, 20))
        db.priceDao().insert(point(id, 250.0, 20))

        val prices = db.priceDao().history(id).first().map { it.price }

        assertEquals(listOf(100.0, 200.0, 250.0, 300.0), prices)
    }
}
