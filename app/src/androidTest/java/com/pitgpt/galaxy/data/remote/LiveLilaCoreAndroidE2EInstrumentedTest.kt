package com.pitgpt.galaxy.data.remote

import android.content.Context
import android.os.ParcelFileDescriptor
import android.util.Base64
import androidx.room.Room
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pitgpt.galaxy.GalaxyApplication
import com.pitgpt.galaxy.data.local.EncryptedDatabaseKeyStore
import com.pitgpt.galaxy.data.local.GalaxyDatabase
import com.pitgpt.galaxy.data.local.GalaxyDatabaseFactory
import com.pitgpt.galaxy.data.local.ZeroizingSqlCipherOpenHelperFactory
import com.pitgpt.galaxy.data.media.EncryptedMediaStore
import com.pitgpt.galaxy.data.providers.comfyui.RoomComfyUiJobStore
import com.pitgpt.galaxy.data.repository.RoomGeneratedImageRepository
import com.pitgpt.galaxy.data.repository.RoomImageGenerationRequestStore
import com.pitgpt.galaxy.core.model.ConversationMessage
import com.pitgpt.galaxy.core.model.ImageGenerationRequest
import com.pitgpt.galaxy.core.model.ImageGenerationState
import com.pitgpt.galaxy.core.model.MessageRole
import com.pitgpt.galaxy.core.model.StoredGeneratedImage
import com.pitgpt.galaxy.core.usecase.PersistGeneratedImageResult
import com.pitgpt.galaxy.core.usecase.SubmitImageGeneration
import com.pitgpt.galaxy.data.providers.comfyui.ComfyUiNodeInput
import com.pitgpt.galaxy.data.providers.comfyui.ComfyUiWorkflowTemplate
import com.pitgpt.galaxy.ui.lilaFallbackNoticeText
import com.pitgpt.galaxy.ui.mergeRemoteHistory
import java.io.File
import java.security.MessageDigest
import java.util.UUID
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Runs only in the dedicated Android CI job. The test CA is installed into the
 * ephemeral emulator's system trust store; the application keeps HTTPS-only
 * transport and its production network-security policy.
 */
@RunWith(AndroidJUnit4::class)
class LiveLilaCoreAndroidE2EInstrumentedTest {
    @Test
    fun authenticatedAndroidClientSwitchesProvidersAndCommitsSqlCipherHistory() = runBlocking {
        val arguments = InstrumentationRegistry.getArguments()
        assumeTrue(
            "The dedicated live Android/Core job did not enable this test",
            arguments.getString("lilaLiveE2e") == "true"
        )

        val config = readEphemeralConfig()
        val baseUrl = requiredString(config, "base_url")
        val accessToken = requiredString(config, "access_token")
        val ownerKey = requiredString(config, "owner_key")
        val characterId = requiredString(config, "character_id")
        val providerId = requiredString(config, "provider_id")
        val providerBaseUrl = requiredString(config, "provider_base_url")
        val secondProviderBaseUrl = requiredString(config, "second_provider_base_url")
        val modelId = requiredString(config, "model_id")
        val llamaCppModelId = requiredString(config, "second_model_id")
        val llamaCppProviderId = requiredString(config, "llama_cpp_provider_id")
        val conversationId = stableLilaConversationId(ownerKey, characterId)
        val storageCharacterId = "owner:$ownerKey:$characterId"
        val tokenProvider = GalaxyAccessTokenProvider { accessToken }
        val catalogRequestIds = mutableListOf<String>()
        val catalogDiagnostics = mutableListOf<LilaRequestDiagnostic>()
        val catalog = HttpLilaProviderCatalog(
            baseUrl = baseUrl,
            accessTokenProvider = tokenProvider,
            requestIdProvider = {
                UUID.randomUUID().toString().also(catalogRequestIds::add)
            },
            diagnosticObserver = catalogDiagnostics::add
        )
        val memoryClient = HttpLilaMemoryClient { method, path, body ->
            catalog.requestJson(method, path, body)
        }
        val app = InstrumentationRegistry.getInstrumentation()
            .targetContext.applicationContext as GalaxyApplication
        val turnProvider = HttpLilaTurnProvider(baseUrl, tokenProvider)
        val identity = catalogStep(
            catalog,
            catalogRequestIds,
            catalogDiagnostics,
            "load-primary-identity"
        ) {
            HttpLilaIdentityRepository(catalog).getPrimaryIdentity()
        }
        assertEquals("lila.primary", identity.agentId)
        assertEquals(1, identity.schemaVersion)

        val state = LiveE2eState(
            config = config,
            app = app,
            catalog = catalog,
            memoryClient = memoryClient,
            turnProvider = turnProvider,
            ownerKey = ownerKey,
            characterId = characterId,
            storageCharacterId = storageCharacterId,
            conversationId = conversationId,
            providerId = providerId,
            providerBaseUrl = providerBaseUrl,
            modelId = modelId,
            llamaCppProviderId = llamaCppProviderId,
            secondProviderBaseUrl = secondProviderBaseUrl,
            llamaCppModelId = llamaCppModelId,
            identityAgentId = identity.agentId,
            identityRevision = identity.identityRevision,
            catalogRequestIds = catalogRequestIds,
            catalogDiagnostics = catalogDiagnostics
        )

        try {
            verifyAuthenticatedMemoryBackfill(state)
            val primaryTurn = verifyPrimaryOllamaTurn(state)
            verifyLlamaCppTurn(state, primaryTurn)
            configureExplicitFallback(state)
            val fallback = sendFallbackTurn(state)
            verifyFallbackHistoryAndReplay(state, fallback)
            val image = generateComfyUiImage(state)
            verifyPersistedImage(state, image)
            verifyIndependentEncryptedDatabase(state, image)
        } finally {
            cleanupLiveE2eState(state)
        }
    }

