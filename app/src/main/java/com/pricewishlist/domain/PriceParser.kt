package com.pricewishlist.domain

private val NUMBER_PATTERN = Regex("""\d[\d,]*(?:\.\d+)?""")

/** Extracts the first number from price text such as "₹1,299.00" or "Rs. 1299"; null if none. */
fun parsePrice(text: String): Double? =
    NUMBER_PATTERN.find(text)?.value?.replace(",", "")?.toDoubleOrNull()
