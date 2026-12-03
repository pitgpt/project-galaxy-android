package com.pitgpt.galaxy.data.local.entity

import androidx.room.Entity
import androidx.room.Index
import androidx.room.PrimaryKey
import com.pitgpt.galaxy.core.model.ImagePromptPreset
import org.json.JSONArray

@Entity(
    tableName = "image_prompt_presets",
    indices = [
        Index(value = ["conversationId", "updatedAtEpochMillis"]),
        Index(value = ["characterId", "updatedAtEpochMillis"])
    ]
)
data class ImagePromptPresetEntity(
    @PrimaryKey val id: String,
    val conversationId: String,
    val characterId: String?,
    val title: String,
    val prompt: String,
    val negativePrompt: String,
    val tagsJson: String,
    val favorite: Boolean,
    val createdAtEpochMillis: Long,
    val updatedAtEpochMillis: Long
) {
    override fun toString(): String =
        "ImagePromptPresetEntity(id=$id, conversationId=$conversationId, characterId=$characterId, title=$title, prompt=<redacted>, negativePrompt=<redacted>, tagsJsonChars=${tagsJson.length}, favorite=$favorite, createdAtEpochMillis=$createdAtEpochMillis, updatedAtEpochMillis=$updatedAtEpochMillis)"
}

fun ImagePromptPreset.toEntity() = ImagePromptPresetEntity(
    id = id,
    conversationId = conversationId,
    characterId = characterId,
    title = title,
    prompt = prompt,
    negativePrompt = negativePrompt,
    tagsJson = JSONArray().apply { tags.forEach { put(it) } }.toString(),
    favorite = favorite,
    createdAtEpochMillis = createdAtEpochMillis,
    updatedAtEpochMillis = updatedAtEpochMillis
)

fun ImagePromptPresetEntity.toDomain(): ImagePromptPreset {
    val json = JSONArray(tagsJson)
    val decodedTags = ArrayList<String>(json.length())
    for (index in 0 until json.length()) decodedTags += json.getString(index)
    return ImagePromptPreset(
        id = id, conversationId = conversationId, characterId = characterId,
        title = title, prompt = prompt, negativePrompt = negativePrompt,
        tags = decodedTags, favorite = favorite,
        createdAtEpochMillis = createdAtEpochMillis, updatedAtEpochMillis = updatedAtEpochMillis
    )
}
