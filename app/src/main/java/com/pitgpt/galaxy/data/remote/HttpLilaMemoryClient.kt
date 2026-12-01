package com.pitgpt.galaxy.data.remote

import org.json.JSONObject
import java.net.URLEncoder

data class LilaMemorySnippet(
    val memoryId: String,
    val content: String
)

enum class LilaMemoryBackfillState {
    NOT_STARTED,
    RUNNING,
    BUSY,
    COMPLETE
}

enum class LilaMemoryBackfillBatchState {
    PROGRESSED,
    BUSY,
    COMPLETE
}

data class LilaMemoryBackfillStatus(
    val state: LilaMemoryBackfillState,
    val scannedCount: Int,
    val remainingCount: Int,
    val updatedAtEpochMillis: Long
)

data class LilaMemoryBackfillBatch(
    val state: LilaMemoryBackfillBatchState,
    val scannedCount: Int,
    val embeddedCount: Int,
    val skippedCount: Int,
    val complete: Boolean
)

data class LilaMemoryBackfillResult(
    val status: LilaMemoryBackfillStatus,
    val batch: LilaMemoryBackfillBatch
)

/**
 * Owner-scoped memory API client. The supplied transport owns HTTPS validation,
 * Bearer authentication, response bounds, cancellation and sanitized errors.
 */
