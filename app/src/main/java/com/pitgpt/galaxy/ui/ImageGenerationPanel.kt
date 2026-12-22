package com.pitgpt.galaxy.ui

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.TextButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.pitgpt.galaxy.data.repository.ScopedCoreImageStores
import com.pitgpt.galaxy.core.model.ImageGenerationRequest
import com.pitgpt.galaxy.core.model.ImageGenerationState
import com.pitgpt.galaxy.core.model.ImageGenerationStatus
import com.pitgpt.galaxy.core.usecase.CancelImageGeneration
import com.pitgpt.galaxy.core.usecase.GetImageGenerationStatus
import com.pitgpt.galaxy.core.usecase.SubmitImageGeneration
import com.pitgpt.galaxy.core.repository.GeneratedImageRepository
import com.pitgpt.galaxy.core.repository.ImageGenerationRequestStore
import com.pitgpt.galaxy.core.usecase.PersistGeneratedImageResult
import com.pitgpt.galaxy.data.providers.comfyui.ComfyUiJobRecord
import com.pitgpt.galaxy.data.providers.comfyui.ComfyUiJobStore
import com.pitgpt.galaxy.data.remote.LilaCoreImageGenerationProvider
import com.pitgpt.galaxy.data.remote.LilaImageHistoryJob
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

internal fun imageGenerationNavigationLocked(isSubmitting: Boolean): Boolean = isSubmitting

internal fun imageGenerationStatusLabel(state: ImageGenerationState): String =
    when (state) {
        ImageGenerationState.QUEUED -> "В очереди"
        ImageGenerationState.RUNNING -> "Выполняется"
        ImageGenerationState.COMPLETED -> "Готово"
        ImageGenerationState.FAILED -> "Ошибка генерации"
        ImageGenerationState.CANCELLED -> "Отменено"
    }

internal data class RecoverableImageGenerationRequest(
    val request: ImageGenerationRequest,
    val job: ComfyUiJobRecord?
) {
    val canResumeSafely: Boolean
        get() = job == null || !job.submissionStarted
}

internal fun latestRecoverableImageGenerationRequest(
    characterId: String,
    requests: List<ImageGenerationRequest>,
    jobs: List<ComfyUiJobRecord>,
    conversationId: String = characterId
): RecoverableImageGenerationRequest? {
    val latest = requests.asSequence()
        .filter { it.characterId == characterId && it.conversationId == conversationId }
        .maxWithOrNull(compareBy<ImageGenerationRequest> { it.createdAtEpochMillis }.thenBy { it.id })
        ?: return null
    return RecoverableImageGenerationRequest(
        request = latest,
        job = jobs.firstOrNull { it.requestId == latest.id }
    )
}

/**
 * Loads durable recovery state independently of the network runtime. A saved request
 * must remain visible when ComfyUI is offline or its endpoint probe has not completed.
 */
internal suspend fun loadLatestRecoverableImageGenerationRequest(
    characterId: String,
    requestStore: ImageGenerationRequestStore,
    jobStore: ComfyUiJobStore,
    conversationId: String = characterId
): RecoverableImageGenerationRequest? {
    // Character IDs are shared across signed-in owners; restore only within the stable
    // owner-scoped Lila conversation. The request table remains encrypted by SQLCipher.
    val latest = requestStore.all().asSequence()
        .filter { it.characterId == characterId && it.conversationId == conversationId }
        .maxWithOrNull(compareBy<ImageGenerationRequest> { it.createdAtEpochMillis }.thenBy { it.id })
        ?: return null
    return latestRecoverableImageGenerationRequest(
        characterId = characterId,
        requests = listOf(latest),
        jobs = jobStore.all(),
        conversationId = conversationId
    )
}

internal fun isTerminalImageGenerationState(state: ImageGenerationState?): Boolean =
    state == ImageGenerationState.COMPLETED ||
        state == ImageGenerationState.FAILED ||
        state == ImageGenerationState.CANCELLED

internal suspend fun <T> refreshStatusPreservingCancellation(
    currentStatus: T?,
    refresh: suspend () -> T
): T? =
    try {
        refresh()
    } catch (cancelled: CancellationException) {
        throw cancelled
    } catch (_: Exception) {
        currentStatus
    }

