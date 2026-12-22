package com.pitgpt.galaxy.data.providers.comfyui

import java.util.concurrent.ConcurrentHashMap

data class ComfyUiJobRecord(
    val promptId: String,
    val requestId: String,
    val createdAtEpochMillis: Long,
    val cancelled: Boolean = false,
    val submissionStarted: Boolean = false
)

/** Store only correlation metadata; production implementation must use SQLCipher. */
interface ComfyUiJobStore {
    suspend fun put(record: ComfyUiJobRecord)
    suspend fun get(promptId: String): ComfyUiJobRecord?
    /** Marks a job cancelled only after its durable submission claim exists. */
    suspend fun markCancelled(promptId: String)
    suspend fun all(): List<ComfyUiJobRecord> = emptyList()
    /** Atomically claims PREPARED unless the job is already submitted or cancelled. */
    suspend fun markSubmissionStarted(promptId: String): Boolean
    suspend fun delete(promptId: String) = Unit
}

/** Development/test only. Process death loses request correlation. */
class InMemoryComfyUiJobStore : ComfyUiJobStore {
    private val records = ConcurrentHashMap<String, ComfyUiJobRecord>()
    override suspend fun put(record: ComfyUiJobRecord) {
        check(records.putIfAbsent(record.promptId, record) == null) { "ComfyUI job is already registered" }
    }
    override suspend fun get(promptId: String) = records[promptId]
    override suspend fun all(): List<ComfyUiJobRecord> = records.values.toList()
    override suspend fun markSubmissionStarted(promptId: String): Boolean {
        var claimed = false
        records.computeIfPresent(promptId) { _, record ->
            if (!record.submissionStarted && !record.cancelled) {
                claimed = true
                record.copy(submissionStarted = true)
            } else {
                record
            }
        }
        return claimed
    }
    override suspend fun delete(promptId: String) { records.remove(promptId) }
    override suspend fun markCancelled(promptId: String) {
        var updated = false
        records.computeIfPresent(promptId) { _, value ->
            check(value.submissionStarted) {
                "A ComfyUI job cannot be cancelled before submission starts"
            }
            updated = true
            value.copy(cancelled = true)
        }
        check(updated) { "ComfyUI job could not be marked as cancelled" }
    }
}