    private data class LiveE2eState(
        val config: JSONObject,
        val app: GalaxyApplication,
        val catalog: HttpLilaProviderCatalog,
        val memoryClient: HttpLilaMemoryClient,
        val turnProvider: HttpLilaTurnProvider,
        val ownerKey: String,
        val characterId: String,
        val storageCharacterId: String,
        val conversationId: String,
        val providerId: String,
        val providerBaseUrl: String,
        val modelId: String,
        val llamaCppProviderId: String,
        val secondProviderBaseUrl: String,
        val llamaCppModelId: String,
        val identityAgentId: String,
        val identityRevision: String,
        val catalogRequestIds: MutableList<String>,
        val catalogDiagnostics: MutableList<LilaRequestDiagnostic>,
        val cleanup: LiveE2eCleanup = LiveE2eCleanup()
    )

    private data class LiveE2eCleanup(
        val backfillMemoryIds: MutableList<String> = mutableListOf(),
        var generatedImageRequestId: String? = null,
        var generatedImageJobId: String? = null,
        var generatedImageAssetId: String? = null
    )

    private data class TurnSnapshot(
        val messageText: String,
        val idempotencyKey: String,
        val createdAt: Long,
        val pendingId: String,
        val result: LilaTurnResult
    )

    private data class ImageSnapshot(
        val request: ImageGenerationRequest,
        val jobId: String,
        val storedImage: StoredGeneratedImage
    )

    private suspend fun verifyPrimaryOllamaTurn(state: LiveE2eState): TurnSnapshot {
        val created = catalogStep(state, "create-provider") {
            state.catalog.createProvider(
                providerId = state.providerId,
                providerType = "local",
                baseUrl = state.providerBaseUrl,
                modelId = state.modelId,
                apiKey = null,
                timeoutSeconds = 120.0
            )
        }
        assertEquals(state.providerId, created.providerId)
        assertEquals("local", created.providerType)
        assertTrue(!created.hasApiKey)

        val probe = catalogStep(state, "probe-provider") {
            state.catalog.probeProvider(state.providerId)
        }
        assertTrue(probe.connectionReachable)
        assertEquals(true, probe.configuredModelAvailable)
        assertTrue(probe.modelIds.contains(state.modelId))

        val selection = catalogStep(state, "select-conversation-model") {
            state.catalog.setConversationModel(
                conversationId = state.conversationId,
                providerId = state.providerId,
                modelId = state.modelId
            )
        }
        assertTrue(selection.selected)
        assertEquals(state.providerId, selection.providerId)
        assertEquals(state.modelId, selection.modelId)

        val messageText = "Привет, Лила. Ответь одним коротким предложением."
        val idempotencyKey = UUID.randomUUID().toString()
        val createdAt = System.currentTimeMillis()
        val pendingId = "lila-pending-$idempotencyKey"
        state.app.conversations.append(
            ConversationMessage(
                id = pendingId,
                characterId = state.storageCharacterId,
                role = MessageRole.USER,
                content = messageText,
                createdAtEpochMillis = createdAt
            )
        )
        val result = state.turnProvider.sendTurn(
            conversationId = state.conversationId,
            message = messageText,
            idempotencyKey = idempotencyKey
        )
        assertEquals(state.conversationId, result.conversationId)
        assertEquals(state.identityAgentId, result.agentId)
        assertEquals(state.identityRevision, result.identityRevision)
        assertEquals(state.providerId, result.providerId)
        assertEquals(state.modelId, result.modelId)
        assertTrue(result.text.isNotBlank())

        val remoteHistory = state.turnProvider.loadAllHistory(state.conversationId)
        assertEquals(2, remoteHistory.size)
        assertEquals("user", remoteHistory[0].role)
        assertEquals(messageText, remoteHistory[0].content)
        assertEquals("assistant", remoteHistory[1].role)
        assertEquals(result.text, remoteHistory[1].content)
        assertEquals(result.identityRevision, remoteHistory[1].identityRevision)

        state.app.conversations.commitPendingTurn(
            pendingMessageId = pendingId,
            userMessage = ConversationMessage(
                id = "lila-${state.conversationId}-user-$idempotencyKey",
                characterId = state.storageCharacterId,
                role = MessageRole.USER,
                content = messageText,
                createdAtEpochMillis = createdAt
            ),
            assistantMessage = ConversationMessage(
                id = "lila-${state.conversationId}-assistant-$idempotencyKey",
                characterId = state.storageCharacterId,
                role = MessageRole.CHARACTER,
                content = result.text,
                createdAtEpochMillis = System.currentTimeMillis(),
                identityRevision = result.identityRevision
            )
        )
        val localHistory = state.app.conversations.getForCharacter(state.storageCharacterId)
        assertEquals(2, localHistory.size)
        assertEquals(listOf(MessageRole.USER, MessageRole.CHARACTER), localHistory.map { it.role })
        assertEquals(messageText, localHistory[0].content)
        assertEquals(result.text, localHistory[1].content)
        assertEquals(result.identityRevision, localHistory[1].identityRevision)

        return TurnSnapshot(messageText, idempotencyKey, createdAt, pendingId, result)
    }