/**
 * Matches Lila Core's image_seed_for_idempotency_key contract:
 * unsigned big-endian first 32 bits of SHA-256 over the canonical request UUID.
 * The request is persisted before submission, so retries reuse the same seed.
 */
internal fun stableImageGenerationSeed(requestId: String): Long {
    val canonicalRequestId = UUID.fromString(requestId).toString()
    val digest = MessageDigest.getInstance("SHA-256")
        .digest(canonicalRequestId.toByteArray(Charsets.UTF_8))
    return try {
        ByteBuffer.wrap(digest, 0, Int.SIZE_BYTES).int.toLong() and 0xFFFF_FFFFL
    } finally {
        digest.fill(0)
    }
}

private const val MAX_GENERATED_IMAGE_DIMENSION = 8_192
private const val MAX_GENERATED_IMAGE_PIXELS = 16L * 1_024 * 1_024
private const val MAX_GENERATED_IMAGE_PREVIEW_DIMENSION = 2_048

internal fun isSafeGeneratedImageDimensions(width: Int, height: Int): Boolean =
    width in 1..MAX_GENERATED_IMAGE_DIMENSION &&
        height in 1..MAX_GENERATED_IMAGE_DIMENSION &&
        width.toLong() * height.toLong() <= MAX_GENERATED_IMAGE_PIXELS

internal fun generatedImagePreviewSampleSize(width: Int, height: Int): Int {
    require(isSafeGeneratedImageDimensions(width, height)) {
        "Generated image dimensions exceed the preview limit"
    }
    var sampleSize = 1
    while (maxOf(width / sampleSize, height / sampleSize) > MAX_GENERATED_IMAGE_PREVIEW_DIMENSION) {
        sampleSize *= 2
    }
    return sampleSize
}

internal fun decodeGeneratedImage(bytes: ByteArray): ImageBitmap? {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
    if (!isSafeGeneratedImageDimensions(bounds.outWidth, bounds.outHeight)) return null

    val options = BitmapFactory.Options().apply {
        inSampleSize = generatedImagePreviewSampleSize(bounds.outWidth, bounds.outHeight)
    }
    return BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options)?.asImageBitmap()
}

internal suspend fun decodeGeneratedImageAndClearBytes(
    bytes: ByteArray,
    dispatcher: CoroutineDispatcher = Dispatchers.Default
): ImageBitmap? = try {
    withContext(dispatcher) { decodeGeneratedImage(bytes) }
} finally {
    // Keep plaintext cleanup outside withContext: cancellation can prevent its block from starting.
    bytes.fill(0)
}

/**
 * First interactive ComfyUI surface. It submits through the saved encrypted settings,
 * polls the provider, and persists completed bytes only through the encrypted media repository.
 */
@Composable
internal fun CharacterScopedGenerationPanel(
    conversationId: String,
    content: @Composable () -> Unit
) {
    // Reset transient Compose state when the authenticated owner/conversation changes,
    // even if the selected character ID is the same.
    key(conversationId) { content() }
}

internal data class CoreImageHistorySyncResult(
    val importedImages: List<com.pitgpt.galaxy.core.model.StoredGeneratedImage>,
    val skippedAssets: Int,
    val failedJobs: Int = 0
)

internal fun coreImageHistorySyncWarning(result: CoreImageHistorySyncResult): String? = when {
    result.failedJobs > 0 && result.skippedAssets > 0 ->
        "Не удалось импортировать некоторые задания; ещё часть результатов осталась в Lila Core из-за лимита 10 изображений и 50 МиБ за синхронизацию."
    result.failedJobs > 0 ->
        "Не удалось импортировать некоторые задания из Lila Core. Результаты остаются на сервере; повтори синхронизацию."
    result.skippedAssets > 0 ->
        "Часть результатов осталась в Lila Core: импорт ограничен 10 изображениями и 50 МиБ за синхронизацию."
    else -> null
}

internal fun coreHistoryRequest(
    job: LilaImageHistoryJob,
    requestId: String,
    characterId: String
): ImageGenerationRequest = ImageGenerationRequest(
    id = requestId,
    conversationId = job.conversationId,
    characterId = characterId,
    prompt = job.prompt,
    negativePrompt = job.negativePrompt,
    preferredMimeType = "image/png",
    width = job.width,
    height = job.height,
    seed = job.seed,
    createdAtEpochMillis = job.createdAtEpochMillis
)

