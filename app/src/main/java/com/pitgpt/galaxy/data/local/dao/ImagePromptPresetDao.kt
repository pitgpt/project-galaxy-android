package com.pitgpt.galaxy.data.local.dao

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Transaction
import com.pitgpt.galaxy.data.local.entity.ImagePromptPresetEntity

@Dao
interface ImagePromptPresetDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(entity: ImagePromptPresetEntity)

    @Query("SELECT * FROM image_prompt_presets WHERE conversationId = :conversationId ORDER BY favorite DESC, updatedAtEpochMillis DESC, title COLLATE NOCASE ASC")
    suspend fun listForConversation(conversationId: String): List<ImagePromptPresetEntity>

    @Query("SELECT * FROM image_prompt_presets WHERE id = :id LIMIT 1")
    suspend fun get(id: String): ImagePromptPresetEntity?

    @Transaction
    suspend fun saveIfScopeMatches(entity: ImagePromptPresetEntity) {
        val existing = get(entity.id)
        if (existing != null) {
            check(existing.conversationId == entity.conversationId) {
                "A prompt preset ID is already associated with another conversation"
            }
        }
        upsert(entity)
    }

    @Query("DELETE FROM image_prompt_presets WHERE id = :id AND conversationId = :conversationId")
    suspend fun delete(id: String, conversationId: String): Int
}
