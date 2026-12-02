package com.pitgpt.galaxy.core.model

/**
 * A local Galaxy presentation profile for a conversation and its avatar.
 *
 * Lila Core owns the canonical identity used by connected model turns.
 * [personaDefinition] is retained as local profile metadata and is not sent to Core.
 */
data class CharacterProfile(
    val id: String,
    val displayName: String,
    val description: String,
    val personaDefinition: String,
    val avatarId: String? = null,
    val voiceId: String? = null,
    val modelProviderId: String? = null,
    val isBuiltIn: Boolean = false,
    val avatarImageUri: String? = null
)
