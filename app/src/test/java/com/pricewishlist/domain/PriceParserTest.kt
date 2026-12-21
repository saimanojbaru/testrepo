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
    @Test fun zeroIsNull() = assertNull(parsePrice("0"))
    @Test fun rupeeZeroIsNull() = assertNull(parsePrice("₹0.00"))
    @Test fun parsesIndianGrouping() = assertEquals(129999.0, parsePrice("₹ 1,29,999")!!, 0.0)
    @Test fun parsesDecimalPaise() = assertEquals(1299.5, parsePrice("₹1,299.50")!!, 0.0)
    @Test fun takesFirstNumberOnly() = assertEquals(2999.0, parsePrice("MRP ₹2,999 ₹1,299")!!, 0.0)
}