    private suspend fun verifyLlamaCppTurn(
        state: LiveE2eState,
        primary: TurnSnapshot
    ): TurnSnapshot {
        val provider = catalogStep(state, "create-llama-cpp-provider") {
            state.catalog.createProvider(
                providerId = state.llamaCppProviderId,
                providerType = "local",
                baseUrl = state.secondProviderBaseUrl,
                modelId = state.llamaCppModelId,
                apiKey = null,
                timeoutSeconds = 120.0
            )
        }
        assertEquals(state.llamaCppProviderId, provider.providerId)
        assertEquals("local", provider.providerType)
        assertTrue(!provider.hasApiKey)

        val probe = catalogStep(state, "probe-llama-cpp-provider") {
            state.catalog.probeProvider(state.llamaCppProviderId)
        }
        assertTrue(probe.connectionReachable)
        assertEquals(true, probe.configuredModelAvailable)
        assertTrue(probe.modelIds.contains(state.llamaCppModelId))

        val selection = catalogStep(state, "switch-conversation-model") {
            state.catalog.setConversationModel(
                conversationId = state.conversationId,
                providerId = state.llamaCppProviderId,
                modelId = state.llamaCppModelId
            )
        }
        assertTrue(selection.selected)
        assertEquals(state.llamaCppProviderId, selection.providerId)
        assertEquals(state.llamaCppModelId, selection.modelId)

        val messageText = "Продолжи тот же разговор и кратко подтверди переключение модели."
        val idempotencyKey = UUID.randomUUID().toString()
        val createdAt = System.currentTimeMillis()
        val pendingId = "lila-pending-$idempotencyKey"
        state.app.conversations.append(
            ConversationMessage(
                id = pendingId,
                characterId = state.storageCharacterId,
                role = MessageRole.USER,
                content = messageText,
                createdAtEpochMillis = createdAt
            )
        )
        val result = state.turnProvider.sendTurn(
            conversationId = state.conversationId,
            message = messageText,
            idempotencyKey = idempotencyKey
        )
        assertEquals(state.conversationId, result.conversationId)
        assertEquals(state.identityAgentId, result.agentId)
        assertEquals(state.identityRevision, result.identityRevision)
        assertEquals(state.llamaCppProviderId, result.providerId)
        assertEquals(state.llamaCppModelId, result.modelId)
        assertTrue(result.text.isNotBlank())

        val remoteHistory = state.turnProvider.loadAllHistory(state.conversationId)
        assertEquals(4, remoteHistory.size)
        assertEquals(
            listOf("user", "assistant", "user", "assistant"),
            remoteHistory.map { it.role }
        )
        assertEquals(primary.messageText, remoteHistory[0].content)
        assertEquals(primary.result.text, remoteHistory[1].content)
        assertEquals(primary.result.identityRevision, remoteHistory[1].identityRevision)
        assertEquals(state.providerId, remoteHistory[1].providerId)
        assertEquals(state.modelId, remoteHistory[1].modelId)
        assertEquals(messageText, remoteHistory[2].content)
        assertEquals(result.text, remoteHistory[3].content)
        assertEquals(result.identityRevision, remoteHistory[3].identityRevision)
        assertEquals(state.llamaCppProviderId, remoteHistory[3].providerId)
        assertEquals(state.llamaCppModelId, remoteHistory[3].modelId)

        state.app.conversations.commitPendingTurn(
            pendingMessageId = pendingId,
            userMessage = ConversationMessage(
                id = "lila-${state.conversationId}-user-$idempotencyKey",
                characterId = state.storageCharacterId,
                role = MessageRole.USER,
                content = messageText,
                createdAtEpochMillis = createdAt
            ),
            assistantMessage = ConversationMessage(
                id = "lila-${state.conversationId}-assistant-$idempotencyKey",
                characterId = state.storageCharacterId,
                role = MessageRole.CHARACTER,
                content = result.text,
                createdAtEpochMillis = System.currentTimeMillis(),
                identityRevision = result.identityRevision
            )
        )
        val localHistory = state.app.conversations.getForCharacter(state.storageCharacterId)
        assertEquals(4, localHistory.size)
        assertEquals(messageText, localHistory[2].content)
        assertEquals(result.text, localHistory[3].content)
        assertEquals(result.identityRevision, localHistory[3].identityRevision)

        val restoredSelection = catalogStep(state, "restore-conversation-model") {
            state.catalog.getConversationModel(state.conversationId)
        }
        assertTrue(restoredSelection.selected)
        assertEquals(state.llamaCppProviderId, restoredSelection.providerId)
        assertEquals(state.llamaCppModelId, restoredSelection.modelId)
        return TurnSnapshot(messageText, idempotencyKey, createdAt, pendingId, result)
    }

