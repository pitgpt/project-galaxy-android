package com.pitgpt.galaxy.data.remote

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
class HttpLilaProviderCatalogTest {
    @Test
    fun cancellationDisconnectsAnInFlightCatalogConnection() = runBlocking {
        val connection = BlockingHttpURLConnection(
            URL("https://api.example.test/v1/lila/providers")
        )
        val catalog = HttpLilaProviderCatalog(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "supabase-access-token" },
            connectionFactory = { connection }
        )

        val request = launch { catalog.listProviders() }
        assertTrue(
            withContext(Dispatchers.IO) {
                connection.responseCodeStarted.await(2, TimeUnit.SECONDS)
            }
        )

        withTimeout(2_000) { request.cancelAndJoin() }

        assertTrue(connection.disconnected)
    }

    @Test
    fun createsProviderWithSecretOnlyInAuthenticatedRequestBody() = runBlocking {
        val connection = FakeConnection(
            URL("https://api.example.test/v1/lila/providers"),
            200,
            providerJson()
        )
        val catalog = HttpLilaProviderCatalog(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "galaxy-access-token" },
            connectionFactory = { connection }
        )

        val provider = catalog.createProvider(
            providerId = "cloud-main",
            providerType = "cloud",
            baseUrl = "https://models.example.test/v1",
            modelId = "model-a",
            apiKey = "provider-secret-value",
            timeoutSeconds = 30.0
        )

        val request = JSONObject(String(connection.requestBody.toByteArray(), Charsets.UTF_8))
        assertEquals("provider-secret-value", request.getString("api_key"))
        assertEquals("Bearer galaxy-access-token", connection.requestHeaders["Authorization"])
        assertFalse(connection.requestHeaders.values.any { it.contains("provider-secret-value") })
        assertEquals("cloud-main", provider.providerId)
        assertTrue(provider.hasApiKey)
        assertFalse(provider.toString().contains("provider-secret-value"))
        assertFalse(connection.instanceFollowRedirects)
        assertTrue(connection.disconnected)
    }

    @Test
    fun providerUpdateConflictExplainsSafeKeyDecisionWithoutEchoingResponse() = runBlocking {
        val connection = FakeConnection(
            URL("https://api.example.test/v1/lila/providers/cloud-main"),
            409,
            "{\"detail\":\"private-provider-secret\"}"
        )
        val catalog = HttpLilaProviderCatalog(
            "https://api.example.test", GalaxyAccessTokenProvider { "token" },
            connectionFactory = { connection }
        )
        val failure = expectApiError {
            catalog.updateProvider("cloud-main", "cloud", "https://new.example.test/v1", "model-a", null, false, 30.0, true)
        }
        assertEquals(409, failure.httpStatus)
        assertTrue(failure.message.orEmpty().contains("ключ"))
        assertTrue(failure.message.orEmpty().contains("адрес"))
        assertFalse(failure.message.orEmpty().contains("private-provider-secret"))
        val sent = JSONObject(connection.requestBody.toString("UTF-8"))
        assertFalse(sent.has("api_key"))
        assertFalse(sent.getBoolean("clear_api_key"))
        assertTrue(connection.disconnected)
    }

    @Test
    fun readsBoundedOwnerConversationDirectoryWithoutMutation() = runBlocking {
        val connection=FakeConnection(URL("https://api.example.test/v1/lila/conversations?limit=1&offset=0"),200,
            JSONObject().put("conversations",JSONArray().put(JSONObject()
                .put("conversation_id","chat-a").put("last_activity_epoch_millis",123L)))
                .put("next_offset",1).toString())
        val catalog=HttpLilaProviderCatalog("https://api.example.test",GalaxyAccessTokenProvider{"token"},connectionFactory={connection})
        val page=catalog.listConversations(limit=1)
        assertEquals("chat-a",page.conversations.single().conversationId)
        assertEquals(123L,page.conversations.single().lastActivityEpochMillis)
        assertEquals(1,page.nextOffset)
        assertEquals("GET",connection.requestMethod)
        assertEquals(0,connection.requestBody.size())
        assertFalse(connection.instanceFollowRedirects)
        assertTrue(connection.disconnected)
    }

    @Test
    fun readsImageConversationDirectoryOnlyOnExplicitSelection() = runBlocking {
        var requested:URL?=null
        val connection=FakeConnection(URL("https://api.example.test/v1/lila/image-conversations"),200,
            JSONObject().put("conversations",JSONArray().put(JSONObject()
                .put("conversation_id","image-chat").put("last_activity_epoch_millis",321L)))
                .put("next_offset",JSONObject.NULL).toString())
        val catalog=HttpLilaProviderCatalog("https://api.example.test",GalaxyAccessTokenProvider{"token"},
            connectionFactory={ url -> requested=url; connection })
        val page=catalog.listConversations(imageChats=true)
        assertEquals("image-chat",page.conversations.single().conversationId)
        assertEquals("/v1/lila/image-conversations?limit=30&offset=0",requested?.file)
        assertEquals("GET",connection.requestMethod)
        assertEquals(0,connection.requestBody.size())
    }

    @Test
    fun rejectsDuplicateAndUnexpectedConversationDirectoryFields() = runBlocking {
        val row=JSONObject().put("conversation_id","chat-a").put("last_activity_epoch_millis",123L)
        val duplicate=JSONObject().put("conversations",JSONArray().put(row).put(row)).put("next_offset",JSONObject.NULL)
        val privateField=JSONObject().put("conversations",JSONArray().put(JSONObject(row.toString()).put("content","private"))).put("next_offset",JSONObject.NULL)
        for(value in listOf(duplicate,privateField)) {
            val connection=FakeConnection(URL("https://api.example.test/v1/lila/conversations"),200,value.toString())
            val catalog=HttpLilaProviderCatalog("https://api.example.test",GalaxyAccessTokenProvider{"token"},connectionFactory={connection})
            expectApiError{catalog.listConversations()}
            assertTrue(connection.disconnected)
        }
    }

    @Test
    fun listsSafeProviderSummariesWithoutEndpointOrSecret() = runBlocking {
        val connection = FakeConnection(
            URL("https://api.example.test/v1/lila/providers"),
            200,
            JSONObject().put("providers", JSONArray().put(JSONObject(providerJson()))).toString()
        )
        val catalog = HttpLilaProviderCatalog(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "token" },
            connectionFactory = { connection }
        )

        val providers = catalog.listProviders()

        assertEquals(1, providers.size)
        assertEquals("cloud-main", providers.single().providerId)
        assertEquals("model-a", providers.single().modelId)
        assertTrue(providers.single().hasApiKey)
        assertFalse(providers.single().toString().contains("api_key"))
        assertTrue(connection.disconnected)
    }

    @Test
    fun probesModelDiscoveryAndStoresConversationSelection() = runBlocking {
        val probeConnection = FakeConnection(
            URL("https://api.example.test/v1/lila/providers/cloud-main/probe"),
            200,
            JSONObject()
                .put("provider_id", "cloud-main")
                .put("configured_model_id", "model-a")
                .put("connection_reachable", true)
                .put("model_discovery_supported", true)
                .put("configured_model_available", true)
                .put("model_ids", JSONArray().put("model-a").put("model-b"))
                .put("chat_completion_verified", false)
                .toString()
        )
        val selectionConnection = FakeConnection(
            URL("https://api.example.test/v1/lila/conversations/conversation-1/model"),
            200,
            JSONObject()
                .put("conversation_id", "conversation-1")
                .put("selected", true)
                .put("provider_id", "cloud-main")
                .put("model_id", "model-b")
                .toString()
        )
        val connections = mutableListOf<FakeConnection>()
        val catalog = HttpLilaProviderCatalog(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "token" },
            connectionFactory = {
                val connection = if (connections.isEmpty()) probeConnection else selectionConnection
                connections += connection
                connection
            }
        )

        val probe = catalog.probeProvider("cloud-main")
        val selection = catalog.setConversationModel("conversation-1", "cloud-main", "model-b")

        assertTrue(probe.connectionReachable)
        assertTrue(probe.modelDiscoverySupported)
        assertEquals(listOf("model-a", "model-b"), probe.modelIds)
        assertFalse(probe.chatCompletionVerified)
        assertTrue(selection.selected)
        assertEquals("model-b", selection.modelId)
        assertEquals("PUT", selectionConnection.requestMethod)
        val request = JSONObject(String(selectionConnection.requestBody.toByteArray(), Charsets.UTF_8))
        assertEquals("cloud-main", request.getString("provider_id"))
        assertEquals("model-b", request.getString("model_id"))
        assertTrue(connections.all { it.disconnected })
    }

    @Test
    fun refusesToReportSelectionThatCoreDidNotConfirm() = runBlocking {
        val response = JSONObject()
            .put("conversation_id", "conversation-1")
            .put("selected", true)
            .put("provider_id", "cloud-main")
            .put("model_id", "different-model")
        val connection = FakeConnection(
            URL("https://api.example.test/v1/lila/conversations/conversation-1/model"),
            200, response.toString()
        )
        val catalog = HttpLilaProviderCatalog(
            "https://api.example.test", GalaxyAccessTokenProvider { "token" },
            connectionFactory = { connection }
        )
        expectApiError { catalog.setConversationModel("conversation-1", "cloud-main", "model-a") }
        assertTrue(connection.disconnected)
    }

    @Test
    fun clientSessionMustMatchOwnerAndConversation() = runBlocking {
        val expected=stableCoreConversationForOwner("owner-a","galaxy.default")
        fun catalog(owner: String, conversation:String): HttpLilaProviderCatalog {
            val response=JSONObject().put("owner_id",owner).put("character_id","galaxy.default")
                .put("conversation_id",conversation).toString()
            val connection=FakeConnection(URL("https://api.example.test/v1/lila/client-session"),200,response)
            return HttpLilaProviderCatalog("https://api.example.test",GalaxyAccessTokenProvider{"token"},
                connectionFactory={connection})
        }
        catalog("owner-a",expected).verifyClientSession("owner-a","galaxy.default",expected)
        expectApiError { catalog("owner-b",expected).verifyClientSession("owner-a","galaxy.default",expected) }
        expectApiError { catalog("owner-a","wrong").verifyClientSession("owner-a","galaxy.default",expected) }
        Unit
    }

    @Test
    fun restoresExistingConversationModelSelection() = runBlocking {
        val connection = FakeConnection(
            URL("https://api.example.test/v1/lila/conversations/conversation-1/model"),
            200,
            JSONObject()
                .put("conversation_id", "conversation-1")
                .put("selected", true)
                .put("provider_id", "local-main")
                .put("model_id", "qwen-local")
                .toString()
        )
        val catalog = HttpLilaProviderCatalog(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "token" },
            connectionFactory = { connection }
        )

        val selection = catalog.getConversationModel("conversation-1")

        assertTrue(selection.selected)
        assertEquals("local-main", selection.providerId)
        assertEquals("qwen-local", selection.modelId)
        assertEquals("GET", connection.requestMethod)
        assertTrue(connection.disconnected)
    }

    @Test
    fun refusesCatalogCallsWithoutSessionAndRejectsRemoteCleartext() = runBlocking {
        var opened = false
        val noSession = HttpLilaProviderCatalog(
            "https://api.example.test",
            null,
            connectionFactory = {
                opened = true
                FakeConnection(it, 200, "{}")
            }
        )
        val authError = expectApiError { noSession.listProviders() }
        assertEquals(401, authError.httpStatus)
        assertFalse(opened)

        val insecure = HttpLilaProviderCatalog(
            "http://api.example.test",
            GalaxyAccessTokenProvider { "token" }
        )
        assertFalse(insecure.isConfigured)
        val insecureError = expectApiError { insecure.listProviders() }
        assertTrue(insecureError.message.orEmpty().contains("HTTPS"))
    }

    @Test
    fun sanitizesProviderErrorsAndBoundsResponses() = runBlocking {
        val unauthorized = FakeConnection(
            URL("https://api.example.test/v1/lila/providers"),
            401,
            "secret endpoint diagnostic"
        )
        val catalog = HttpLilaProviderCatalog(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "token" },
            connectionFactory = { unauthorized }
        )
        val error = expectApiError { catalog.listProviders() }
        assertEquals(401, error.httpStatus)
        assertFalse(error.message.orEmpty().contains("secret endpoint"))

        val oversized = FakeConnection(
            URL("https://api.example.test/v1/lila/providers"),
            200,
            "x".repeat(128 * 1024 + 1)
        )
        val oversizedCatalog = HttpLilaProviderCatalog(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "token" },
            connectionFactory = { oversized }
        )
        val sizeError = expectApiError { oversizedCatalog.listProviders() }
        assertTrue(sizeError.message.orEmpty().contains("размер"))
        assertTrue(unauthorized.disconnected)
        assertTrue(oversized.disconnected)
    }

    @Test
    fun verifiesChatCompletionWithoutReturningOrPersistingGeneratedText() = runBlocking {
        val connection = FakeConnection(
            URL("https://api.example.test/v1/lila/providers/cloud-main/test-chat"),
            200,
            JSONObject()
                .put("provider_id", "cloud-main")
                .put("model_id", "model-a")
                .put("chat_completion_verified", true)
                .put("response_characters", 7)
                .toString()
        )
        val catalog = HttpLilaProviderCatalog(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "token" },
            connectionFactory = { connection }
        )

        val result = catalog.testProviderChat("cloud-main")

        assertTrue(result.chatCompletionVerified)
        assertEquals("cloud-main", result.providerId)
        assertEquals("model-a", result.modelId)
        assertEquals(7, result.responseCharacters)
        assertEquals("POST", connection.requestMethod)
        assertFalse(result.toString().contains("LILA_OK"))
        assertTrue(connection.disconnected)
    }

    @Test
    fun distinguishesSafeAndAmbiguousProviderTestFailures() = runBlocking {
        val safe = FakeConnection(
            URL("https://api.example.test/v1/lila/providers/cloud-main/test-chat"),
            503,
            "provider-secret",
            mapOf("X-Lila-Retry-Safe" to "true")
        )
        val safeCatalog = HttpLilaProviderCatalog(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "token" },
            connectionFactory = { safe }
        )
        val safeError = expectApiError { safeCatalog.testProviderChat("cloud-main") }
        assertTrue(safeError.message.orEmpty().contains("Повтор безопасен"))
        assertFalse(safeError.message.orEmpty().contains("provider-secret"))

        val ambiguous = FakeConnection(
            URL("https://api.example.test/v1/lila/providers/cloud-main/test-chat"),
            503,
            "provider-secret",
            mapOf("X-Lila-Outcome-Unknown" to "true")
        )
        val ambiguousCatalog = HttpLilaProviderCatalog(
            "https://api.example.test",
            GalaxyAccessTokenProvider { "token" },
            connectionFactory = { ambiguous }
        )
        val ambiguousError = expectApiError { ambiguousCatalog.testProviderChat("cloud-main") }
        assertTrue(ambiguousError.message.orEmpty().contains("мог получить"))
        assertFalse(ambiguousError.message.orEmpty().contains("provider-secret"))
    }

    @Test
    fun imageTransportSendsIdempotencyAndBoundsBinaryAssets() = runBlocking {
        val requestId = "00000000-0000-0000-0000-000000000002"
        val submitConnection = FakeConnection(URL("https://api.example.test/v1/lila/images"), 200, "{}")
        val catalog = HttpLilaProviderCatalog("https://api.example.test", GalaxyAccessTokenProvider { "token" }, connectionFactory = { submitConnection })
        catalog.requestJson("POST", "/v1/lila/images", JSONObject().put("conversation_id", "00000000-0000-0000-0000-000000000001"), idempotencyKey = requestId)
        assertEquals(requestId, submitConnection.requestHeaders["Idempotency-Key"])
        assertTrue(submitConnection.disconnected)
        val bytes = byteArrayOf(1, 2, 3, 4)
        val imageConnection = FakeConnection(URL("https://api.example.test/v1/lila/images/00000000-0000-0000-0000-000000000003/asset"), 200, "", mapOf("Content-Type" to "image/png", "Content-Length" to "4"), bytes)
        val imageCatalog = HttpLilaProviderCatalog("https://api.example.test", GalaxyAccessTokenProvider { "token" }, connectionFactory = { imageConnection })
        val result = imageCatalog.requestBinary("/v1/lila/images/00000000-0000-0000-0000-000000000003/asset", 4, "image/png")
        assertEquals("image/png", result.contentType)
        assertArrayEquals(bytes, result.bytes)
        result.bytes.fill(0)
        assertTrue(imageConnection.disconnected)
        val oversizedConnection = FakeConnection(URL("https://api.example.test/v1/lila/images/00000000-0000-0000-0000-000000000003/asset"), 200, "", mapOf("Content-Type" to "image/png", "Content-Length" to "5"), byteArrayOf(1,2,3,4,5))
        val oversizedCatalog = HttpLilaProviderCatalog("https://api.example.test", GalaxyAccessTokenProvider { "token" }, connectionFactory = { oversizedConnection })
        val error = expectApiError { oversizedCatalog.requestBinary("/v1/lila/images/00000000-0000-0000-0000-000000000003/asset", 4, "image/png") }
        assertTrue(error.message.orEmpty().contains("размер"))
        assertTrue(oversizedConnection.disconnected)
    }

    @Test
    fun imageTransportRejectsPathsThatCouldChangeDestination() = runBlocking {
        var opened = false
        val catalog = HttpLilaProviderCatalog("https://api.example.test", GalaxyAccessTokenProvider { "token" }, connectionFactory = {
            opened = true
            FakeConnection(it, 200, "{}")
        })
        for (path in listOf("@other.example/v1/lila/images", "//other.example/v1/lila/images", "/v1/lila/../other", "/v1/lila/%2e%2e/other")) {
            expectApiError { catalog.requestJson("GET", path) }
            expectApiError { catalog.requestBinary(path, 4, "image/png") }
        }
        assertFalse(opened)
    }

    private suspend fun expectApiError(block: suspend () -> Unit): GalaxyApiException {
        try {
            block()
        } catch (error: GalaxyApiException) {
            return error
        }
        throw AssertionError("Expected GalaxyApiException")
    }

    private fun providerJson(): String = JSONObject()
        .put("provider_id", "cloud-main")
        .put("provider_type", "cloud")
        .put("model_id", "model-a")
        .put("capabilities", JSONArray().put("chat"))
        .put("timeout_seconds", 30.0)
        .put("enabled", true)
        .put("has_api_key", true)
        .toString()

    private class FakeConnection(
        url: URL,
        private val status: Int,
        private val response: String,
        private val responseHeaders: Map<String, String> = emptyMap(),
        private val responseBytes: ByteArray? = null
    ) : HttpURLConnection(url) {
        val requestBody = ByteArrayOutputStream()
        val requestHeaders = mutableMapOf<String, String>()
        var disconnected = false

        override fun connect() = Unit
        override fun disconnect() { disconnected = true }
        override fun usingProxy(): Boolean = false
        override fun getOutputStream(): OutputStream = requestBody
        override fun getInputStream(): InputStream =
            ByteArrayInputStream(responseBytes ?: response.toByteArray(Charsets.UTF_8))
        override fun getResponseCode(): Int = status
        override fun getHeaderField(name: String): String? = responseHeaders[name]
        override fun setRequestProperty(key: String, value: String) {
            requestHeaders[key] = value
        }
    }
}
