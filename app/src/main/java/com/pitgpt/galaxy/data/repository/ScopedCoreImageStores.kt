package com.pitgpt.galaxy.data.repository

import com.pitgpt.galaxy.core.model.GeneratedImageAsset
import com.pitgpt.galaxy.core.model.ImageGenerationRequest
import com.pitgpt.galaxy.core.model.StoredGeneratedImage
import com.pitgpt.galaxy.core.repository.GeneratedImageRepository
import com.pitgpt.galaxy.core.repository.ImageGenerationRequestStore
import com.pitgpt.galaxy.data.local.dao.ImageGenerationRequestDao
import com.pitgpt.galaxy.data.local.entity.toDomain
import com.pitgpt.galaxy.data.local.entity.toEntity
import com.pitgpt.galaxy.data.providers.comfyui.ComfyUiJobRecord
import com.pitgpt.galaxy.data.providers.comfyui.ComfyUiJobStore

internal data class ScopedCoreImageStores(val requests: ImageGenerationRequestStore, val jobs: ComfyUiJobStore, val images: GeneratedImageRepository)

/** A stable owner-derived Core conversation scopes durable Android data; a changed session revokes access. */
internal fun scopedImageStores(
    conversationId: String, characterId: String, isCurrentOwner: () -> Boolean,
    requestDao: ImageGenerationRequestDao, rawJobs: ComfyUiJobStore, rawImages: GeneratedImageRepository
): ScopedCoreImageStores {
    require(conversationId.isNotBlank() && characterId.isNotBlank())
    val scopedConversationId=conversationId
    val scopedCharacterId=characterId
    fun checkSession() = check(isCurrentOwner()) { "Сеанс Galaxy изменился." }
    fun checkRequest(request: ImageGenerationRequest) = check(request.conversationId==conversationId && request.characterId==characterId) { "Запрос другого диалога." }
    fun owns(image: StoredGeneratedImage)=image.conversationId==conversationId && image.characterId==characterId
    suspend fun <T> guarded(action: suspend () -> T): T {
        checkSession()
        return action().also { checkSession() }
    }
    val requests = object: ImageGenerationRequestStore {
        override suspend fun put(request: ImageGenerationRequest) = guarded {
            checkRequest(request); requestDao.putIfContextMatches(request.toEntity())
        }
        override suspend fun get(requestId: String) = guarded { requestDao.getScoped(requestId,conversationId,characterId)?.toDomain() }
        override suspend fun all() = guarded { requestDao.listScoped(conversationId,characterId).map { it.toDomain() } }
        override suspend fun latestForCharacter(characterId: String): ImageGenerationRequest? = guarded {
            check(characterId==scopedCharacterId) { "Персонаж другого диалога." }
            all().firstOrNull()
        }
        override suspend fun delete(requestId: String) = guarded {
            check(get(requestId)!=null) { "Запрос другого диалога или отсутствует." }
            requestDao.deleteScoped(requestId,conversationId,characterId)
        }
    }
    val jobs=object: ComfyUiJobStore {
        override suspend fun put(record: ComfyUiJobRecord) = guarded {
            check(requests.get(record.requestId)!=null) { "Нет запроса в текущем диалоге." };rawJobs.put(record)
        }
        override suspend fun get(promptId: String): ComfyUiJobRecord? = guarded {
            rawJobs.get(promptId)?.let { if(requests.get(it.requestId)!=null) it else null }
        }
        override suspend fun all(): List<ComfyUiJobRecord> = guarded {
            val owned= requests.all().mapTo(mutableSetOf()){it.id}
            rawJobs.all().filter { it.requestId in owned }
        }
        override suspend fun markSubmissionStarted(promptId: String): Boolean = guarded {
            check(get(promptId)!=null) { "Задание другого диалога или отсутствует." };rawJobs.markSubmissionStarted(promptId)
        }
        override suspend fun markCancelled(promptId: String) = guarded {
            check(get(promptId)!=null) { "Задание другого диалога или отсутствует." };rawJobs.markCancelled(promptId)
        }
        override suspend fun delete(promptId: String) = guarded {
            check(get(promptId)!=null) { "Задание другого диалога или отсутствует." };rawJobs.delete(promptId)
        }
    }
    val images=object: GeneratedImageRepository {
        override suspend fun save(request: ImageGenerationRequest, asset: GeneratedImageAsset, imageBytes: ByteArray): StoredGeneratedImage = guarded {
            checkRequest(request);check(requests.get(request.id)!=null) { "Нет сохранённого запроса." }
            rawImages.save(request,asset,imageBytes).also { check(owns(it)) }
        }
        override suspend fun getForRequest(requestId: String) = guarded { rawImages.getForRequest(requestId)?.takeIf(::owns) }
        override suspend fun get(assetId: String) = guarded { rawImages.get(assetId)?.takeIf(::owns) }
        override suspend fun listForConversation(conversationId: String): List<StoredGeneratedImage> = guarded {
            check(conversationId==scopedConversationId) { "Другой диалог." }
            rawImages.listForConversation(conversationId).filter(::owns)
        }
        override suspend fun read(assetId: String): ByteArray {
            checkSession();check(get(assetId)!=null) { "Изображение другого диалога или отсутствует." }
            val bytes=rawImages.read(assetId)
            try { checkSession();return bytes } catch(failure: Exception) { bytes.fill(0);throw failure }
        }
        override suspend fun delete(assetId: String) = guarded {
            check(get(assetId)!=null) { "Изображение другого диалога или отсутствует." };rawImages.delete(assetId)
        }
    }
    return ScopedCoreImageStores(requests,jobs,images)
}