    private suspend fun configureExplicitFallback(state: LiveE2eState) {
        val fallbackSelection = catalogStep(state, "select-explicit-fallback") {
            state.catalog.setConversationModel(
                conversationId = state.conversationId,
                providerId = state.providerId,
                modelId = state.modelId,
                fallbackProviderId = state.llamaCppProviderId,
                fallbackModelId = state.llamaCppModelId
            )
        }
        assertTrue(fallbackSelection.selected)
        assertEquals(state.providerId, fallbackSelection.providerId)
        assertEquals(state.llamaCppProviderId, fallbackSelection.fallbackProviderId)
        assertEquals(state.llamaCppModelId, fallbackSelection.fallbackModelId)

        val disabledPrimary = catalogStep(state, "disable-primary-provider") {
            state.catalog.updateProvider(
                providerId = state.providerId,
                providerType = "local",
                baseUrl = state.providerBaseUrl,
                modelId = state.modelId,
                apiKey = null,
                clearApiKey = false,
                timeoutSeconds = 120.0,
                enabled = false
            )
        }
        assertTrue(!disabledPrimary.enabled)
    }

    private suspend fun sendFallbackTurn(state: LiveE2eState): TurnSnapshot {
        val messageText = "Продолжим тот же разговор через явно выбранную резервную модель."
        val idempotencyKey = UUID.randomUUID().toString()
        val createdAt = System.currentTimeMillis()
        val pendingId = "lila-pending-$idempotencyKey"
        state.app.conversations.append(
            ConversationMessage(
                id = pendingId,
                characterId = state.storageCharacterId,
                role = MessageRole.USER,
                content = messageText,
                createdAtEpochMillis = createdAt
            )
        )
        val result = state.turnProvider.sendTurn(
            conversationId = state.conversationId,
            message = messageText,
            idempotencyKey = idempotencyKey
        )
        assertEquals(state.conversationId, result.conversationId)
        assertEquals(state.identityAgentId, result.agentId)
        assertEquals(state.identityRevision, result.identityRevision)
        assertEquals(state.llamaCppProviderId, result.providerId)
        assertEquals(state.llamaCppModelId, result.modelId)
        assertTrue(result.fallbackUsed)
        assertEquals(state.providerId, result.fallbackFromProviderId)
        assertEquals(state.modelId, result.fallbackFromModelId)
        assertEquals("primary_provider_unavailable", result.fallbackReason)
        assertTrue(result.text.isNotBlank())
        return TurnSnapshot(messageText, idempotencyKey, createdAt, pendingId, result)
    }

    private suspend fun verifyFallbackHistoryAndReplay(
        state: LiveE2eState,
        fallback: TurnSnapshot
    ) {
        val remoteHistory = state.turnProvider.loadAllHistory(state.conversationId)
        assertEquals(6, remoteHistory.size)
        assertEquals(
            listOf("user", "assistant", "user", "assistant", "user", "assistant"),
            remoteHistory.map { it.role }
        )
        val assistant = remoteHistory.last()
        assertEquals(fallback.messageText, remoteHistory[4].content)
        assertEquals(fallback.result.text, assistant.content)
        assertEquals(state.llamaCppProviderId, assistant.providerId)
        assertEquals(state.llamaCppModelId, assistant.modelId)
        assertTrue(assistant.fallbackUsed)
        assertEquals(state.providerId, assistant.fallbackFromProviderId)
        assertEquals(state.modelId, assistant.fallbackFromModelId)
        assertEquals("primary_provider_unavailable", assistant.fallbackReason)
        assertEquals(fallback.result.identityRevision, assistant.identityRevision)

        state.app.conversations.commitPendingTurn(
            pendingMessageId = fallback.pendingId,
            userMessage = ConversationMessage(
                id = "lila-${state.conversationId}-user-${fallback.idempotencyKey}",
                characterId = state.storageCharacterId,
                role = MessageRole.USER,
                content = fallback.messageText,
                createdAtEpochMillis = fallback.createdAt
            ),
            assistantMessage = ConversationMessage(
                id = "lila-${state.conversationId}-assistant-${fallback.idempotencyKey}",
                characterId = state.storageCharacterId,
                role = MessageRole.CHARACTER,
                content = fallback.result.text,
                createdAtEpochMillis = fallback.createdAt + 1,
                identityRevision = fallback.result.identityRevision
            )
        )

        val noticeText = lilaFallbackNoticeText(
            fallbackUsed = fallback.result.fallbackUsed,
            providerId = fallback.result.providerId,
            modelId = fallback.result.modelId,
            fallbackFromProviderId = fallback.result.fallbackFromProviderId,
            fallbackFromModelId = fallback.result.fallbackFromModelId,
            fallbackReason = fallback.result.fallbackReason
        )
        assertNotNull(noticeText)
        assertTrue(noticeText!!.contains("основной провайдер был недоступен до отправки"))
        assertTrue(noticeText.contains("${state.llamaCppProviderId} · ${state.llamaCppModelId}"))

        val restoredAfterRestart = mergeRemoteHistory(
            characterId = state.storageCharacterId,
            conversationId = state.conversationId,
            local = emptyList(),
            remote = remoteHistory
        )
        assertEquals(7, restoredAfterRestart.size)
        assertEquals(
            listOf(
                MessageRole.USER,
                MessageRole.CHARACTER,
                MessageRole.USER,
                MessageRole.CHARACTER,
                MessageRole.USER,
                MessageRole.CHARACTER,
                MessageRole.SYSTEM
            ),
            restoredAfterRestart.map { it.role }
        )
        assertEquals(noticeText, restoredAfterRestart.last().content)
        assertEquals(fallback.result.identityRevision, restoredAfterRestart[5].identityRevision)
        state.app.conversations.replaceForCharacter(state.storageCharacterId, restoredAfterRestart)
        val persisted = state.app.conversations.getForCharacter(state.storageCharacterId)
        assertEquals(restoredAfterRestart, persisted)
        assertEquals(fallback.result.identityRevision, persisted[5].identityRevision)

        val replay = state.turnProvider.sendTurn(
            conversationId = state.conversationId,
            message = fallback.messageText,
            idempotencyKey = fallback.idempotencyKey
        )
        assertEquals(fallback.result, replay)
        assertEquals(6, state.turnProvider.loadAllHistory(state.conversationId).size)

        val restoredSelection = catalogStep(state, "restore-fallback-selection") {
            state.catalog.getConversationModel(state.conversationId)
        }
        assertTrue(restoredSelection.selected)
        assertEquals(state.providerId, restoredSelection.providerId)
        assertEquals(state.modelId, restoredSelection.modelId)
        assertEquals(state.llamaCppProviderId, restoredSelection.fallbackProviderId)
        assertEquals(state.llamaCppModelId, restoredSelection.fallbackModelId)
    }