/**
 * Imports only a bounded recent window from the owner-scoped Core history.
 * Binary assets are immediately persisted through the existing encrypted media repository;
 * older assets remain in Core and are not downloaded eagerly on every screen open.
 */
internal suspend fun syncCoreImageHistory(
    provider: LilaCoreImageGenerationProvider,
    conversationId: String,
    characterId: String,
    requestStore: ImageGenerationRequestStore,
    jobStore: ComfyUiJobStore,
    images: GeneratedImageRepository,
    history: List<LilaImageHistoryJob>? = null,
    maxAssetImports: Int = 10,
    maxAssetBytes: Long = 50L * 1024 * 1024
): CoreImageHistorySyncResult {
    require(maxAssetImports in 1..50)
    require(maxAssetBytes in 1L..250L * 1024 * 1024)
    val coreHistory = history ?: provider.history(conversationId)
    val imported = mutableListOf<com.pitgpt.galaxy.core.model.StoredGeneratedImage>()
    var skippedAssets = 0
    var failedJobs = 0
    var importedBytes = 0L

    fun matchesSavedRequest(request: ImageGenerationRequest, job: LilaImageHistoryJob):Boolean =
        request.conversationId==job.conversationId && request.characterId==characterId &&
            request.prompt==job.prompt && request.negativePrompt.orEmpty()==job.negativePrompt.orEmpty() &&
            request.width==job.width && request.height==job.height &&
            (request.seed ?: stableImageGenerationSeed(request.id))==job.seed

    // A lost POST response leaves a durable local request but no job link.
    // Reconcile it by exact receipt before importing the server job under a synthetic ID.
    val linkedRequestIds=jobStore.all().mapTo(mutableSetOf()){it.requestId}
    val unlinked=requestStore.all().filter{it.conversationId==conversationId &&
        it.characterId==characterId && it.id !in linkedRequestIds}
    for (saved in unlinked.sortedByDescending{it.createdAtEpochMillis}.take(10)) {
        if(coreHistory.none{matchesSavedRequest(saved,it)}) continue
        try { provider.restoreSubmission(saved) }
        catch(cancelled:CancellationException){throw cancelled}
        catch(_:Exception){ /* Leave the unresolved request visible rather than guessing its job. */ }
    }

    for (job in coreHistory.sortedByDescending { it.createdAtEpochMillis }) {
        try {
            val existingJob = jobStore.get(job.jobId)
            if(existingJob==null && unlinked.any{matchesSavedRequest(it,job)}) {
                failedJobs++
                continue
            }
            val requestId = existingJob?.requestId ?: job.jobId
            val existingRequest = requestStore.get(requestId)
            val request = existingRequest ?: coreHistoryRequest(job, requestId, characterId)

            check(request.conversationId == conversationId && request.characterId == characterId) {
                "Core image history conflicts with the local conversation context"
            }
            check(
                request.prompt == job.prompt &&
                    request.negativePrompt.orEmpty() == job.negativePrompt.orEmpty() &&
                    request.width == job.width &&
                    request.height == job.height &&
                    (request.seed ?: stableImageGenerationSeed(request.id)) == job.seed
            ) {
                "Core image history conflicts with the stored generation request"
            }
            if (existingRequest == null) requestStore.put(request)

            if (existingJob == null) {
                jobStore.put(
                    ComfyUiJobRecord(
                        promptId = job.jobId,
                        requestId = requestId,
                        createdAtEpochMillis = job.createdAtEpochMillis,
                        submissionStarted = job.state != "prepared"
                    )
                )
            } else {
                check(existingJob.requestId == requestId) {
                    "Core image job is already correlated to a different local request"
                }
                if(job.state!="prepared" && !existingJob.submissionStarted) jobStore.markSubmissionStarted(job.jobId)
            }

            if (job.state != "completed" || images.getForRequest(requestId) != null) continue
            val assetBytes = job.assetByteSize ?: continue
            if (imported.size >= maxAssetImports || assetBytes > maxAssetBytes - importedBytes) {
                skippedAssets++
                continue
            }

            imported += PersistGeneratedImageResult(provider, images).invoke(request, job.jobId)
            importedBytes += assetBytes
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            failedJobs++
        }
    }
    return CoreImageHistorySyncResult(
        importedImages = imported,
        skippedAssets = skippedAssets,
        failedJobs = failedJobs
    )
}

