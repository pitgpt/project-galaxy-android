package com.pitgpt.galaxy.data.remote

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.io.OutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
class HttpLilaTurnProviderTest {
    private val idempotencyKey = "00000000-0000-4000-8000-000000000201"
    private val identityRevision = "676c3496851d40a5ca738ef96874f62b288e24e2a3a9fe56f99f95c3e319429d"

    @Test
    fun cancellationDisconnectsAnInFlightTurnConnection() = runBlocking {
        val connection = BlockingHttpURLConnection(
            URL("https://api.example.test/v1/lila/turns")
        )
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "supabase-access-token" },
            connectionFactory = { connection }
        )

        val request = launch {
            provider.sendTurn("conversation-1", "Привет", idempotencyKey)
        }
        assertTrue(
            withContext(Dispatchers.IO) {
                connection.responseCodeStarted.await(2, TimeUnit.SECONDS)
            }
        )

        withTimeout(2_000) { request.cancelAndJoin() }

        assertTrue(connection.disconnected)
    }

    @Test
    fun postsAuthenticatedTurnAndReturnsProviderIdentity() = runBlocking {
        val connection = FakeConnection(
            URL("https://api.example.test/v1/lila/turns"),
            200,
            JSONObject()
                .put("conversation_id", "conversation-1")
                .put("text", "Привет! Я Лила.")
                .put("agent_id", "lila.primary")
                .put("identity_revision", identityRevision)
                .put("identity_provenance", "canonical")
                .put("provider_id", "backup-provider")
                .put("model_id", "backup-model")
                .put("fallback_used", true)
                .put("fallback_from_provider_id", "primary-provider")
                .put("fallback_from_model_id", "primary-model")
                .put("fallback_reason", "primary_connection_unavailable")
                .toString()
        )
        val provider = HttpLilaTurnProvider(
            baseUrl = "https://api.example.test",
            accessTokenProvider = GalaxyAccessTokenProvider { "test-access-token" },
            connectionFactory = { connection }
        )

        val result = provider.sendTurn("conversation-1", "Привет", idempotencyKey)

        assertEquals("conversation-1", result.conversationId)
        assertEquals("Привет! Я Лила.", result.text)
        assertEquals("lila.primary", result.agentId)
        assertEquals(identityRevision, result.identityRevision)
        assertEquals(LilaIdentityProvenance.CANONICAL, result.identityProvenance)
        assertEquals("backup-provider", result.providerId)
        assertEquals("backup-model", result.modelId)
        assertEquals("backup-provider · backup-model", result.displayModel)
        assertTrue(result.fallbackUsed)
        assertEquals("primary-provider", result.fallbackFromProviderId)
        assertEquals("primary-model", result.fallbackFromModelId)
        assertEquals("primary_connection_unavailable", result.fallbackReason)
        assertEquals("Bearer test-access-token", connection.requestHeaders["Authorization"])
        assertEquals(idempotencyKey, connection.requestHeaders["Idempotency-Key"])
        assertEquals("application/json; charset=utf-8", connection.requestHeaders["Content-Type"])
        assertFalse(connection.instanceFollowRedirects)
        assertTrue(connection.disconnected)

        val request = JSONObject(String(connection.requestBody.toByteArray(), Charsets.UTF_8))
        assertEquals("conversation-1", request.getString("conversation_id"))
        assertEquals("Привет", request.getString("message"))
        assertFalse(request.has("principal_id"))
    }


    @Test
    fun acceptsExplicitLegacyUnattributedCachedTurnWithoutInventingIdentity() = runBlocking {
        val connection = FakeConnection(
            URL("https://api.example.test/v1/lila/turns"),
            200,
            JSONObject()
                .put("conversation_id", "conversation-1")
                .put("text", "Сохранённый ответ до канонической идентичности")
                .put("identity_provenance", "legacy_unattributed")
                .toString()
        )
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "test-access-token" },
            connectionFactory = { connection }
        )

        val result = provider.sendTurn("conversation-1", "Привет", idempotencyKey)

        assertEquals(null, result.agentId)
        assertEquals(null, result.identityRevision)
        assertEquals(LilaIdentityProvenance.LEGACY_UNATTRIBUTED, result.identityProvenance)
        assertTrue(connection.disconnected)
    }

    @Test
    fun reconcilesLegacyCompletedTurnStatusWithoutInventingIdentity() = runBlocking {
        val conversationId = "00000000-0000-4000-8000-000000000304"
        val connection = FakeConnection(
            URL("https://api.example.test/v1/lila/conversations/$conversationId/turns/$idempotencyKey"),
            200,
            JSONObject()
                .put("conversation_id", conversationId)
                .put("status", "completed")
                .put(
                    "response",
                    JSONObject()
                        .put("conversation_id", conversationId)
                        .put("text", "Сохранённый старый ответ")
                        .put("identity_provenance", "legacy_unattributed")
                )
                .toString()
        )
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "test-access-token" },
            connectionFactory = { connection }
        )

        val reconciliation = provider.getTurnStatus(conversationId, idempotencyKey)

        assertEquals(LilaTurnStatus.COMPLETED, reconciliation?.status)
        assertEquals(null, reconciliation?.result?.agentId)
        assertEquals(null, reconciliation?.result?.identityRevision)
        assertEquals(
            LilaIdentityProvenance.LEGACY_UNATTRIBUTED,
            reconciliation?.result?.identityProvenance
        )
        assertEquals("GET", connection.requestMethod)
        assertTrue(connection.disconnected)
    }


    @Test
    fun rejectsTurnResponseWithMissingOrInvalidCanonicalIdentityMetadata() = runBlocking {
        val invalidPayloads = listOf(
            JSONObject()
                .put("conversation_id", "conversation-1")
                .put("text", "Ответ без идентичности"),
            JSONObject()
                .put("conversation_id", "conversation-1")
                .put("text", "Ответ с чужой идентичностью")
                .put("agent_id", "another.agent")
                .put("identity_revision", identityRevision),
            JSONObject()
                .put("conversation_id", "conversation-1")
                .put("text", "Ответ с некорректной revision")
                .put("agent_id", "lila.primary")
                .put("identity_revision", "not-a-sha256-digest"),
            JSONObject()
                .put("conversation_id", "conversation-1")
                .put("text", "Legacy marker cannot claim a current identity")
                .put("identity_provenance", "legacy_unattributed")
                .put("agent_id", "lila.primary")
                .put("identity_revision", identityRevision),
            JSONObject()
                .put("conversation_id", "conversation-1")
                .put("text", "Unknown identity provenance")
                .put("identity_provenance", "unverified"),
        )

        invalidPayloads.forEach { payload ->
            val turn = FakeConnection(
                URL("https://api.example.test/v1/lila/turns"),
                200,
                payload.toString()
            )
            val status = FakeConnection(
                URL("https://api.example.test/v1/lila/conversations/conversation-1/turns/$idempotencyKey"),
                200,
                JSONObject()
                    .put("conversation_id", "conversation-1")
                    .put("status", "completed")
                    .put(
                        "response",
                        JSONObject()
                            .put("conversation_id", "conversation-1")
                            .put("text", "Сохранённый ответ без проверенной идентичности")
                    )
                    .toString()
            )
            val provider = HttpLilaTurnProvider(
                "https://api.example.test",
                GalaxyAccessTokenProvider { "test-access-token" },
                connectionFactory = { url -> if (url.path.endsWith("/$idempotencyKey")) status else turn }
            )

            val error = expectApiError {
                provider.sendTurn("conversation-1", "Привет", idempotencyKey)
            }

            assertTrue(error.message.orEmpty().contains("идентичность"))
            assertTrue(turn.disconnected)
            assertTrue(status.disconnected)
        }
    }

    @Test
    fun refusesToSendWhenNoAuthenticatedTokenExists() = runBlocking {
        var opened = false
        val provider = HttpLilaTurnProvider(
            baseUrl = "https://api.example.test",
            accessTokenProvider = null,
            connectionFactory = {
                opened = true
                FakeConnection(it, 200, "{}")
            }
        )

        val error = expectApiError { provider.sendTurn("conversation-1", "hello", idempotencyKey) }

        assertEquals(401, error.httpStatus)
        assertFalse(opened)
    }

    @Test
    fun mapsProviderUnavailableWithoutExposingResponseBody() = runBlocking {
        val connection = FakeConnection(
            URL("https://api.example.test/v1/lila/turns"),
            503,
            "provider-secret-and-internal-diagnostics"
        )
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "test-access-token" },
            connectionFactory = { connection }
        )

        val error = expectApiError { provider.sendTurn("conversation-1", "hello", idempotencyKey) }

        assertEquals(503, error.httpStatus)
        assertFalse(error.message.orEmpty().contains("provider-secret"))
        assertFalse(error.message.orEmpty().contains("test-access-token"))
        assertTrue(connection.disconnected)
    }

    @Test
    fun rejectsMismatchedConversationAndOversizedResponses() = runBlocking {
        val mismatch = FakeConnection(
            URL("https://api.example.test/v1/lila/turns"),
            200,
            JSONObject().put("conversation_id", "other").put("text", "answer").toString()
        )
        val mismatchProvider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "test-access-token" },
            connectionFactory = { mismatch }
        )
        val mismatchError = expectApiError {
            mismatchProvider.sendTurn("conversation-1", "hello", idempotencyKey)
        }
        assertTrue(mismatchError.message.orEmpty().contains("другого диалога"))
        assertTrue(mismatch.disconnected)

        val oversized = FakeConnection(
            URL("https://api.example.test/v1/lila/turns"),
            200,
            "x".repeat(128 * 1024 + 1)
        )
        val oversizedProvider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "test-access-token" },
            connectionFactory = { oversized }
        )
        val oversizedError = expectApiError {
            oversizedProvider.sendTurn("conversation-1", "hello", idempotencyKey)
        }
        assertTrue(oversizedError.message.orEmpty().contains("допустимый размер"))
        assertTrue(oversized.disconnected)
    }

    @Test
    fun reconcilesRateLimitedReplayToItsPreviouslyCommittedResponse() = runBlocking {
        val turn = FakeConnection(
            URL("https://api.example.test/v1/lila/turns"),
            429,
            """{"detail":"Lila turn rate limit exceeded"}"""
        )
        val status = FakeConnection(
            URL("https://api.example.test/v1/lila/conversations/conversation-1/turns/$idempotencyKey"),
            200,
            JSONObject()
                .put("conversation_id", "conversation-1")
                .put("status", "completed")
                .put(
                    "response",
                    JSONObject()
                        .put("conversation_id", "conversation-1")
                        .put("text", "Ответ уже сохранён")
                        .put("agent_id", "lila.primary")
                        .put("identity_revision", identityRevision)
                        .put("provider_id", "cloud-primary")
                        .put("model_id", "model-a")
                )
                .toString()
        )
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "supabase-access-token" },
            connectionFactory = { url ->
                if (url.path.endsWith("/$idempotencyKey")) status else turn
            }
        )

        val result = provider.sendTurn("conversation-1", "Привет", idempotencyKey)

        assertEquals("Ответ уже сохранён", result.text)
        assertEquals("lila.primary", result.agentId)
        assertEquals(identityRevision, result.identityRevision)
        assertEquals("cloud-primary", result.providerId)
        assertEquals("model-a", result.modelId)
        assertEquals("POST", turn.requestMethod)
        assertEquals("GET", status.requestMethod)
        assertEquals(idempotencyKey, turn.requestHeaders["Idempotency-Key"])
        assertTrue(turn.disconnected)
        assertTrue(status.disconnected)
    }

    @Test
    fun preservesRateLimitWhenIdempotencyStatusDoesNotExist() = runBlocking {
        val turn = FakeConnection(
            URL("https://api.example.test/v1/lila/turns"),
            429,
            """{"detail":"Lila turn rate limit exceeded"}"""
        )
        val status = FakeConnection(
            URL("https://api.example.test/v1/lila/conversations/conversation-1/turns/$idempotencyKey"),
            404,
            """{"detail":"Not found"}"""
        )
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "supabase-access-token" },
            connectionFactory = { url ->
                if (url.path.endsWith("/$idempotencyKey")) status else turn
            }
        )

        val error = expectApiError {
            provider.sendTurn("conversation-1", "Привет", idempotencyKey)
        }

        assertEquals(429, error.httpStatus)
        assertTrue(error.message.orEmpty().contains("лимит", ignoreCase = true))
        assertEquals("POST", turn.requestMethod)
        assertEquals("GET", status.requestMethod)
        assertTrue(turn.disconnected)
        assertTrue(status.disconnected)
    }

    @Test
    fun readsCompletedTurnStatusWithoutPostingAnotherGeneration() = runBlocking {
        val status = FakeConnection(
            URL("https://api.example.test/v1/lila/conversations/00000000-0000-4000-8000-000000000501/turns/$idempotencyKey"),
            200,
            JSONObject()
                .put("conversation_id", "00000000-0000-4000-8000-000000000501")
                .put("status", "completed")
                .put(
                    "response",
                    JSONObject()
                        .put("conversation_id", "00000000-0000-4000-8000-000000000501")
                        .put("text", "Ответ восстановлен")
                        .put("agent_id", "lila.primary")
                        .put("identity_revision", identityRevision)
                        .put("provider_id", "cloud-primary")
                        .put("model_id", "model-a")
                )
                .toString()
        )
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "test-access-token" },
            connectionFactory = { status }
        )

        val result = provider.getTurnStatus("00000000-0000-4000-8000-000000000501", idempotencyKey)

        assertEquals(LilaTurnStatus.COMPLETED, result?.status)
        assertEquals("Ответ восстановлен", result?.result?.text)
        assertEquals("lila.primary", result?.result?.agentId)
        assertEquals(identityRevision, result?.result?.identityRevision)
        assertEquals("cloud-primary", result?.result?.providerId)
        assertEquals("GET", status.requestMethod)
        assertTrue(status.requestBody.size() == 0)
        assertEquals("Bearer test-access-token", status.requestHeaders["Authorization"])
        assertTrue(status.disconnected)
    }

    @Test
    fun pendingAndNotFoundTurnStatusesDoNotStartGeneration() = runBlocking {
        val pending = FakeConnection(
            URL("https://api.example.test/v1/lila/conversations/00000000-0000-4000-8000-000000000501/turns/$idempotencyKey"),
            200,
            JSONObject()
                .put("conversation_id", "00000000-0000-4000-8000-000000000501")
                .put("status", "pending")
                .put("response", JSONObject.NULL)
                .toString()
        )
        val pendingProvider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "test-access-token" },
            connectionFactory = { pending }
        )
        assertEquals(
            LilaTurnStatus.PENDING,
            pendingProvider.getTurnStatus("00000000-0000-4000-8000-000000000501", idempotencyKey)?.status
        )
        assertEquals("GET", pending.requestMethod)
        assertTrue(pending.requestBody.size() == 0)

        val unknown = FakeConnection(
            URL("https://api.example.test/v1/lila/conversations/00000000-0000-4000-8000-000000000501/turns/$idempotencyKey"),
            200,
            JSONObject()
                .put("conversation_id", "00000000-0000-4000-8000-000000000501")
                .put("status", "outcome_unknown")
                .put("response", JSONObject.NULL)
                .toString()
        )
        val unknownProvider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "test-access-token" },
            connectionFactory = { unknown }
        )
        assertEquals(
            LilaTurnStatus.OUTCOME_UNKNOWN,
            unknownProvider.getTurnStatus("00000000-0000-4000-8000-000000000501", idempotencyKey)?.status
        )
        assertEquals("GET", unknown.requestMethod)
        assertTrue(unknown.requestBody.size() == 0)

        val notFound = FakeConnection(
            URL("https://api.example.test/v1/lila/conversations/00000000-0000-4000-8000-000000000501/turns/$idempotencyKey"),
            404,
            "not found"
        )
        val notFoundProvider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "test-access-token" },
            connectionFactory = { notFound }
        )
        assertEquals(
            LilaTurnStatus.NOT_FOUND,
            notFoundProvider.getTurnStatus("00000000-0000-4000-8000-000000000501", idempotencyKey)?.status
        )
        assertEquals("GET", notFound.requestMethod)
        assertTrue(notFound.requestBody.size() == 0)
    }

    @Test
    fun conversationIdentityIsStableAcrossClientsAndSeparatedByOwnerAndCharacter() {
        val first = stableLilaConversationId("owner-partition-a", "galaxy.default")

        assertEquals(first, stableLilaConversationId("owner-partition-a", "galaxy.default"))
        assertNotEquals(first, stableLilaConversationId("owner-partition-b", "galaxy.default"))
        assertNotEquals(first, stableLilaConversationId("owner-partition-a", "another-character"))
        assertEquals(first, UUID.fromString(first).toString())
    }

    @Test
    fun loadsAuthenticatedHistoryPagesInChronologicalOrder() = runBlocking {
        val conversationId = "00000000-0000-4000-8000-000000000301"
        val responses = listOf(
            JSONObject()
                .put("conversation_id", conversationId)
                .put(
                    "messages",
                    JSONArray()
                        .put(JSONObject().put("sequence", 3).put("role", "user")
                            .put("content", "third").put("created_at_epoch_millis", 3000))
                        .put(JSONObject().put("sequence", 4).put("role", "assistant")
                            .put("content", "fourth").put("created_at_epoch_millis", 4000)
                                .put("identity_revision", identityRevision)
                            .put("provider_id", "backup-provider").put("model_id", "backup-model")
                            .put("fallback_used", true)
                            .put("fallback_from_provider_id", "primary-provider")
                            .put("fallback_from_model_id", "primary-model")
                            .put("fallback_reason", "primary_provider_unavailable"))
                )
                .put("next_before_sequence", 3)
                .toString(),
            JSONObject()
                .put("conversation_id", conversationId)
                .put(
                    "messages",
                    JSONArray()
                        .put(JSONObject().put("sequence", 1).put("role", "user")
                            .put("content", "first").put("created_at_epoch_millis", 1000))
                        .put(JSONObject().put("sequence", 2).put("role", "assistant")
                            .put("content", "second").put("created_at_epoch_millis", 2000))
                )
                .put("next_before_sequence", JSONObject.NULL)
                .toString()
        )
        val connections = mutableListOf<FakeConnection>()
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "test-access-token" },
            connectionFactory = { url ->
                FakeConnection(url, 200, responses[connections.size]).also(connections::add)
            }
        )

        val history = provider.loadAllHistory(conversationId)

        assertEquals(listOf("first", "second", "third", "fourth"), history.map { it.content })
        assertEquals(listOf(1L, 2L, 3L, 4L), history.map { it.sequence })
        assertEquals("backup-provider", history.last().providerId)
        assertEquals("backup-model", history.last().modelId)
        assertEquals("backup-provider · backup-model", history.last().displayModelLabel)
        assertTrue(history.last().fallbackUsed)
        assertEquals("primary-provider", history.last().fallbackFromProviderId)
        assertEquals("primary-model", history.last().fallbackFromModelId)
        assertEquals("primary_provider_unavailable", history.last().fallbackReason)
        assertEquals(identityRevision, history.last().identityRevision)
        assertEquals(2, connections.size)
        assertEquals("GET", connections[0].requestMethod)
        assertEquals("Bearer test-access-token", connections[0].requestHeaders["Authorization"])
        assertTrue(connections[0].url.query.orEmpty().contains("limit=20"))
        assertTrue(connections[1].url.query.orEmpty().contains("before_sequence=3"))
        assertTrue(connections.all { it.disconnected })
    }

    @Test
    fun historyRejectsIdentityRevisionOnUserMessagesAndMalformedAssistantDigests() = runBlocking {
        val conversationId = "00000000-0000-4000-8000-000000000303"
        val invalidMessages = listOf(
            JSONObject()
                .put("sequence", 1)
                .put("role", "user")
                .put("content", "user text")
                .put("created_at_epoch_millis", 1_000)
                .put("identity_revision", identityRevision),
            JSONObject()
                .put("sequence", 1)
                .put("role", "assistant")
                .put("content", "assistant text")
                .put("created_at_epoch_millis", 1_000)
                .put("identity_revision", "not-a-sha256-digest")
        )

        invalidMessages.forEach { message ->
            val response = JSONObject()
                .put("conversation_id", conversationId)
                .put("messages", JSONArray().put(message))
                .put("next_before_sequence", JSONObject.NULL)
                .toString()
            val provider = HttpLilaTurnProvider(
                "https://api.example.test",
                GalaxyAccessTokenProvider { "test-access-token" },
                connectionFactory = { FakeConnection(it, 200, response) }
            )

            val error = expectApiError { provider.loadAllHistory(conversationId) }
            assertTrue(error.message.orEmpty().contains("revision"))
        }
    }

    @Test
    fun historyRequiresAnAuthenticatedTokenBeforeOpeningConnection() = runBlocking {
        var opened = false
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            accessTokenProvider = null,
            connectionFactory = {
                opened = true
                FakeConnection(it, 200, "{}")
            }
        )

        val error = expectApiError { provider.loadAllHistory("00000000-0000-4000-8000-000000000302") }

        assertEquals(401, error.httpStatus)
        assertFalse(opened)
    }

    @Test
    fun rejectsRemoteCleartextAndMarksPlaceholderEndpointUnconfigured() = runBlocking {
        val insecure = HttpLilaTurnProvider(
            "http://api.example.test",
            GalaxyAccessTokenProvider { "token" }
        )
        assertFalse(insecure.isConfigured)
        val insecureError = expectApiError { insecure.sendTurn("conversation-1", "hello", idempotencyKey) }
        assertFalse(insecureError.message.orEmpty().contains("token"))

        val placeholder = HttpLilaTurnProvider(
            "https://api.galaxy.invalid",
            GalaxyAccessTokenProvider { "token" }
        )
        assertFalse(placeholder.isConfigured)

        val malformed = HttpLilaTurnProvider(
            "not-a-url",
            GalaxyAccessTokenProvider { "token" }
        )
        assertFalse(malformed.isConfigured)
        val malformedError = expectApiError { malformed.sendTurn("conversation-1", "hello", idempotencyKey) }
        assertTrue(malformedError.message.orEmpty().contains("host"))
    }

    @Test
    fun explainsWhenProviderConnectionFailedBeforeRequestWasSent() = runBlocking {
        val connection = FakeConnection(
            URL("https://api.example.test/v1/lila/turns"),
            503,
            """{"detail":"provider-secret private-provider-detail"}""",
            mapOf("X-Lila-Retry-Safe" to "true")
        )
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "supabase-access-token" },
            connectionFactory = { connection }
        )

        val error = expectApiError {
            provider.sendTurn("conversation-1", "Привет", idempotencyKey)
        }

        assertEquals(503, error.httpStatus)
        assertTrue(error.message.orEmpty().contains("повтор безопасен", ignoreCase = true))
        assertFalse(error.message.orEmpty().contains("provider-secret"))
        assertFalse(error.message.orEmpty().contains("private-provider-detail"))
        assertTrue(connection.disconnected)
    }

    @Test
    fun warnsWhenProviderMayHaveReceivedTurnWithoutConfirmedResponse() = runBlocking {
        val connection = FakeConnection(
            URL("https://api.example.test/v1/lila/turns"),
            503,
            """{"detail":"provider-secret private diagnostic"}""",
            mapOf("X-Lila-Outcome-Unknown" to "true")
        )
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "supabase-access-token" },
            connectionFactory = { connection }
        )

        val error = expectApiError {
            provider.sendTurn("conversation-1", "Привет", idempotencyKey)
        }

        assertEquals(503, error.httpStatus)
        assertTrue(error.message.orEmpty().contains("могла получить", ignoreCase = true))
        assertTrue(error.message.orEmpty().contains("не отправляй", ignoreCase = true))
        assertFalse(error.message.orEmpty().contains("provider-secret"))
        assertFalse(error.message.orEmpty().contains("private diagnostic"))
        assertFalse(error.message.orEmpty().contains("supabase-access-token"))
        assertTrue(connection.disconnected)
    }

    private suspend fun expectApiError(block: suspend () -> Unit): GalaxyApiException {
        try {
            block()
        } catch (error: GalaxyApiException) {
            return error
        }
        throw AssertionError("Expected GalaxyApiException")
    }

    private class FakeConnection(
        url: URL,
        private val status: Int,
        private val response: String,
        private val responseHeaders: Map<String, String> = emptyMap()
    ) : HttpURLConnection(url) {
        val requestBody = ByteArrayOutputStream()
        val requestHeaders = mutableMapOf<String, String>()
        var disconnected = false

        override fun connect() = Unit

        override fun disconnect() {
            disconnected = true
        }

        override fun usingProxy(): Boolean = false

        override fun getOutputStream(): OutputStream = requestBody

        override fun getInputStream(): InputStream =
            ByteArrayInputStream(response.toByteArray(Charsets.UTF_8))

        override fun getResponseCode(): Int = status

        override fun getHeaderField(name: String): String? = responseHeaders[name]

        override fun setRequestProperty(key: String, value: String) {
            requestHeaders[key] = value
        }
    }

    @Test
    fun recoversCommittedTurnFromStatusAfterTheOriginalResponseIsLost() = runBlocking {
        val turn = FakeConnection(
            URL("https://api.example.test/v1/lila/turns"),
            503,
            """{"detail":"provider outcome unknown"}""",
            mapOf("X-Lila-Outcome-Unknown" to "true")
        )
        val status = FakeConnection(
            URL("https://api.example.test/v1/lila/conversations/conversation-1/turns/$idempotencyKey"),
            200,
            JSONObject()
                .put("conversation_id", "conversation-1")
                .put("status", "completed")
                .put(
                    "response",
                    JSONObject()
                        .put("conversation_id", "conversation-1")
                        .put("text", "Ответ уже сохранён")
                        .put("agent_id", "lila.primary")
                        .put("identity_revision", identityRevision)
                        .put("provider_id", "cloud-primary")
                        .put("model_id", "model-a")
                )
                .toString()
        )
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "supabase-access-token" },
            connectionFactory = { url ->
                if (url.path.endsWith("/$idempotencyKey")) status else turn
            }
        )

        val result = provider.sendTurn("conversation-1", "Привет", idempotencyKey)

        assertEquals("Ответ уже сохранён", result.text)
        assertEquals("lila.primary", result.agentId)
        assertEquals(identityRevision, result.identityRevision)
        assertEquals("cloud-primary", result.providerId)
        assertEquals("model-a", result.modelId)
        assertEquals("POST", turn.requestMethod)
        assertEquals("GET", status.requestMethod)
        assertEquals("Bearer supabase-access-token", status.requestHeaders["Authorization"])
        assertTrue(turn.disconnected)
        assertTrue(status.disconnected)
    }

    @Test
    fun keepsAmbiguousWarningWhenTurnStatusIsStillPending() = runBlocking {
        val turn = FakeConnection(
            URL("https://api.example.test/v1/lila/turns"),
            503,
            """{"detail":"provider outcome unknown"}""",
            mapOf("X-Lila-Outcome-Unknown" to "true")
        )
        val status = FakeConnection(
            URL("https://api.example.test/v1/lila/conversations/conversation-1/turns/$idempotencyKey"),
            200,
            JSONObject()
                .put("conversation_id", "conversation-1")
                .put("status", "pending")
                .put("response", JSONObject.NULL)
                .toString()
        )
        val provider = HttpLilaTurnProvider(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "supabase-access-token" },
            connectionFactory = { url ->
                if (url.path.endsWith("/$idempotencyKey")) status else turn
            }
        )

        val error = expectApiError {
            provider.sendTurn("conversation-1", "Привет", idempotencyKey)
        }

        assertEquals(503, error.httpStatus)
        assertTrue(error.message.orEmpty().contains("могла получить", ignoreCase = true))
        assertTrue(error.message.orEmpty().contains("не отправляй", ignoreCase = true))
        assertEquals("POST", turn.requestMethod)
        assertEquals("GET", status.requestMethod)
        assertTrue(turn.disconnected)
        assertTrue(status.disconnected)
    }
}