    private suspend fun generateComfyUiImage(state: LiveE2eState): ImageSnapshot {
        val imageProvider = LilaCoreImageGenerationProvider(state.catalog, state.app.comfyUiJobStore)
        val imageWorkflowId = "lila.android-live-empty-image.v1"
        val imageWorkflowJson = JSONObject()
            .put(
                "1",
                JSONObject()
                    .put("class_type", "EmptyImage")
                    .put(
                        "inputs",
                        JSONObject()
                            .put("width", 64)
                            .put("height", 64)
                            .put("batch_size", 1)
                            .put("color", 3368652)
                    )
            )
            .put(
                "2",
                JSONObject()
                    .put("class_type", "SaveImage")
                    .put(
                        "inputs",
                        JSONObject()
                            .put("images", org.json.JSONArray().put("1").put(0))
                            .put("filename_prefix", "lila-android-live")
                    )
            )
            .toString()
        val imageWorkflow = ComfyUiWorkflowTemplate(
            id = imageWorkflowId,
            workflowJson = imageWorkflowJson,
            positivePrompt = ComfyUiNodeInput("2", "filename_prefix"),
            width = ComfyUiNodeInput("1", "width"),
            height = ComfyUiNodeInput("1", "height")
        ).also { it.validateMappings() }
        val configuration = imageProvider.configureProvider(
            baseUrl = requiredString(state.config, "comfyui_base_url"),
            workflow = imageWorkflow,
            timeoutSeconds = 10.0
        )
        assertTrue(configuration.configured)
        assertEquals(imageWorkflowId, configuration.workflowId)
        val probe = imageProvider.testProvider()
        assertTrue(probe.connectionReachable)
        assertEquals(imageWorkflowId, probe.workflowId)

        val request = ImageGenerationRequest(
            id = UUID.randomUUID().toString(),
            conversationId = state.conversationId,
            characterId = state.storageCharacterId,
            prompt = "lila-android-live-${UUID.randomUUID()}",
            preferredMimeType = "image/png",
            workflowId = imageWorkflowId,
            width = 64,
            height = 64,
            createdAtEpochMillis = System.currentTimeMillis()
        )
        state.cleanup.generatedImageRequestId = request.id
        state.app.imageGenerationRequests.put(request)
        val jobId = SubmitImageGeneration(imageProvider)(request)
        state.cleanup.generatedImageJobId = jobId

        var status = imageProvider.status(jobId)
        val deadline = System.currentTimeMillis() + 120_000L
        while (
            status.state != ImageGenerationState.COMPLETED &&
            status.state != ImageGenerationState.FAILED &&
            status.state != ImageGenerationState.CANCELLED &&
            System.currentTimeMillis() < deadline
        ) {
            delay(500)
            status = imageProvider.status(jobId)
        }
        assertEquals("ComfyUI image job did not complete", ImageGenerationState.COMPLETED, status.state)

        val historyJob = imageProvider.history(state.conversationId)
            .singleOrNull { it.jobId == jobId }
        assertNotNull("The image job must be visible in the same Core conversation", historyJob)
        assertEquals(state.conversationId, historyJob!!.conversationId)
        assertEquals(request.prompt, historyJob.prompt)
        assertEquals("completed", historyJob.state)

        val storedImage = PersistGeneratedImageResult(imageProvider, state.app.generatedImages)(
            request,
            jobId
        )
        state.cleanup.generatedImageAssetId = storedImage.assetId
        assertEquals(request.id, storedImage.requestId)
        assertEquals(state.conversationId, storedImage.conversationId)
        assertEquals(state.storageCharacterId, storedImage.characterId)
        return ImageSnapshot(request, jobId, storedImage)
    }

