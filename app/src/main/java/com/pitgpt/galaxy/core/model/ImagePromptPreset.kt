package com.pitgpt.galaxy.core.model

/** Reusable positive/negative prompt pair scoped to a stable Lila conversation. */
data class ImagePromptPreset(
    val id: String,
    val conversationId: String,
    val characterId: String?,
    val title: String,
    val prompt: String,
    val negativePrompt: String = "",
    val tags: List<String> = emptyList(),
    val favorite: Boolean = false,
    val createdAtEpochMillis: Long,
    val updatedAtEpochMillis: Long
) {
    init {
        require(id.matches(Regex("[A-Za-z0-9_-]{1,128}"))) { "Preset ID is invalid" }
        require(conversationId.isNotBlank() && conversationId.length <= 256) { "Conversation scope is invalid" }
        require(characterId == null || characterId.isNotBlank()) { "Character scope is invalid" }
        require(title.isNotBlank() && title.length <= MAX_TITLE_LENGTH) { "Preset title is invalid" }
        require(prompt.isNotBlank() && prompt.length <= ImageGenerationRequest.MAX_PROMPT_LENGTH) { "Prompt is invalid" }
        require(negativePrompt.length <= ImageGenerationRequest.MAX_PROMPT_LENGTH) { "Negative prompt is too long" }
        require(tags.size <= MAX_TAGS && tags.all { it.isNotBlank() && it.length <= MAX_TAG_LENGTH }) { "Preset tags are invalid" }
        require(tags.distinctBy { it.lowercase() }.size == tags.size) { "Preset tags must be unique" }
        require(createdAtEpochMillis > 0 && updatedAtEpochMillis >= createdAtEpochMillis) { "Preset timestamps are invalid" }
    }

    override fun toString(): String =
        "ImagePromptPreset(id=$id, conversationId=$conversationId, characterId=$characterId, title=$title, prompt=<redacted>, negativePrompt=<redacted>, tagsCount=${tags.size}, favorite=$favorite, createdAtEpochMillis=$createdAtEpochMillis, updatedAtEpochMillis=$updatedAtEpochMillis)"

    companion object {
        const val MAX_TITLE_LENGTH = 100
        const val MAX_TAGS = 20
        const val MAX_TAG_LENGTH = 32
    }
}