internal fun buildCoreImageRequest(id:String,conversationId:String,characterId:String,prompt:String,negativePrompt:String,
                                   width:String,height:String,seed:String,createdAt:Long):ImageGenerationRequest{
    val w=requireNotNull(width.toIntOrNull())
    val h=requireNotNull(height.toIntOrNull())
    require(w in 64..2048&&h in 64..2048&&negativePrompt.length<=4000)
    val chosen=if(seed.isBlank())stableImageGenerationSeed(id)else requireNotNull(seed.toLongOrNull())
    require(chosen in 0..4_294_967_295L)
    return ImageGenerationRequest(id=id,conversationId=conversationId,characterId=characterId,prompt=prompt.trim(),
        negativePrompt=negativePrompt.takeIf{it.isNotBlank()},preferredMimeType="image/png",
        width=w,height=h,seed=chosen,createdAtEpochMillis=createdAt)
}

@Composable
internal fun ImageGenerationPanel(
    provider: LilaCoreImageGenerationProvider,
    stores: ScopedCoreImageStores,
    characterId: String,
    modifier: Modifier = Modifier,
    imageHistoryReady: Boolean,
    onSubmittingChanged: (Boolean) -> Unit,
    conversationId: String = characterId,
    onImagePersisted: (com.pitgpt.galaxy.core.model.StoredGeneratedImage) -> Unit = {},
    onJobStateChanged: () -> Unit = {}
) {
    val currentOnImagePersisted by rememberUpdatedState(onImagePersisted)
    val currentOnJobStateChanged by rememberUpdatedState(onJobStateChanged)
    var providerConfigured by remember { mutableStateOf(false) }
    var setupError by remember { mutableStateOf<String?>(null) }
    var retryKey by remember { mutableStateOf(0) }
    var statusRetryKey by remember { mutableStateOf(0) }
    var statusNeedsRetry by remember { mutableStateOf(false) }
    var prompt by remember(conversationId) { mutableStateOf("") }
    var negativePrompt by remember(conversationId){mutableStateOf("")}
    var widthText by remember(conversationId){mutableStateOf("1024")}
    var heightText by remember(conversationId){mutableStateOf("1024")}
    var seedText by remember(conversationId){mutableStateOf("")}
    var request by remember { mutableStateOf<ImageGenerationRequest?>(null) }
    var jobId by remember { mutableStateOf<String?>(null) }
    var status by remember { mutableStateOf<ImageGenerationStatus?>(null) }
    var panelError by remember { mutableStateOf<String?>(null) }
    var image by remember { mutableStateOf<ImageBitmap?>(null) }
    var isSubmitting by remember { mutableStateOf(false) }
    var isRestoring by remember { mutableStateOf(false) }
    var isPreparedRecovery by remember { mutableStateOf(false) }
    var confirmedPreparedJob by remember { mutableStateOf<String?>(null) }
    var confirmForget by remember { mutableStateOf(false) }
    var isCancelling by remember { mutableStateOf(false) }
    var isPersisting by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(stores, provider, characterId, conversationId, retryKey, imageHistoryReady) {
        isRestoring = true
        setupError = null
        try {
            val summary = provider.providerSummary()
            providerConfigured = summary.configured
            if (!summary.configured) {
                setupError = "ComfyUI не настроен в Lila Core. Открой настройки ComfyUI и сохрани endpoint с workflow."
            }

        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            providerConfigured = false
            setupError = "Не удалось прочитать конфигурацию Lila Core. Проверь авторизацию и подключение."
        } finally {
            if (imageHistoryReady && request == null) {
                try {
                    val restored = loadLatestRecoverableImageGenerationRequest(
                        characterId = characterId,
                        conversationId = conversationId,
                        requestStore = stores.requests,
                        jobStore = stores.jobs
                    )
                    if (restored != null) {
                        request = restored.request
                        prompt = restored.request.prompt
                        negativePrompt=restored.request.negativePrompt.orEmpty()
                        widthText=restored.request.width.toString();heightText=restored.request.height.toString()
                        seedText=restored.request.seed?.toString().orEmpty()
                        if (restored.canResumeSafely) {
                            isPreparedRecovery = true
                            confirmedPreparedJob = restored.job?.promptId
                            panelError = if(confirmedPreparedJob!=null) "Найдено сохранённое задание Core. Продолжи его явно."
                            else "Найден сохранённый запрос. Сверь запись Core по исходному ID; повторной отправки не будет."
                        } else {
                            jobId = requireNotNull(restored.job).promptId
                        }
                    }
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (_: Exception) {
                    panelError = "Не удалось восстановить локальную связь image job. Данные не удалены."
                }
            }
            isRestoring = false
        }
    }

    LaunchedEffect(provider, jobId, request, statusRetryKey, isPreparedRecovery) {
        if (isPreparedRecovery) return@LaunchedEffect
        statusNeedsRetry = false
        val activeJobId = jobId ?: return@LaunchedEffect
        val activeRequest = request ?: return@LaunchedEffect
        var terminal = false
        try {
            while (!terminal) {
                val current = GetImageGenerationStatus(provider).invoke(activeJobId)
                status = current
                when (current.state) {
                    ImageGenerationState.COMPLETED -> {
                        isPersisting = true
                        try {
                            val stored = PersistGeneratedImageResult(provider, stores.images)
                                .invoke(activeRequest, activeJobId)
                            currentOnImagePersisted(stored)
                            val plaintext = stores.images.read(stored.assetId)
                            val decoded = decodeGeneratedImageAndClearBytes(plaintext)
                            image = decoded
                            if (decoded == null) {
                                panelError = "Изображение сохранено, но его не удалось открыть."
                            }
                        } finally {
                            isPersisting = false
                        }
                        terminal = true
                    }
                    ImageGenerationState.FAILED -> {
                        panelError = "ComfyUI завершил генерацию с ошибкой. Проверь сохранённый workflow."
                        terminal = true
                    }
                    ImageGenerationState.CANCELLED -> terminal = true
                    else -> delay(2_000)
                }
            }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            panelError = if (status == null) {
                "Состояние задания пока не подтверждено. Повтори проверку; новая отправка с другим ID не выполняется."
            } else {
                "Не удалось получить результат. Проверь подключение и повтори проверку статуса."
            }
            terminal = isTerminalImageGenerationState(status?.state)
            statusNeedsRetry = !terminal
        }
    }

    Column(
        modifier = modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        Text("ГЕНЕРАЦИЯ ИЗОБРАЖЕНИЯ", fontSize = 16.sp)
        when {
            providerConfigured -> Text(
                "Запрос проходит через Lila Core. Workflow и ComfyUI credentials хранятся на сервере.",
                fontSize = 11.sp
            )
            setupError != null -> {
                Text(setupError.orEmpty(), fontSize = 12.sp)
                Button(onClick = { retryKey++ }, enabled = !isSubmitting && !isRestoring) {
                    Text("ПОВТОРИТЬ ПРОВЕРКУ CORE")
                }
            }
            else -> Text("Проверяю конфигурацию Lila Core…", fontSize = 12.sp)
        }
        OutlinedTextField(
            value = prompt,
            onValueChange = { value ->
                if (value.length <= ImageGenerationRequest.MAX_PROMPT_LENGTH) prompt = value
            },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("Описание изображения") },
            minLines = 3,
            maxLines = 5,
            enabled = providerConfigured && request == null && !isSubmitting && !isRestoring
        )
        val parametersEnabled=providerConfigured&&request==null&&!isSubmitting&&!isRestoring
        OutlinedTextField(negativePrompt,{if(it.length<=4000)negativePrompt=it},label={Text("Негативный промпт (необязательно)")},
            modifier=Modifier.fillMaxWidth(),maxLines=3,enabled=parametersEnabled)
        Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)){
            OutlinedTextField(widthText,{if(it.length<=4&&it.all(Char::isDigit))widthText=it},
                label={Text("Ширина")},modifier=Modifier.weight(1f),singleLine=true,enabled=parametersEnabled)
            OutlinedTextField(heightText,{if(it.length<=4&&it.all(Char::isDigit))heightText=it},
                label={Text("Высота")},modifier=Modifier.weight(1f),singleLine=true,enabled=parametersEnabled)
        }
        OutlinedTextField(seedText,{if(it.length<=10&&it.all(Char::isDigit))seedText=it},
            label={Text("Seed (пусто — автоматически)")},modifier=Modifier.fillMaxWidth(),singleLine=true,enabled=parametersEnabled)
        Text("Размер 64–2048 по каждой стороне; seed 0–4294967295. Возможности workflow определяет Core.",fontSize=10.sp)
        Button(
            enabled = providerConfigured && prompt.isNotBlank() && request == null && !isSubmitting && !isRestoring,
            onClick = {
                val requestToSubmit = try {
                    val requestId = UUID.randomUUID().toString()
                    buildCoreImageRequest(requestId,conversationId,characterId,prompt,negativePrompt,widthText,heightText,seedText,System.currentTimeMillis())
                } catch (_: IllegalArgumentException) {
                    panelError = "Проверь описание, размеры (64–2048) и seed (0–4294967295)."
                    return@Button
                }
                request = requestToSubmit
                isSubmitting = true
                onSubmittingChanged(true)
                panelError = null
                scope.launch {
                    try {
                        stores.requests.put(requestToSubmit)
                        val submittedJobId = SubmitImageGeneration(provider).invoke(requestToSubmit)
                        jobId = submittedJobId
                        status = ImageGenerationStatus(ImageGenerationState.QUEUED)
                        isPreparedRecovery = false
                    } catch (cancelled: CancellationException) {
                        isPreparedRecovery = true
                        panelError = "Отправка прервана. Сверь сохранённый запрос по исходному ID."
                        throw cancelled
                    } catch (_: Exception) {
                        isPreparedRecovery = true
                        panelError = "Не удалось подтвердить отправку. Сверь исходный ID без повторной отправки."
                    } finally {
                        isSubmitting = false
                        onSubmittingChanged(false)
                        currentOnJobStateChanged()
                    }
                }
            }
        ) {
            Text(if (isSubmitting) "ОТПРАВКА…" else "СОЗДАТЬ ИЗОБРАЖЕНИЕ")
        }
        if (isPreparedRecovery && request != null) {
            if(confirmedPreparedJob==null) Button(
                enabled = !isSubmitting && !isRestoring,
                onClick = {
                    val savedRequest = request ?: return@Button
                    isSubmitting = true
                    onSubmittingChanged(true)
                    panelError = null
                    scope.launch {
                        try {
                            stores.requests.put(savedRequest)
                            val receipt=provider.restoreSubmission(savedRequest)
                            if(receipt==null) {
                                panelError="Core пока не подтвердил исходный запрос. Повторно не отправляю."
                            } else if(receipt.state=="prepared") {
                                confirmedPreparedJob=receipt.jobId
                                panelError="Core подтвердил сохранённое задание. Продолжи его явно."
                            } else {
                                jobId=receipt.jobId
                                confirmedPreparedJob=null
                                status=null
                                isPreparedRecovery=false
                            }
                        } catch (cancelled: CancellationException) {
                            isPreparedRecovery = true
                            panelError = "Сверка прервана. Исходный запрос сохранён."
                            throw cancelled
                        } catch (_: Exception) {
                            isPreparedRecovery = true
                            panelError = "Сверка не подтверждена. Исходный запрос сохранён; новой отправки не было."
                        } finally {
                            isSubmitting = false
                            onSubmittingChanged(false)
                            currentOnJobStateChanged()
                        }
                    }
                }
            ) { Text("СВЕРИТЬ СОХРАНЁННЫЙ ЗАПРОС") }
            confirmedPreparedJob?.let { preparedId ->
                Button(enabled = providerConfigured && !isSubmitting && !isRestoring,
                    onClick = {
                        isSubmitting=true
                        onSubmittingChanged(true)
                        scope.launch {
                            try {
                                stores.jobs.markSubmissionStarted(preparedId)
                                jobId=preparedId
                                confirmedPreparedJob=null
                                isPreparedRecovery=false
                                panelError=null
                            } catch (cancelled: CancellationException) { throw cancelled }
                            catch (_:Exception) { panelError="Не удалось продолжить сохранённое задание." }
                            finally { isSubmitting=false; onSubmittingChanged(false); currentOnJobStateChanged() }
                        }
                    }) { Text("ПРОДОЛЖИТЬ ПОДТВЕРЖДЁННОЕ ЗАДАНИЕ") }
            }
            if(confirmedPreparedJob==null) Button(enabled=!isSubmitting && !isRestoring,
                onClick={confirmForget=true}) { Text("ЗАБЫТЬ ЛОКАЛЬНЫЙ ЗАПРОС") }
        }
        if(confirmForget) AlertDialog(
            onDismissRequest={confirmForget=false},
            title={Text("Забыть сохранённый запрос?")},
            text={Text("Это не отменяет задание на Core. Сначала сверь историю. Новый запуск может создать ещё одно изображение.")},
            confirmButton={TextButton(onClick={
                confirmForget=false
                val saved=request ?: return@TextButton
                isSubmitting=true
                onSubmittingChanged(true)
                scope.launch {
                    try {
                        check(stores.jobs.all().none{it.requestId==saved.id})
                        stores.requests.delete(saved.id)
                        request=null; jobId=null; status=null; isPreparedRecovery=false
                        confirmedPreparedJob=null; prompt=""; panelError=null
                    } catch(cancelled:CancellationException){throw cancelled}
                    catch(_:Exception){panelError="Запрос связан с заданием или не удалось удалить локальную запись."}
                    finally{isSubmitting=false;onSubmittingChanged(false);currentOnJobStateChanged()}
                }
            }){Text("Забыть")}},
            dismissButton={TextButton(onClick={confirmForget=false}){Text("Не удалять")}}
        )
        if (isRestoring) Text("Восстанавливаю историю Lila Core…", fontSize = 11.sp)
        status?.let { current ->
            Text("Статус: " + imageGenerationStatusLabel(current.state), fontSize = 12.sp)
            current.progressPercent?.let { Text("Прогресс: $it%", fontSize = 11.sp) }
        }
        if (statusNeedsRetry) {
            Button(
                onClick = {
                    panelError = null
                    statusNeedsRetry = false
                    statusRetryKey++
                }
            ) { Text("ПОВТОРИТЬ ПРОВЕРКУ") }
        }
        if (status?.state == ImageGenerationState.QUEUED && !isCancelling) {
            Button(
                enabled = !isPersisting,
                onClick = {
                    val selectedJobId = jobId ?: return@Button
                    isCancelling = true
                    scope.launch {
                        try {
                            CancelImageGeneration(provider).invoke(selectedJobId)
                            status = ImageGenerationStatus(ImageGenerationState.CANCELLED)
                            statusNeedsRetry = false
                        } catch (cancelled: CancellationException) {
                            throw cancelled
                        } catch (_: Exception) {
                            panelError = "Отмена не подтверждена. Задание могло уже перейти к выполнению."
                            status = refreshStatusPreservingCancellation(status) {
                                GetImageGenerationStatus(provider).invoke(selectedJobId)
                            }
                            if (isTerminalImageGenerationState(status?.state)) statusNeedsRetry = false
                        } finally {
                            isCancelling = false
                            currentOnJobStateChanged()
                        }
                    }
                }
            ) { Text("ОТМЕНИТЬ ЗАДАНИЕ") }
        }
        if (status?.state == ImageGenerationState.RUNNING) {
            Text("Задание выполняется. Безопасная отмена уже запущенного ComfyUI job не поддерживается.", fontSize = 11.sp)
        }
        if (isPersisting) Text("Сохраняю результат в зашифрованное хранилище Galaxy…", fontSize = 11.sp)
        image?.let { bitmap ->
            Image(
                bitmap = bitmap,
                contentDescription = "Сгенерированное изображение",
                modifier = Modifier.fillMaxWidth().heightIn(max = 320.dp),
                contentScale = ContentScale.Fit
            )
        }
        panelError?.let { Text(it, fontSize = 11.sp) }
        if (isTerminalImageGenerationState(status?.state)) {
            Button(
                onClick = {
                    request = null
                    jobId = null
                    isPreparedRecovery = false
                    confirmedPreparedJob = null
                    status = null
                    statusNeedsRetry = false
                    image = null
                    panelError = null
                    prompt = ""
                    seedText=""
                }
            ) { Text("НОВАЯ ГЕНЕРАЦИЯ") }
        }
        Text(
            "Результаты из Core кэшируются только через зашифрованное хранилище Galaxy. История заданий остаётся в Lila Core.",
            fontSize = 10.sp
        )
    }
}