    private suspend fun verifyPersistedImage(state: LiveE2eState, image: ImageSnapshot) {
        assertEquals(
            1,
            state.app.generatedImages.listForConversation(state.conversationId)
                .count { it.requestId == image.request.id }
        )
        assertEquals(image.request, state.app.imageGenerationRequests.get(image.request.id))
        val localJob = state.app.comfyUiJobStore.get(image.jobId)
        assertNotNull(localJob)
        assertEquals(image.request.id, localJob!!.requestId)

        val persistedBytes = state.app.generatedImages.read(image.storedImage.assetId)
        try {
            val pngSignature = byteArrayOf(
                0x89.toByte(), 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a
            )
            assertTrue(persistedBytes.size >= 24)
            assertTrue(persistedBytes.copyOfRange(0, 8).contentEquals(pngSignature))
            assertEquals(64, pngInt(persistedBytes, 16))
            assertEquals(64, pngInt(persistedBytes, 20))
            val digest = MessageDigest.getInstance("SHA-256")
                .digest(persistedBytes)
                .joinToString("") { "%02x".format(it.toInt() and 0xff) }
            assertEquals(image.storedImage.sha256, digest)
            assertEquals(image.storedImage.byteSize, persistedBytes.size.toLong())
        } finally {
            persistedBytes.fill(0)
        }

        assertEquals(6, state.turnProvider.loadAllHistory(state.conversationId).size)
        val integrity = state.app.database.openHelper.writableDatabase
            .query("PRAGMA integrity_check").use { cursor ->
                assertTrue(cursor.moveToFirst())
                cursor.getString(0)
            }
        assertEquals("ok", integrity)
        val journalMode = state.app.database.openHelper.writableDatabase
            .query("PRAGMA journal_mode").use { cursor ->
                assertTrue(cursor.moveToFirst())
                cursor.getString(0).lowercase()
            }
        assertEquals("The production SQLCipher Room database must use WAL", "wal", journalMode)
    }

    private suspend fun verifyIndependentEncryptedDatabase(state: LiveE2eState, image: ImageSnapshot) {
        val reopenedDatabase = openIndependentEncryptedDatabase(state.app)
        try {
            reopenedDatabase.openHelper.writableDatabase
            val reopenedAssistantMessages = reopenedDatabase.conversationMessageDao()
                .getForCharacter(state.storageCharacterId)
                .filter { it.role == MessageRole.CHARACTER.name }
            assertEquals(3, reopenedAssistantMessages.size)
            assertTrue(reopenedAssistantMessages.all {
                it.identityRevision == state.identityRevision
            })

            val reopenedImages = RoomGeneratedImageRepository(
                reopenedDatabase.generatedImageDao(),
                EncryptedMediaStore.fromContext(state.app)
            )
            assertEquals(image.storedImage, reopenedImages.get(image.storedImage.assetId))
            assertEquals(
                listOf(image.storedImage),
                reopenedImages.listForConversation(state.conversationId)
            )
            assertEquals(image.storedImage, reopenedImages.getForRequest(image.request.id))
            assertEquals(
                image.request,
                RoomImageGenerationRequestStore(reopenedDatabase.imageGenerationRequestDao())
                    .get(image.request.id)
            )
            val reopenedJob = RoomComfyUiJobStore(reopenedDatabase.comfyUiJobDao())
                .get(image.jobId)
            assertNotNull(reopenedJob)
            assertEquals(image.request.id, reopenedJob!!.requestId)

            val reopenedBytes = reopenedImages.read(image.storedImage.assetId)
            try {
                assertEquals(image.storedImage.byteSize, reopenedBytes.size.toLong())
                val digest = MessageDigest.getInstance("SHA-256")
                    .digest(reopenedBytes)
                    .joinToString("") { "%02x".format(it.toInt() and 0xff) }
                assertEquals(image.storedImage.sha256, digest)
            } finally {
                reopenedBytes.fill(0)
            }

            val integrity = reopenedDatabase.openHelper.writableDatabase
                .query("PRAGMA integrity_check").use { cursor ->
                    assertTrue(cursor.moveToFirst())
                    cursor.getString(0)
                }
            assertEquals("ok", integrity)
        } finally {
            reopenedDatabase.close()
        }
    }

    private fun pngInt(bytes: ByteArray, offset: Int): Int =
        ((bytes[offset].toInt() and 0xff) shl 24) or
            ((bytes[offset + 1].toInt() and 0xff) shl 16) or
            ((bytes[offset + 2].toInt() and 0xff) shl 8) or
            (bytes[offset + 3].toInt() and 0xff)

    private suspend fun cleanupLiveE2eState(state: LiveE2eState) {
        state.cleanup.generatedImageAssetId?.let { assetId ->
            runCatching { state.app.generatedImages.delete(assetId) }
        }
        state.cleanup.generatedImageRequestId?.let { requestId ->
            runCatching { state.app.imageGenerationRequests.delete(requestId) }
        }
        state.cleanup.generatedImageJobId?.let { jobId ->
            runCatching { state.app.comfyUiJobStore.delete(jobId) }
        }
        runCatching { state.app.conversations.clearForCharacter(state.storageCharacterId) }
        state.cleanup.backfillMemoryIds.forEach { memoryId ->
            runCatching { state.memoryClient.delete(memoryId) }
        }
        runCatching { state.catalog.deleteProvider(state.llamaCppProviderId) }
        runCatching { state.catalog.deleteProvider(state.providerId) }
    }

