package com.pitgpt.galaxy.ui

import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.pitgpt.galaxy.data.remote.HttpLilaMemoryClient
import java.util.Collections
import java.util.concurrent.atomic.AtomicReference
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class LilaMemorySettingsScreenInstrumentedTest {
    @get:Rule
    val composeRule = createComposeRule()

    @Test
    fun openingMemorySettingsReadsStatusButNeverStartsBackfill() {
        val requests = Collections.synchronizedList(mutableListOf<RecordedRequest>())
        val client = HttpLilaMemoryClient { method, path, body ->
            requests += RecordedRequest(method, path, body?.optInt("batch_size"))
            when {
                method == "GET" && path.startsWith(MEMORIES_SEARCH_PATH) ->
                    JSONObject().put("memories", JSONArray())
                method == "GET" && path == BACKFILL_PATH ->
                    status("not_started", scanned = 0, remaining = 12, updatedAt = 0L)
                else -> throw AssertionError("Unexpected memory request: $method $path")
            }
        }

        composeRule.setContent {
            LilaMemorySettingsScreen(client = client, onBack = {})
        }

        composeRule.waitUntil(5_000) {
            composeRule.onAllNodesWithText("ЕЩЁ НЕ ЗАПУЩЕНО")
                .fetchSemanticsNodes().isNotEmpty()
        }

        composeRule.onNodeWithText("ИНДЕКСАЦИЯ ВЕКТОРОВ").assertIsDisplayed()
        composeRule.onNodeWithText("ОБРАБОТАТЬ ПАКЕТ").assertIsEnabled()
        composeRule.runOnIdle {
            assertEquals(1, requests.count { it.method == "GET" && it.path == BACKFILL_PATH })
            assertTrue(requests.none { it.method == "POST" })
        }
    }

    @Test
    fun explicitBatchSurvivesScreenRecreationWithoutAnAutomaticSecondBatch() {
        val requests = Collections.synchronizedList(mutableListOf<RecordedRequest>())
        val persistedStatus = AtomicReference(
            status("running", scanned = 0, remaining = 20, updatedAt = 1_700_000_000_000L)
        )
        val client = HttpLilaMemoryClient { method, path, body ->
            requests += RecordedRequest(method, path, body?.optInt("batch_size"))
            when {
                method == "GET" && path.startsWith(MEMORIES_SEARCH_PATH) ->
                    JSONObject().put("memories", JSONArray())
                method == "GET" && path == BACKFILL_PATH ->
                    JSONObject(persistedStatus.get().toString())
                method == "POST" && path == BACKFILL_PATH -> {
                    assertEquals(16, body?.optInt("batch_size"))
                    val updated = status(
                        "running",
                        scanned = 16,
                        remaining = 4,
                        updatedAt = 1_700_000_100_000L
                    )
                    persistedStatus.set(updated)
                    JSONObject()
                        .put("status", JSONObject(updated.toString()))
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
                else -> throw AssertionError("Unexpected memory request: $method $path")
            }
        }
        val visible = mutableStateOf(true)

        composeRule.setContent {
            if (visible.value) {
                LilaMemorySettingsScreen(client = client, onBack = {})
            }
        }
        try {
            composeRule.waitUntil(5_000) {
                composeRule.onAllNodesWithText("МОЖНО ПРОДОЛЖИТЬ")
                    .fetchSemanticsNodes().isNotEmpty()
            }
            composeRule.onNodeWithText("ОБРАБОТАТЬ ПАКЕТ").performClick()

            composeRule.waitUntil(5_000) {
                composeRule.onAllNodesWithText(
                    "Пакет обработан: проверено 16, создано embeddings 14, пропущено 2."
                ).fetchSemanticsNodes().isNotEmpty()
            }
            composeRule.onNodeWithText("Обработано: 16 · Осталось: 4").assertIsDisplayed()

            composeRule.runOnIdle { visible.value = false }
            composeRule.waitForIdle()
            composeRule.runOnIdle { visible.value = true }

            composeRule.waitUntil(5_000) {
                composeRule.onAllNodesWithText("Обработано: 16 · Осталось: 4")
                    .fetchSemanticsNodes().isNotEmpty()
            }

            composeRule.runOnIdle {
                assertEquals(1, requests.count { it.method == "POST" && it.path == BACKFILL_PATH })
                assertEquals(2, requests.count { it.method == "GET" && it.path == BACKFILL_PATH })
                assertTrue(
                    requests.filter { it.method == "POST" }
                        .all { it.batchSize == 16 }
                )
            }
        } finally {
            // Exercise the same safe unmount path used by the live Core E2E.
            composeRule.runOnIdle { visible.value = false }
            composeRule.waitForIdle()
        }
    }

    @Test
    fun busyAndCompleteStatesDisableBatchExecution() {
        val requests = Collections.synchronizedList(mutableListOf<RecordedRequest>())
        val currentStatus = AtomicReference(
            status("busy", scanned = 16, remaining = 4, updatedAt = 1_700_000_000_000L)
        )
        val client = HttpLilaMemoryClient { method, path, body ->
            requests += RecordedRequest(method, path, body?.optInt("batch_size"))
            when {
                method == "GET" && path.startsWith(MEMORIES_SEARCH_PATH) ->
                    JSONObject().put("memories", JSONArray())
                method == "GET" && path == BACKFILL_PATH ->
                    JSONObject(currentStatus.get().toString())
                else -> throw AssertionError("Unexpected memory request: $method $path")
            }
        }

        composeRule.setContent {
            LilaMemorySettingsScreen(client = client, onBack = {})
        }

        composeRule.waitUntil(5_000) {
            composeRule.onAllNodesWithText("СЕЙЧАС ВЫПОЛНЯЕТСЯ")
                .fetchSemanticsNodes().isNotEmpty()
        }
        composeRule.onNodeWithText("ОБРАБОТАТЬ ПАКЕТ").assertIsNotEnabled()

        currentStatus.set(
            status("complete", scanned = 20, remaining = 0, updatedAt = 1_700_000_200_000L)
        )
        composeRule.onNodeWithText("ОБНОВИТЬ").performClick()

        composeRule.waitUntil(5_000) {
            composeRule.onAllNodesWithText("ИНДЕКСАЦИЯ ЗАВЕРШЕНА")
                .fetchSemanticsNodes().isNotEmpty()
        }
        composeRule.onNodeWithText("ОБРАБОТАТЬ ПАКЕТ").assertIsNotEnabled()
        composeRule.runOnIdle {
            assertEquals(0, requests.count { it.method == "POST" })
        }
    }

    private fun status(
        state: String,
        scanned: Int,
        remaining: Int,
        updatedAt: Long
    ) = JSONObject()
        .put("state", state)
        .put("scanned_count", scanned)
        .put("remaining_count", remaining)
        .put("updated_at_epoch_millis", updatedAt)

    private data class RecordedRequest(
        val method: String,
        val path: String,
        val batchSize: Int?
    )

    private companion object {
        const val BACKFILL_PATH = "/v1/lila/memory/vector-backfill"
        const val MEMORIES_SEARCH_PATH = "/v1/lila/memories/search"
    }
}