class HttpLilaMemoryClient(
    private val requestJson: suspend (method: String, path: String, body: JSONObject?) -> JSONObject
) {
    suspend fun search(query: String = "", limit: Int = 20): List<LilaMemorySnippet> {
        require(query.length <= MAX_QUERY_CHARS)
        require(limit in 1..MAX_MEMORIES)

        val queryPart = query.trim().takeIf { it.isNotEmpty() }
            ?.let { "&query=${encode(it)}" }
            .orEmpty()
        val payload = requestJson(
            "GET",
            "/v1/lila/memories/search?limit=$limit$queryPart",
            null
        )
        val array = payload.optJSONArray("memories")
            ?: throw GalaxyApiException(null, "Сервис Lila вернул некорректный список воспоминаний.")
        if (array.length() > limit) {
            throw GalaxyApiException(null, "Список воспоминаний превышает допустимый размер.")
        }
        return buildList {
            for (index in 0 until array.length()) {
                val item = array.optJSONObject(index)
                    ?: throw GalaxyApiException(null, "Сервис Lila вернул некорректное воспоминание.")
                val memoryId = item.optString("memory_id", "")
                val content = item.optString("content", "")
                if (memoryId.isBlank() || memoryId.length > MAX_MEMORY_ID_CHARS ||
                    content.isBlank() || content.length > MAX_MEMORY_CONTENT_CHARS
                ) {
                    throw GalaxyApiException(null, "Сервис Lila вернул некорректное воспоминание.")
                }
                add(LilaMemorySnippet(memoryId, content))
            }
        }
    }

    suspend fun getBackfillStatus(): LilaMemoryBackfillStatus {
        val payload = requestJson("GET", BACKFILL_PATH, null)
        return parseBackfillStatus(payload)
    }

    /**
     * Executes exactly one explicitly requested, bounded Core batch.
     * No provider credentials or embedding profile are accepted from the client.
     */
    suspend fun runBackfillBatch(batchSize: Int = MAX_BACKFILL_BATCH_SIZE): LilaMemoryBackfillResult {
        require(batchSize in 1..MAX_BACKFILL_BATCH_SIZE)
        val payload = requestJson(
            "POST",
            BACKFILL_PATH,
            JSONObject().put("batch_size", batchSize)
        )
        val status = payload.optJSONObject("status")
            ?: throw invalidBackfillResponse()
        val batch = payload.optJSONObject("batch")
            ?: throw invalidBackfillResponse()
        val parsedStatus = parseBackfillStatus(status)
        val parsedBatch = parseBackfillBatch(batch)
        if (parsedBatch.state == LilaMemoryBackfillBatchState.COMPLETE &&
            parsedStatus.state != LilaMemoryBackfillState.COMPLETE
        ) {
            throw invalidBackfillResponse()
        }
        if (parsedBatch.state == LilaMemoryBackfillBatchState.BUSY &&
            parsedStatus.state != LilaMemoryBackfillState.BUSY
        ) {
            throw invalidBackfillResponse()
        }
        return LilaMemoryBackfillResult(parsedStatus, parsedBatch)
    }

    suspend fun save(memoryId: String, content: String): LilaMemorySnippet {
        require(memoryId.isNotBlank() && memoryId.length <= MAX_MEMORY_ID_CHARS)
        require(content.isNotBlank() && content.length <= MAX_MEMORY_CONTENT_CHARS)
        val payload = requestJson(
            "PUT",
            "/v1/lila/memories/${encode(memoryId)}",
            JSONObject().put("content", content)
        )
        if (payload.optString("memory_id", "") != memoryId || !payload.optBoolean("saved")) {
            throw GalaxyApiException(null, "Сервис Lila не подтвердил сохранение воспоминания.")
        }
        return LilaMemorySnippet(memoryId, content)
    }

    suspend fun delete(memoryId: String): Boolean {
        require(memoryId.isNotBlank() && memoryId.length <= MAX_MEMORY_ID_CHARS)
        val payload = requestJson(
            "DELETE",
            "/v1/lila/memories/${encode(memoryId)}",
            null
        )
        if (payload.optString("memory_id", "") != memoryId) {
            throw GalaxyApiException(null, "Сервис Lila вернул некорректный результат удаления.")
        }
        return payload.optBoolean("deleted")
    }

    private fun parseBackfillStatus(payload: JSONObject): LilaMemoryBackfillStatus {
        val state = when (payload.opt("state") as? String) {
            "not_started" -> LilaMemoryBackfillState.NOT_STARTED
            "running" -> LilaMemoryBackfillState.RUNNING
            "busy" -> LilaMemoryBackfillState.BUSY
            "complete" -> LilaMemoryBackfillState.COMPLETE
            else -> throw invalidBackfillResponse()
        }
        val status = LilaMemoryBackfillStatus(
            state = state,
            scannedCount = readNonNegativeInt(payload, "scanned_count"),
            remainingCount = readNonNegativeInt(payload, "remaining_count"),
            updatedAtEpochMillis = readNonNegativeLong(payload, "updated_at_epoch_millis")
        )
        if (state == LilaMemoryBackfillState.NOT_STARTED &&
            (status.scannedCount != 0 || status.updatedAtEpochMillis != 0L)
        ) {
            throw invalidBackfillResponse()
        }
        if (state == LilaMemoryBackfillState.COMPLETE && status.remainingCount != 0) {
            throw invalidBackfillResponse()
        }
        return status
    }

    private fun parseBackfillBatch(payload: JSONObject): LilaMemoryBackfillBatch {
        val state = when (payload.opt("state") as? String) {
            "progressed" -> LilaMemoryBackfillBatchState.PROGRESSED
            "busy" -> LilaMemoryBackfillBatchState.BUSY
            "complete" -> LilaMemoryBackfillBatchState.COMPLETE
            else -> throw invalidBackfillResponse()
        }
        val batch = LilaMemoryBackfillBatch(
            state = state,
            scannedCount = readNonNegativeInt(payload, "scanned_count"),
            embeddedCount = readNonNegativeInt(payload, "embedded_count"),
            skippedCount = readNonNegativeInt(payload, "skipped_count"),
            complete = payload.opt("complete") as? Boolean ?: throw invalidBackfillResponse()
        )
        when (state) {
            LilaMemoryBackfillBatchState.PROGRESSED -> {
                if (batch.scannedCount < 1 ||
                    batch.embeddedCount + batch.skippedCount != batch.scannedCount
                ) {
                    throw invalidBackfillResponse()
                }
            }
            LilaMemoryBackfillBatchState.BUSY -> {
                if (batch.scannedCount != 0 || batch.embeddedCount != 0 ||
                    batch.skippedCount != 0 || batch.complete
                ) {
                    throw invalidBackfillResponse()
                }
            }
            LilaMemoryBackfillBatchState.COMPLETE -> {
                if (batch.scannedCount != 0 || batch.embeddedCount != 0 ||
                    batch.skippedCount != 0 || !batch.complete
                ) {
                    throw invalidBackfillResponse()
                }
            }
        }
        return batch
    }

    private fun readNonNegativeInt(payload: JSONObject, key: String): Int {
        val number = payload.opt(key) as? Number ?: throw invalidBackfillResponse()
        val value = number.toLong()
        if (value < 0L || value > Int.MAX_VALUE ||
            number.toDouble().isNaN() || number.toDouble().isInfinite() ||
            number.toDouble() != value.toDouble()
        ) {
            throw invalidBackfillResponse()
        }
        return value.toInt()
    }

    private fun readNonNegativeLong(payload: JSONObject, key: String): Long {
        val number = payload.opt(key) as? Number ?: throw invalidBackfillResponse()
        val value = number.toLong()
        if (value < 0L || number.toDouble().isNaN() ||
            number.toDouble().isInfinite() || number.toDouble() != value.toDouble()
        ) {
            throw invalidBackfillResponse()
        }
        return value
    }

    private fun invalidBackfillResponse() = GalaxyApiException(
        null,
        "Сервис Lila вернул некорректное состояние индексации памяти."
    )

    private fun encode(value: String): String =
        URLEncoder.encode(value, Charsets.UTF_8.name()).replace("+", "%20")

    private companion object {
        const val MAX_QUERY_CHARS = 512
        const val MAX_MEMORY_ID_CHARS = 128
        const val MAX_MEMORY_CONTENT_CHARS = 4_000
        const val MAX_MEMORIES = 20
        const val MAX_BACKFILL_BATCH_SIZE = 16
        const val BACKFILL_PATH = "/v1/lila/memory/vector-backfill"
    }
}
