package com.pitgpt.galaxy.data.remote

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@RunWith(RobolectricTestRunner::class)
class HttpLilaMemoryClientTest {
    @Test
    fun blankSearchLoadsRecentMemoriesWithoutSendingAQuery() = runBlocking {
        var observedMethod = ""
        var observedPath = ""
        var observedBody: JSONObject? = JSONObject().put("unexpected", true)
        val client = HttpLilaMemoryClient { method, path, body ->
            observedMethod = method
            observedPath = path
            observedBody = body
            JSONObject().put(
                "memories",
                JSONArray().put(
                    JSONObject()
                        .put("memory_id", "memory-one")
                        .put("content", "Enjoys astronomy")
                )
            )
        }

        val memories = client.search()

        assertEquals("GET", observedMethod)
        assertEquals("/v1/lila/memories/search?limit=20", observedPath)
        assertNull(observedBody)
        assertEquals("memory-one", memories.single().memoryId)
        assertEquals("Enjoys astronomy", memories.single().content)
    }

    @Test
    fun searchEncodesQueryAndHonorsBoundedLimit() = runBlocking {
        var observedPath = ""
        val client = HttpLilaMemoryClient { _, path, _ ->
            observedPath = path
            JSONObject().put("memories", JSONArray())
        }

        client.search("space nebula", limit = 7)

        assertEquals(
            "/v1/lila/memories/search?limit=7&query=space%20nebula",
            observedPath
        )
    }

    @Test
    fun saveAndDeleteUseOwnerAuthenticatedTransportContract() = runBlocking {
        var savePath = ""
        var saveBody: JSONObject? = null
        var deletePath = ""
        val client = HttpLilaMemoryClient { method, path, body ->
            when (method) {
                "PUT" -> {
                    savePath = path
                    saveBody = body
                    JSONObject().put("memory_id", "memory-one").put("saved", true)
                }
                "DELETE" -> {
                    deletePath = path
                    JSONObject().put("memory_id", "memory-one").put("deleted", true)
                }
                else -> error("Unexpected method")
            }
        }

        val saved = client.save("memory-one", "Enjoys astronomy")
        val deleted = client.delete("memory-one")

        assertEquals("/v1/lila/memories/memory-one", savePath)
        assertEquals("Enjoys astronomy", saveBody?.getString("content"))
        assertEquals("memory-one", saved.memoryId)
        assertEquals("Enjoys astronomy", saved.content)
        assertEquals("/v1/lila/memories/memory-one", deletePath)
        assertTrue(deleted)
    }

    @Test
    fun invalidContentIsRejectedBeforeCallingTransport() = runBlocking {
        var called = false
        val client = HttpLilaMemoryClient { _, _, _ ->
            called = true
            JSONObject()
        }

        val rejected = runCatching { client.save("memory-one", "   ") }.isFailure

        assertTrue(rejected)
        assertFalse(called)
    }

    @Test
    fun backfillStatusUsesAuthenticatedGetAndParsesOnlyProgressFields() = runBlocking {
        var observedMethod = ""
        var observedPath = ""
        var observedBody: JSONObject? = JSONObject().put("unexpected", true)
        val client = HttpLilaMemoryClient { method, path, body ->
            observedMethod = method
            observedPath = path
            observedBody = body
            JSONObject()
                .put("state", "running")
                .put("scanned_count", 32)
                .put("remaining_count", 68)
                .put("updated_at_epoch_millis", 1_700_000_000_000L)
        }

        val status = client.getBackfillStatus()

        assertEquals("GET", observedMethod)
        assertEquals("/v1/lila/memory/vector-backfill", observedPath)
        assertNull(observedBody)
        assertEquals(LilaMemoryBackfillState.RUNNING, status.state)
        assertEquals(32, status.scannedCount)
        assertEquals(68, status.remainingCount)
        assertEquals(1_700_000_000_000L, status.updatedAtEpochMillis)
    }

    @Test
    fun runBackfillSubmitsOneBoundedBatchAndParsesResult() = runBlocking {
        var observedMethod = ""
        var observedPath = ""
        var observedBatchSize = 0
        val client = HttpLilaMemoryClient { method, path, body ->
            observedMethod = method
            observedPath = path
            observedBatchSize = body?.getInt("batch_size") ?: 0
            JSONObject()
                .put(
                    "status",
                    JSONObject()
                        .put("state", "running")
                        .put("scanned_count", 16)
                        .put("remaining_count", 24)
                        .put("updated_at_epoch_millis", 1_700_000_000_000L)
                )
                .put(
                    "batch",
                    JSONObject()
                        .put("state", "progressed")
                        .put("scanned_count", 16)
                        .put("embedded_count", 14)
                        .put("skipped_count", 2)
                        .put("complete", false)
                )
        }

        val result = client.runBackfillBatch()

        assertEquals("POST", observedMethod)
        assertEquals("/v1/lila/memory/vector-backfill", observedPath)
        assertEquals(16, observedBatchSize)
        assertEquals(LilaMemoryBackfillState.RUNNING, result.status.state)
        assertEquals(LilaMemoryBackfillBatchState.PROGRESSED, result.batch.state)
        assertEquals(14, result.batch.embeddedCount)
        assertEquals(2, result.batch.skippedCount)
    }

    @Test
    fun malformedBackfillCountsAreRejectedBeforeUiCanDisplayThem() = runBlocking {
        val client = HttpLilaMemoryClient { _, _, _ ->
            JSONObject()
                .put("state", "running")
                .put("scanned_count", -1)
                .put("remaining_count", 10)
                .put("updated_at_epoch_millis", 1_700_000_000_000L)
        }

        val rejected = runCatching { client.getBackfillStatus() }.isFailure

        assertTrue(rejected)
    }

    @Test
    fun inconsistentBackfillBatchIsRejected() = runBlocking {
        val client = HttpLilaMemoryClient { _, _, _ ->
            JSONObject()
                .put(
                    "status",
                    JSONObject()
                        .put("state", "running")
                        .put("scanned_count", 16)
                        .put("remaining_count", 24)
                        .put("updated_at_epoch_millis", 1_700_000_000_000L)
                )
                .put(
                    "batch",
                    JSONObject()
                        .put("state", "progressed")
                        .put("scanned_count", 16)
                        .put("embedded_count", 13)
                        .put("skipped_count", 2)
                        .put("complete", false)
                )
        }

        val rejected = runCatching { client.runBackfillBatch() }.isFailure

        assertTrue(rejected)
    }

    @Test
    fun backfillBatchSizeIsBoundedBeforeCallingTransport() = runBlocking {
        var called = false
        val client = HttpLilaMemoryClient { _, _, _ ->
            called = true
            JSONObject()
        }

        val rejected = runCatching { client.runBackfillBatch(batchSize = 17) }.isFailure

        assertTrue(rejected)
        assertFalse(called)
    }

    @Test
    fun deletePreservesFalseWhenMemoryIsAlreadyAbsentOrNotOwned() = runBlocking {
        val client = HttpLilaMemoryClient { method, _, _ ->
            assertEquals("DELETE", method)
            JSONObject().put("memory_id", "memory-one").put("deleted", false)
        }

        assertFalse(client.delete("memory-one"))
    }

}
