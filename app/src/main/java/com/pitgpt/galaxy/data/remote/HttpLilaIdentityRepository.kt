package com.pitgpt.galaxy.data.remote

import com.pitgpt.galaxy.core.model.LilaIdentitySnapshot
import com.pitgpt.galaxy.core.repository.LilaIdentityRepository
import org.json.JSONArray
import org.json.JSONObject
import java.security.MessageDigest

/**
 * Loads the canonical identity through the existing authenticated Core transport.
 *
 * The repository never falls back to a bundled persona and does not cache the
 * response. Core remains the only authority; HTTPS and the shared transport's
 * bounded response handling apply to this request as well.
 */
class HttpLilaIdentityRepository(
    private val providerCatalog: HttpLilaProviderCatalog
) : LilaIdentityRepository {
    override suspend fun getPrimaryIdentity(): LilaIdentitySnapshot {
        val payload = providerCatalog.requestJson(
            method = "GET",
            path = "/v1/lila/identity",
            maxResponseBytes = MAX_IDENTITY_RESPONSE_BYTES
        )
        return parseSnapshot(payload)
    }

    private fun parseSnapshot(payload: JSONObject): LilaIdentitySnapshot {
        val keys = payload.keys().asSequence().toSet()
        if (keys != IDENTITY_KEYS) invalidIdentity()

        val versionNumber = payload.opt("schema_version") as? Number ?: invalidIdentity()
        val versionValue = versionNumber.toDouble()
        val schemaVersion = versionNumber.toInt()
        if (!versionValue.isFinite() || versionValue != schemaVersion.toDouble()) invalidIdentity()

        val snapshot = try {
            LilaIdentitySnapshot(
                agentId = requiredString(payload, "agent_id", 64),
                schemaVersion = schemaVersion,
                displayName = requiredString(payload, "display_name", 64),
                persona = requiredString(payload, "persona", 4_000),
                communicationPrinciples = requiredStringArray(payload, "communication_principles"),
                safetyBoundaries = requiredStringArray(payload, "safety_boundaries"),
                visualReferenceId = nullableString(payload, "visual_reference_id", 128),
                voiceReferenceId = nullableString(payload, "voice_reference_id", 128),
                identityRevision = requiredString(payload, "identity_revision", 64)
            )
        } catch (_: IllegalArgumentException) {
            invalidIdentity()
        }

        val expected = calculateRevision(snapshot).toByteArray(Charsets.US_ASCII)
        val actual = snapshot.identityRevision.toByteArray(Charsets.US_ASCII)
        if (!MessageDigest.isEqual(expected, actual)) invalidIdentity()
        return snapshot
    }

    private fun requiredString(payload: JSONObject, key: String, maxLength: Int): String {
        val value = payload.opt(key) as? String ?: invalidIdentity()
        if (value.isBlank() || value.length > maxLength) invalidIdentity()
        return value
    }

    private fun nullableString(payload: JSONObject, key: String, maxLength: Int): String? {
        if (!payload.has(key)) invalidIdentity()
        if (payload.isNull(key)) return null
        val value = payload.opt(key) as? String ?: invalidIdentity()
        if (value.isBlank() || value.length > maxLength) invalidIdentity()
        return value
    }

    private fun requiredStringArray(payload: JSONObject, key: String): List<String> {
        val values = payload.opt(key) as? JSONArray ?: invalidIdentity()
        if (values.length() !in 1..16) invalidIdentity()
        return buildList {
            for (index in 0 until values.length()) {
                val value = values.opt(index) as? String ?: invalidIdentity()
                if (value.isBlank() || value.length > 4_000) invalidIdentity()
                add(value)
            }
        }
    }

    /**
     * Mirrors Core's sorted, compact, UTF-8 JSON canonicalization exactly.
     * identity_revision itself is excluded from the digest payload.
     */
    private fun calculateRevision(snapshot: LilaIdentitySnapshot): String {
        val canonical = buildString {
            append('{')
            append("\"agent_id\":").append(quote(snapshot.agentId)).append(',')
            append("\"communication_principles\":").append(stringArray(snapshot.communicationPrinciples)).append(',')
            append("\"display_name\":").append(quote(snapshot.displayName)).append(',')
            append("\"persona\":").append(quote(snapshot.persona)).append(',')
            append("\"safety_boundaries\":").append(stringArray(snapshot.safetyBoundaries)).append(',')
            append("\"schema_version\":").append(snapshot.schemaVersion).append(',')
            append("\"visual_reference_id\":").append(nullableJson(snapshot.visualReferenceId)).append(',')
            append("\"voice_reference_id\":").append(nullableJson(snapshot.voiceReferenceId))
            append('}')
        }
        val digest = MessageDigest.getInstance("SHA-256").digest(canonical.toByteArray(Charsets.UTF_8))
        val alphabet = "0123456789abcdef"
        return buildString(digest.size * 2) {
            digest.forEach { byte ->
                val value = byte.toInt() and 0xff
                append(alphabet[value ushr 4])
                append(alphabet[value and 0x0f])
            }
        }
    }

    private fun stringArray(values: List<String>): String =
        values.joinToString(prefix = "[", postfix = "]", separator = ",") { quote(it) }

    private fun nullableJson(value: String?): String = value?.let(::quote) ?: "null"

    private fun quote(value: String): String = JSONObject.quote(value)

    private fun invalidIdentity(): Nothing =
        throw GalaxyApiException(null, "Сервис Lila вернул некорректную или неподтверждённую идентичность.")

    private companion object {
        const val MAX_IDENTITY_RESPONSE_BYTES = 32 * 1024
        val IDENTITY_KEYS = setOf(
            "agent_id",
            "schema_version",
            "display_name",
            "persona",
            "communication_principles",
            "safety_boundaries",
            "visual_reference_id",
            "voice_reference_id",
            "identity_revision"
        )
    }
}
