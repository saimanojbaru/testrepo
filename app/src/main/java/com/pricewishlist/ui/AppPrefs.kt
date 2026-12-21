package com.pricewishlist.ui

import android.content.Context

private const val PREFS_NAME = "price_wishlist"
private const val KEY_HOURS = "check_hours"
const val DEFAULT_CHECK_HOURS = 24
val CHECK_HOUR_OPTIONS = listOf(12, 24)

/** Saved background-check frequency (hours between checks). */
object AppPrefs {
    fun checkHours(context: Context): Int {
        val saved = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).getInt(KEY_HOURS, DEFAULT_CHECK_HOURS)
        return if (saved in CHECK_HOUR_OPTIONS) saved else DEFAULT_CHECK_HOURS
    }

    fun setCheckHours(context: Context, hours: Int) {
        require(hours in CHECK_HOUR_OPTIONS) { "hours must be one of $CHECK_HOUR_OPTIONS" }
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit().putInt(KEY_HOURS, hours).apply()
    }
}