    private suspend fun <T> catalogStep(
        catalog: HttpLilaProviderCatalog,
        requestIds: MutableList<String>,
        diagnostics: MutableList<LilaRequestDiagnostic>,
        name: String,
        action: suspend () -> T
    ): T {
        try {
            return action()
        } catch (exception: Exception) {
            val diagnostic = diagnostics.lastOrNull()
            val requestId = diagnostic?.requestId ?: requestIds.lastOrNull() ?: "not-issued"
            val operation = diagnostic?.operation ?: name
            val category = diagnostic?.category ?: "not-captured"
            val httpStatus = diagnostic?.httpStatus?.toString() ?: "none"
            val failure = AssertionError(
                "Live Lila catalog step=$operation request_id=$requestId " +
                    "category=$category http_status=$httpStatus " +
                    "exception=${exception.javaClass.simpleName}"
            )
            failure.initCause(exception)
            throw failure
        }
    }

    private suspend fun <T> catalogStep(
        state: LiveE2eState,
        name: String,
        action: suspend () -> T
    ): T = catalogStep(
        state.catalog,
        state.catalogRequestIds,
        state.catalogDiagnostics,
        name,
        action
    )

    private suspend fun verifyAuthenticatedMemoryBackfill(state: LiveE2eState) {
        val memoryEntries = listOf(
            UUID.randomUUID().toString() to
                "The cobalt archive opens at sunrise and stores the Galaxy architecture notes.",
            UUID.randomUUID().toString() to
                "A silver compass points toward the quiet northern observatory."
        )
        memoryEntries.forEach { (memoryId, memoryContent) ->
            state.cleanup.backfillMemoryIds += memoryId
            val savedMemory = memoryStep(state, "save-memory-for-backfill") {
                state.memoryClient.save(memoryId, memoryContent)
            }
            assertEquals(memoryId, savedMemory.memoryId)
        }

        val pending = memoryStep(state, "read-memory-backfill-before-run") {
            state.memoryClient.getBackfillStatus()
        }
        assertEquals(LilaMemoryBackfillState.NOT_STARTED, pending.state)
        assertEquals(2, pending.remainingCount)

        val backfill = memoryStep(state, "run-authenticated-memory-backfill") {
            state.memoryClient.runBackfillBatch(batchSize = 16)
        }
        assertEquals(LilaMemoryBackfillBatchState.PROGRESSED, backfill.batch.state)
        assertEquals(2, backfill.batch.scannedCount)
        assertEquals(2, backfill.batch.embeddedCount)
        assertEquals(0, backfill.batch.skippedCount)
        assertTrue(backfill.batch.complete)
        assertEquals(LilaMemoryBackfillState.COMPLETE, backfill.status.state)
        assertEquals(2, backfill.status.scannedCount)
        assertEquals(0, backfill.status.remainingCount)

        val completed = memoryStep(state, "read-completed-memory-backfill") {
            state.memoryClient.getBackfillStatus()
        }
        assertEquals(LilaMemoryBackfillState.COMPLETE, completed.state)
        assertEquals(2, completed.scannedCount)
        assertEquals(0, completed.remainingCount)

        val replay = memoryStep(state, "repeat-completed-memory-backfill") {
            state.memoryClient.runBackfillBatch(batchSize = 16)
        }
        assertEquals(LilaMemoryBackfillBatchState.COMPLETE, replay.batch.state)
        assertEquals(0, replay.batch.scannedCount)
        assertEquals(0, replay.batch.embeddedCount)
        assertEquals(0, replay.batch.skippedCount)
        assertTrue(replay.batch.complete)

        val semanticResults = memoryStep(state, "search-backfilled-memory") {
            state.memoryClient.search(query = memoryEntries.first().second, limit = 8)
        }
        assertTrue(semanticResults.any { it.memoryId == memoryEntries.first().first })
    }

    private suspend fun <T> memoryStep(
        state: LiveE2eState,
        name: String,
        action: suspend () -> T
    ): T {
        try {
            return action()
        } catch (exception: Exception) {
            val diagnostic = state.catalogDiagnostics.lastOrNull()
            val requestId = diagnostic?.requestId
                ?: state.catalogRequestIds.lastOrNull()
                ?: "not-issued"
            val operation = diagnostic?.operation ?: name
            val category = diagnostic?.category ?: "not-captured"
            val httpStatus = diagnostic?.httpStatus?.toString() ?: "none"
            val failure = AssertionError(
                "Live Lila memory step=$operation request_id=$requestId " +
                    "category=$category http_status=$httpStatus " +
                    "exception=${exception.javaClass.simpleName}"
            )
            failure.initCause(exception)
            throw failure
        }
    }

