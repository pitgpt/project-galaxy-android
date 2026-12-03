package com.pitgpt.galaxy.core.repository

import com.pitgpt.galaxy.core.model.ImagePromptPreset

/** SQLCipher-backed storage for reusable generation prompts. Scope is a Lila conversation. */
interface ImagePromptPresetStore {
    suspend fun listForConversation(conversationId: String): List<ImagePromptPreset>
    suspend fun save(preset: ImagePromptPreset)
    suspend fun get(presetId: String): ImagePromptPreset?
    suspend fun delete(presetId: String, conversationId: String)
}
