package com.pricewishlist.ui

import java.text.DateFormat
import java.util.Date

/** Medium date + short time in the device locale, e.g. "21 Dec 2026, 9:30 am". */
fun formatTimestamp(millis: Long): String =
    DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(Date(millis))
