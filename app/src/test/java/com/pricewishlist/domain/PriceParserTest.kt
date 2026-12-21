package com.pricewishlist.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PriceParserTest {
    @Test fun parsesRupeeSymbolWithCommasAndDecimals() = assertEquals(1299.0, parsePrice("₹1,299.00")!!, 0.0)
    @Test fun parsesRsDotPrefix() = assertEquals(1299.0, parsePrice("Rs. 1299")!!, 0.0)
    @Test fun parsesRsPrefixWithCommas() = assertEquals(1299.0, parsePrice("Rs 1,299")!!, 0.0)
    @Test fun parsesBareCommaNumber() = assertEquals(1299.0, parsePrice("1,299")!!, 0.0)
    @Test fun parsesDollarDecimal() = assertEquals(12.5, parsePrice("$12.50")!!, 0.0)
    @Test fun unavailableTextIsNull() = assertNull(parsePrice("Currently unavailable"))
    @Test fun emptyIsNull() = assertNull(parsePrice(""))
}
