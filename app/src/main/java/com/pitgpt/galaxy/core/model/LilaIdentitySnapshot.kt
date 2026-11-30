package com.pitgpt.galaxy.core.model

/**
 * Read-only client projection of the canonical identity served by Lila Core.
 *
 * Owner-specific goals, preferences, memories and history are deliberately
 * absent: those remain in the authenticated owner's context partition.
 */
data class LilaIdentitySnapshot(
    val agentId: String,
    val schemaVersion: Int,
    val displayName: String,
    val persona: String,
    val communicationPrinciples: List<String>,
    val safetyBoundaries: List<String>,
    val visualReferenceId: String?,
    val voiceReferenceId: String?,
    val identityRevision: String
) {
    init {
        require(agentId == PRIMARY_AGENT_ID)
        require(schemaVersion == SUPPORTED_SCHEMA_VERSION)
        require(displayName.isNotBlank() && displayName.length <= 64)
        require(persona.isNotBlank() && persona.length <= 4_000)
        require(communicationPrinciples.size in 1..16)
        require(communicationPrinciples.all { it.isNotBlank() && it.length <= 4_000 })
        require(safetyBoundaries.size in 1..16)
        require(safetyBoundaries.all { it.isNotBlank() && it.length <= 4_000 })
        require(visualReferenceId == null || (visualReferenceId.isNotBlank() && visualReferenceId.length <= 128))
        require(voiceReferenceId == null || (voiceReferenceId.isNotBlank() && voiceReferenceId.length <= 128))
        require(identityRevision.matches(Regex("^[a-f0-9]{64}$")))
    }

    companion object {
        const val PRIMARY_AGENT_ID = "lila.primary"
        const val SUPPORTED_SCHEMA_VERSION = 1
    }
}
