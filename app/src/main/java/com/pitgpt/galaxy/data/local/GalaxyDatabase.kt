package com.pitgpt.galaxy.data.local

import androidx.room.Database
import androidx.room.RoomDatabase
import com.pitgpt.galaxy.data.local.dao.CharacterDao
import com.pitgpt.galaxy.data.local.dao.ComfyUiJobDao
import com.pitgpt.galaxy.data.local.dao.ConversationMessageDao
import com.pitgpt.galaxy.data.local.dao.GeneratedImageDao
import com.pitgpt.galaxy.data.local.dao.ImageGenerationRequestDao
import com.pitgpt.galaxy.data.local.dao.ImagePromptPresetDao
import com.pitgpt.galaxy.data.local.dao.MemoryDao
import com.pitgpt.galaxy.data.local.entity.CharacterEntity
import com.pitgpt.galaxy.data.local.entity.ComfyUiJobEntity
import com.pitgpt.galaxy.data.local.entity.ConversationMessageEntity
import com.pitgpt.galaxy.data.local.entity.GeneratedImageEntity
import com.pitgpt.galaxy.data.local.entity.ImageGenerationRequestEntity
import com.pitgpt.galaxy.data.local.entity.ImagePromptPresetEntity
import com.pitgpt.galaxy.data.local.entity.MemoryEntity

@Database(
    entities = [
        CharacterEntity::class,
        ConversationMessageEntity::class,
        MemoryEntity::class,
        ComfyUiJobEntity::class,
        GeneratedImageEntity::class,
        ImageGenerationRequestEntity::class,
        ImagePromptPresetEntity::class
    ],
    version = 7,
    exportSchema = false
)
abstract class GalaxyDatabase : RoomDatabase() {
    abstract fun characterDao(): CharacterDao
    abstract fun conversationMessageDao(): ConversationMessageDao
    abstract fun memoryDao(): MemoryDao
    abstract fun comfyUiJobDao(): ComfyUiJobDao
    abstract fun generatedImageDao(): GeneratedImageDao
    abstract fun imageGenerationRequestDao(): ImageGenerationRequestDao
    abstract fun imagePromptPresetDao(): ImagePromptPresetDao
}