    private suspend fun verifyAuthenticatedMemoryBackfill(
        memoryClient: HttpLilaMemoryClient,
        requestIds: MutableList<String>,
        diagnostics: MutableList<LilaRequestDiagnostic>,
        cleanupMemoryIds: MutableList<String>
    ) {
        suspend fun <T> memoryStep(name: String, action: suspend () -> T): T {
            try {
                return action()
            } catch (exception: Exception) {
                val diagnostic = diagnostics.lastOrNull()
                val requestId = diagnostic?.requestId
                    ?: requestIds.lastOrNull()
                    ?: "not-issued"
                val operation = diagnostic?.operation ?: name
                val category = diagnostic?.category ?: "not-captured"
                val httpStatus = diagnostic?.httpStatus?.toString() ?: "none"
                val failure = AssertionError(
                    "Live Lila memory step=${operation} request_id=${requestId} " +
                        "category=${category} http_status=${httpStatus} " +
                        "exception=${exception.javaClass.simpleName}"
                )
                failure.initCause(exception)
                throw failure
            }
        }

        val memoryEntries = listOf(
            UUID.randomUUID().toString() to
                "The cobalt archive opens at sunrise and stores the Galaxy architecture notes.",
            UUID.randomUUID().toString() to
                "A silver compass points toward the quiet northern observatory."
        )
        memoryEntries.forEach { (memoryId, memoryContent) ->
            cleanupMemoryIds += memoryId
            val savedMemory = memoryStep("save-memory-for-backfill") {
                memoryClient.save(memoryId, memoryContent)
            }
            assertEquals(memoryId, savedMemory.memoryId)
        }

        val pendingBackfill = memoryStep("read-memory-backfill-before-run") {
            memoryClient.getBackfillStatus()
        }
        assertEquals(LilaMemoryBackfillState.NOT_STARTED, pendingBackfill.state)
        assertEquals(2, pendingBackfill.remainingCount)

        val backfill = memoryStep("run-authenticated-memory-backfill") {
            memoryClient.runBackfillBatch(batchSize = 16)
        }
        assertEquals(LilaMemoryBackfillBatchState.PROGRESSED, backfill.batch.state)
        assertEquals(2, backfill.batch.scannedCount)
        assertEquals(2, backfill.batch.embeddedCount)
        assertEquals(0, backfill.batch.skippedCount)
        assertTrue(backfill.batch.complete)
        assertEquals(LilaMemoryBackfillState.COMPLETE, backfill.status.state)
        assertEquals(2, backfill.status.scannedCount)
        assertEquals(0, backfill.status.remainingCount)

        val completedBackfill = memoryStep("read-completed-memory-backfill") {
            memoryClient.getBackfillStatus()
        }
        assertEquals(LilaMemoryBackfillState.COMPLETE, completedBackfill.state)
        assertEquals(2, completedBackfill.scannedCount)
        assertEquals(0, completedBackfill.remainingCount)

        val completedReplay = memoryStep("repeat-completed-memory-backfill") {
            memoryClient.runBackfillBatch(batchSize = 16)
        }
        assertEquals(LilaMemoryBackfillBatchState.COMPLETE, completedReplay.batch.state)
        assertEquals(0, completedReplay.batch.scannedCount)
        assertEquals(0, completedReplay.batch.embeddedCount)
        assertEquals(0, completedReplay.batch.skippedCount)
        assertTrue(completedReplay.batch.complete)

        val semanticResults = memoryStep("search-backfilled-memory") {
            memoryClient.search(query = memoryEntries.first().second, limit = 8)
        }
        assertTrue(semanticResults.any { it.memoryId == memoryEntries.first().first })
    }

    private fun openIndependentEncryptedDatabase(context: Context): GalaxyDatabase {
        System.loadLibrary("sqlcipher")
        val appContext = context.applicationContext
        val databaseName = "galaxy.db"
        val databaseFile = appContext.getDatabasePath(databaseName)
        check(databaseFile.isFile) { "The encrypted Galaxy database is missing." }
        val encryptedTemporaryFile = File(
            databaseFile.parentFile,
            databaseFile.name + ".encrypted-tmp"
        )
        val keyStore = EncryptedDatabaseKeyStore(appContext)
        val passphraseProvider = {
            val key = keyStore.getOrCreateDatabaseKey(
                databaseExists = databaseFile.exists(),
                databaseIsPlaintext = false,
                encryptedTemporaryExists = encryptedTemporaryFile.exists()
            )
            try {
                Base64.encode(key, Base64.NO_WRAP)
            } finally {
                key.fill(0)
            }
        }

        return Room.databaseBuilder(appContext, GalaxyDatabase::class.java, databaseName)
            .openHelperFactory(ZeroizingSqlCipherOpenHelperFactory(passphraseProvider))
            .addMigrations(
                GalaxyDatabaseFactory.MIGRATION_1_2,
                GalaxyDatabaseFactory.MIGRATION_2_3,
                GalaxyDatabaseFactory.MIGRATION_3_4,
                GalaxyDatabaseFactory.MIGRATION_4_5,
                GalaxyDatabaseFactory.MIGRATION_5_6
            )
            .build()
    }

    private fun readEphemeralConfig(): JSONObject {
        val descriptor = InstrumentationRegistry.getInstrumentation().uiAutomation
            .executeShellCommand("cat /data/local/tmp/lila-android-e2e.json")
        val content = ParcelFileDescriptor.AutoCloseInputStream(descriptor)
            .bufferedReader(Charsets.UTF_8)
            .use { it.readText() }
        assertTrue(content.isNotBlank())
        return JSONObject(content)
    }

    private fun requiredString(config: JSONObject, name: String): String {
        val value = config.optString(name, "")
        assertNotNull("$name is missing from the ephemeral E2E configuration", value.takeIf { it.isNotBlank() })
        return value
    }
}
