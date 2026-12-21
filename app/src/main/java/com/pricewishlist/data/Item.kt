package com.pricewishlist.data

import androidx.room.Entity
import androidx.room.Index
import androidx.room.PrimaryKey

@Entity(tableName = "items", indices = [Index(value = ["url"], unique = true)])
data class Item(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val title: String,
    val url: String,
    val site: String,
    val imageUrl: String?,
    val targetPrice: Double?,
    val needsVerification: Boolean,
    val lastAlertedPrice: Double?,
    val addedAt: Long,
)
