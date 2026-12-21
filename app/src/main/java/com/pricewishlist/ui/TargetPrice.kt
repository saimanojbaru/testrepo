package com.pricewishlist.ui

const val MAX_TARGET_PRICE = 10_000_000.0

// Plain digits, or thousands commas in correct groups: 1,299 / 1,299,000 (western) / 1,29,999 (Indian).
// A comma group of any other size (e.g. "1,5") is ambiguous (decimal comma?) and rejected. '.' is the only decimal separator.
private val TARGET_PATTERN = Regex("""^(\d{1,3}(,\d{3})+|\d{1,2}(,\d{2})+,\d{3}|\d+)(\.\d+)?$""")

/** Target text -> price in (0, [MAX_TARGET_PRICE]], or null when invalid. */
fun parseTarget(text: String): Double? {
    val trimmed = text.trim()
    if (!TARGET_PATTERN.matches(trimmed)) return null
    val value = trimmed.replace(",", "").toDoubleOrNull() ?: return null
    return value.takeIf { it.isFinite() && it > 0 && it <= MAX_TARGET_PRICE }
}
