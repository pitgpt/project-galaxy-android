package com.pitgpt.galaxy.data.repository

import com.pitgpt.galaxy.core.model.ImagePromptPreset
import com.pitgpt.galaxy.core.repository.ImagePromptPresetStore
import com.pitgpt.galaxy.data.local.dao.ImagePromptPresetDao
import com.pitgpt.galaxy.data.local.entity.toDomain
import com.pitgpt.galaxy.data.local.entity.toEntity

/** Persists prompt presets only in Galaxy's SQLCipher-backed Room database. */
class RoomImagePromptPresetStore(private val dao: ImagePromptPresetDao) : ImagePromptPresetStore {
    override suspend fun listForConversation(conversationId: String): List<ImagePromptPreset> {
        require(conversationId.isNotBlank()) { "Conversation ID must not be blank" }
        return dao.listForConversation(conversationId).map { it.toDomain() }
    }

    override suspend fun save(preset: ImagePromptPreset) { dao.saveIfScopeMatches(preset.toEntity()) }

    override suspend fun get(presetId: String): ImagePromptPreset? {
        require(presetId.isNotBlank()) { "Preset ID must not be blank" }
        return dao.get(presetId)?.toDomain()
    }

    override suspend fun delete(presetId: String, conversationId: String) {
        require(presetId.isNotBlank() && conversationId.isNotBlank()) { "Preset scope is invalid" }
        dao.delete(presetId, conversationId)
    }
}
