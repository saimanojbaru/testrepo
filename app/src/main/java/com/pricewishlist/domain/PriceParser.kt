package com.pricewishlist.domain

private val NUMBER_PATTERN = Regex("""\d[\d,]*(?:\.\d+)?""")

/**
 * Extracts the FIRST number from price text such as "₹1,299.00" or "Rs. 1299".
 * Only safe on a single-price string: callers must pass one isolated price node,
 * not concatenated MRP + deal text. Returns null when there is no number or the value is <= 0.
 */
fun parsePrice(text: String): Double? =
    NUMBER_PATTERN.find(text)?.value?.replace(",", "")?.toDoubleOrNull()?.takeIf { it > 0 }
