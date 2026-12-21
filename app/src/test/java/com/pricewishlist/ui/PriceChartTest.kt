package com.pricewishlist.ui

import com.pricewishlist.data.PricePoint
import org.junit.Assert.assertEquals
import org.junit.Test

class PriceChartTest {
    private fun point(t: Long, price: Double?) =
        PricePoint(itemId = 1, price = price, currency = "INR", timestamp = t, error = if (price == null) "x" else null)

    @Test
    fun chartPointsIgnoreFailures() {
        val points = chartPoints(listOf(point(3, 300.0), point(1, 100.0), point(2, null)))

        assertEquals(listOf(1L to 100.0, 3L to 300.0), points)
    }
}
