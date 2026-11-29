package com.pitgpt.galaxy.ui

import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.pitgpt.galaxy.core.model.LilaIdentitySnapshot
import com.pitgpt.galaxy.core.repository.LilaIdentityRepository
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class LilaIdentityScreenTest {
    @get:Rule
    val composeRule = createComposeRule()

    private val identity = LilaIdentitySnapshot(
        agentId = LilaIdentitySnapshot.PRIMARY_AGENT_ID,
        schemaVersion = LilaIdentitySnapshot.SUPPORTED_SCHEMA_VERSION,
        displayName = "Лила",
        persona = "Лила сохраняет одну идентичность при переключении моделей и клиентов.",
        communicationPrinciples = listOf("Отвечать ясно.", "Проверять факты."),
        safetyBoundaries = listOf("Не раскрывать секреты.", "Не обходить серверную политику."),
        visualReferenceId = null,
        voiceReferenceId = null,
        identityRevision = "a".repeat(64)
    )

    @Test
    fun rendersTheCanonicalCoreIdentityAndRevision() {
        val repository = object : LilaIdentityRepository {
            override suspend fun getPrimaryIdentity() = identity
        }

        composeRule.setContent {
            LilaIdentityScreen(repository = repository, onBack = {})
        }

        composeRule.waitUntil(5_000) {
            composeRule.onAllNodesWithTag("lila-identity-name").fetchSemanticsNodes().isNotEmpty()
        }

        composeRule.onNodeWithTag("lila-identity-name").assertTextEquals("Лила")
        composeRule.onNodeWithTag("lila-identity-revision").assertTextEquals("Ревизия: aaaaaaaaaaaa…")
        composeRule.onNodeWithText("ПРИНЦИПЫ ОБЩЕНИЯ").assertIsDisplayed()
        composeRule.onNodeWithText("•  Отвечать ясно.").assertIsDisplayed()
        composeRule.onNodeWithText("ГРАНИЦЫ БЕЗОПАСНОСТИ").assertIsDisplayed()
        composeRule.onNodeWithText("•  Не раскрывать секреты.").assertIsDisplayed()
    }

    @Test
    fun failedReadShowsNoFallbackAndCanBeRetried() {
        var attempts = 0
        val repository = object : LilaIdentityRepository {
            override suspend fun getPrimaryIdentity(): LilaIdentitySnapshot {
                attempts += 1
                if (attempts == 1) throw IllegalStateException("provider-secret-diagnostic")
                return identity
            }
        }

        composeRule.setContent {
            LilaIdentityScreen(repository = repository, onBack = {})
        }

        composeRule.waitUntil(5_000) {
            composeRule.onAllNodesWithTag("lila-identity-retry").fetchSemanticsNodes().isNotEmpty()
        }

        composeRule.onNodeWithTag("lila-identity-error").assertIsDisplayed()
        assertTrue(
            composeRule.onAllNodesWithText("provider-secret-diagnostic").fetchSemanticsNodes().isEmpty()
        )
        assertTrue(
            composeRule.onAllNodesWithTag("lila-identity-name").fetchSemanticsNodes().isEmpty()
        )

        composeRule.onNodeWithTag("lila-identity-retry").performClick()

        composeRule.waitUntil(5_000) {
            composeRule.onAllNodesWithTag("lila-identity-name").fetchSemanticsNodes().isNotEmpty()
        }

        composeRule.onNodeWithTag("lila-identity-name").assertTextEquals("Лила")
        assertEquals(2, attempts)
    }
}
