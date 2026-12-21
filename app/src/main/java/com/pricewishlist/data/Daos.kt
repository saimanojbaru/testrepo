package com.pricewishlist.data

import androidx.room.Dao
import androidx.room.Delete
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Update
import kotlinx.coroutines.flow.Flow

@Dao
interface ItemDao {
    @Query("SELECT * FROM items ORDER BY addedAt DESC")
    fun observeAll(): Flow<List<Item>>

    @Query("SELECT * FROM items WHERE id = :id")
    fun observeById(id: Long): Flow<Item?>

    /** Returns the new row id, or -1 if an item with the same url exists. */
    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insert(item: Item): Long

    @Query("SELECT * FROM items ORDER BY addedAt DESC")
    suspend fun getAll(): List<Item>

    @Query("SELECT * FROM items WHERE id = :id")
    suspend fun getById(id: Long): Item?

    @Update
    suspend fun update(item: Item)

    // Targeted writes: never overwrite a whole row from a possibly stale snapshot.
    @Query("UPDATE items SET needsVerification = :flag WHERE id = :id")
    suspend fun setNeedsVerification(id: Long, flag: Boolean)

    @Query("UPDATE items SET lastAlertedPrice = :price WHERE id = :id")
    suspend fun setLastAlertedPrice(id: Long, price: Double?)

    @Query("UPDATE items SET targetPrice = :target, lastAlertedPrice = :lastAlerted WHERE id = :id")
    suspend fun setTarget(id: Long, target: Double?, lastAlerted: Double?)

    @Delete
    suspend fun delete(item: Item)
}

@Dao
interface PriceDao {
    @Insert
    suspend fun insert(point: PricePoint)

    @Query("SELECT * FROM price_points ORDER BY timestamp ASC, id ASC")
    fun observeAll(): Flow<List<PricePoint>>

    @Query("SELECT * FROM price_points WHERE itemId = :itemId ORDER BY timestamp ASC, id ASC")
    fun history(itemId: Long): Flow<List<PricePoint>>

    @Query("SELECT * FROM price_points WHERE itemId = :itemId ORDER BY timestamp DESC, id DESC LIMIT 1")
    suspend fun lastPoint(itemId: Long): PricePoint?

    @Query(
        "SELECT * FROM price_points WHERE itemId = :itemId AND error LIKE 'needs verification: %' " +
            "ORDER BY timestamp DESC, id DESC LIMIT 1",
    )
    suspend fun lastFlagged(itemId: Long): PricePoint?

    @Query("SELECT MIN(price) FROM price_points WHERE itemId = :itemId AND price IS NOT NULL")
    suspend fun lowest(itemId: Long): Double?

    @Query(
        "SELECT * FROM price_points WHERE itemId = :itemId AND price IS NOT NULL " +
            "ORDER BY timestamp DESC, id DESC LIMIT 1",
    )
    suspend fun lastSuccessful(itemId: Long): PricePoint?
}
