package com.pitgpt.galaxy.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.pitgpt.galaxy.core.model.ConversationMessage
import com.pitgpt.galaxy.core.model.StoredGeneratedImage
import com.pitgpt.galaxy.core.repository.GeneratedImageRepository
import com.pitgpt.galaxy.data.remote.LilaImageHistoryJob
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import com.pitgpt.galaxy.data.repository.exportGeneratedImageCopy
import com.pitgpt.galaxy.data.repository.imageExportName

private val Muted=Color(0xFF9AA8C5)
private val Ice=Color(0xFFB8D9FF)

internal data class ConversationTimelineEntry(
    val key: String,
    val createdAtEpochMillis: Long,
    val message: ConversationMessage? = null,
    val image: StoredGeneratedImage? = null,
    val imageJob: LilaImageHistoryJob? = null
)

internal fun buildConversationTimeline(
    messages: List<ConversationMessage>,
    images: List<StoredGeneratedImage>,
    imageJobs: List<LilaImageHistoryJob>,
    requestIdsByJobId: Map<String, String>
): List<ConversationTimelineEntry> {
    val storedRequestIds = images.mapTo(mutableSetOf<String>()) { it.requestId }
    return buildList {
        messages.forEach { message ->
            add(
                ConversationTimelineEntry(
                    key = "message:" + message.id,
                    createdAtEpochMillis = message.createdAtEpochMillis,
                    message = message
                )
            )
        }
        images.forEach { image ->
            add(
                ConversationTimelineEntry(
                    key = "image:" + image.assetId,
                    createdAtEpochMillis = image.createdAtEpochMillis,
                    image = image
                )
            )
        }
        imageJobs.forEach { job ->
            val requestId = requestIdsByJobId[job.jobId] ?: job.jobId
            if (job.state != "completed" || requestId !in storedRequestIds) {
                add(
                    ConversationTimelineEntry(
                        key = "image-job:" + job.jobId,
                        createdAtEpochMillis = job.createdAtEpochMillis,
                        imageJob = job
                    )
                )
            }
        }
    }.sortedWith(compareBy<ConversationTimelineEntry> { it.createdAtEpochMillis }.thenBy { it.key })
}

internal fun mergeLilaImageHistoryJobs(
    existing: List<LilaImageHistoryJob>,
    incoming: List<LilaImageHistoryJob>
): List<LilaImageHistoryJob> =
    (existing + incoming)
        .associateBy { it.jobId }
        .values
        .sortedByDescending { it.createdAtEpochMillis }

internal fun shouldPollCoreImageJobState(state: String): Boolean =
    state in setOf(
        "submitting",
        "queued",
        "running",
        "provider_completed",
        "result_pending"
    )

internal fun coreImageJobStatusLabel(state: String): String = when (state) {
    "prepared" -> "ПОДГОТОВКА"
    "submitting" -> "ОТПРАВКА В COMFYUI"
    "submission_unknown" -> "ОЖИДАЕТ ПОДТВЕРЖДЕНИЯ"
    "queued" -> "В ОЧЕРЕДИ"
    "running" -> "ВЫПОЛНЯЕТСЯ"
    "provider_completed", "result_pending" -> "СОХРАНЕНИЕ РЕЗУЛЬТАТА"
    "completed" -> "ГОТОВО · РЕЗУЛЬТАТ В CORE"
    "failed" -> "ОШИБКА ГЕНЕРАЦИИ"
    "cancelled" -> "ОТМЕНЕНО"
    else -> "СТАТУС НЕИЗВЕСТЕН"
}

@Composable
internal fun ImageJobTimelineBubble(job: LilaImageHistoryJob, onCancel: (() -> Unit)? = null) {
    val statusColor = when (job.state) {
        "completed" -> Color(0xFF75E2BD)
        "failed" -> Color(0xFFFF9B9B)
        "cancelled" -> Muted
        "running", "provider_completed", "result_pending" -> Ice
        else -> Color(0xFFE9BD70)
    }
    val detail = when (job.state) {
        "submission_unknown" ->
            "Core не подтвердил приём задания. Повторная отправка заблокирована, чтобы не создать дубликат."
        "completed" ->
            "Результат сохранён в Lila Core и ожидает импорта в зашифрованное хранилище Galaxy."
        "failed" ->
            "Lila Core сохранил ошибку задания. Проверь workflow ComfyUI перед новой генерацией."
        "cancelled" ->
            "Задание отменено до начала выполнения."
        else -> null
    }

    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Start) {
        Column(
            Modifier.fillMaxWidth(0.86f)
                .clip(RoundedCornerShape(18.dp))
                .background(Color(0xFF202A46))
                .padding(horizontal = 14.dp, vertical = 11.dp)
        ) {
            Text(
                "LILA · ГЕНЕРАЦИЯ ИЗОБРАЖЕНИЯ",
                color = Ice,
                fontSize = 9.sp,
                fontWeight = FontWeight.Bold,
                letterSpacing = 1.sp
            )
            Spacer(Modifier.height(5.dp))
            Text(
                coreImageJobStatusLabel(job.state),
                color = statusColor,
                fontSize = 10.sp,
                fontWeight = FontWeight.Bold
            )
            Spacer(Modifier.height(5.dp))
            Text(job.prompt, color = Color.White, fontSize = 13.sp, lineHeight = 18.sp, maxLines = 4)
            Spacer(Modifier.height(4.dp))
            Text(
                "${job.width} × ${job.height}" + (job.seed?.let { " · seed $it" } ?: ""),
                color = Muted,
                fontSize = 9.sp
            )
            detail?.let {
                Spacer(Modifier.height(5.dp))
                Text(it, color = statusColor, fontSize = 10.sp, lineHeight = 14.sp)
            }
            if(onCancel!=null) TextButton(onClick=onCancel){
                Text("ОТМЕНИТЬ ИЗ ОЧЕРЕДИ",color=Ice,fontSize=11.sp)
            }
        }
    }
}

@Composable
internal fun GeneratedImageTimelineBubble(
    images: GeneratedImageRepository,
    image: StoredGeneratedImage,
    characterName: String,
    isCurrentCoreOwner:(()->Boolean)?=null
) {
    var bitmap by remember(images,image.assetId) { mutableStateOf<ImageBitmap?>(null) }
    var viewerOpen by remember(images,image.assetId){mutableStateOf(false)}
    var isLoading by remember(image.assetId) { mutableStateOf(true) }
    var isUnavailable by remember(image.assetId) { mutableStateOf(false) }
    val appContext=LocalContext.current.applicationContext
    val currentOwner=rememberUpdatedState(isCurrentCoreOwner)
    val exportScope=rememberCoroutineScope()
    var pickerPending by remember(image.assetId){mutableStateOf(false)}
    var exporting by remember(image.assetId){mutableStateOf(false)}
    var exportStatus by remember(image.assetId){mutableStateOf<String?>(null)}
    val exportPicker=rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument(image.mimeType)){uri->
        val wasRequested=pickerPending
        pickerPending=false
        if(wasRequested&&uri!=null&&uri.scheme=="content"&&currentOwner.value?.invoke()==true){
            exporting=true;exportStatus=null
            exportScope.launch{
                try{
                    exportGeneratedImageCopy(images,image,{currentOwner.value?.invoke()==true},
                        {appContext.contentResolver.openOutputStream(uri,"w")})
                    if(currentOwner.value?.invoke()==true)exportStatus="Копия сохранена в выбранном месте."
                }catch(cancelled:CancellationException){throw cancelled}
                catch(_:Exception){if(currentOwner.value?.invoke()==true)exportStatus="Не удалось подтвердить сохранение. В выбранном месте может остаться неполная копия."}
                finally{exporting=false}
            }
        }
    }

    val visibleToOwner=isCurrentCoreOwner==null || currentOwner.value?.invoke()==true
    if(viewerOpen && visibleToOwner) bitmap?.let{GeneratedImageViewer(it){viewerOpen=false}}
    LaunchedEffect(visibleToOwner){if(!visibleToOwner){viewerOpen=false;bitmap=null}}
    LaunchedEffect(images, image.assetId, visibleToOwner) {
        if(!visibleToOwner) return@LaunchedEffect
        try {
            val plaintext = images.read(image.assetId)
            val decoded=decodeGeneratedImageAndClearBytes(plaintext)
            if(currentOwner.value==null || currentOwner.value?.invoke()==true) bitmap=decoded
            isUnavailable = bitmap == null
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            isUnavailable = true
        } finally {
            isLoading = false
        }
    }

    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Start) {
        Column(
            Modifier.fillMaxWidth(0.86f)
                .clip(RoundedCornerShape(18.dp))
                .background(Color(0xFF202A46))
                .padding(horizontal = 14.dp, vertical = 11.dp)
        ) {
            Text(
                "${characterName.uppercase()} · ИЗОБРАЖЕНИЕ",
                color = Ice,
                fontSize = 9.sp,
                fontWeight = FontWeight.Bold,
                letterSpacing = 1.sp
            )
            Spacer(Modifier.height(7.dp))
            when {
                bitmap != null && visibleToOwner -> Image(
                    bitmap = requireNotNull(bitmap),
                    contentDescription = "Сгенерированное изображение",
                    modifier = Modifier.fillMaxWidth().heightIn(max = 320.dp).clickable { if(currentOwner.value==null || currentOwner.value?.invoke()==true) viewerOpen=true },
                    contentScale = ContentScale.Fit
                )
                isLoading -> Text("Загружаю сохранённое изображение…", color = Muted, fontSize = 12.sp)
                isUnavailable -> Text(
                    "Метаданные изображения сохранены, но файл сейчас недоступен.",
                    color = Color(0xFFE9BD70),
                    fontSize = 11.sp
                )
            }
            Spacer(Modifier.height(5.dp))
            Text(
                "${image.width} × ${image.height} · ${image.mimeType}",
                color = Muted,
                fontSize = 9.sp
            )
            if(bitmap!=null&&visibleToOwner) TextButton(onClick={if(currentOwner.value==null || currentOwner.value?.invoke()==true)viewerOpen=true}){Text("ОТКРЫТЬ",color=Ice,fontSize=11.sp)}
            if(isCurrentCoreOwner!=null){
                TextButton(onClick={
                    if(currentOwner.value?.invoke()==true){
                        pickerPending=true
                        try{exportPicker.launch(imageExportName(image))}
                        catch(_:Exception){pickerPending=false;exportStatus="Не удалось открыть выбор места сохранения."}
                    }
                },enabled=bitmap!=null&&!exporting&&!pickerPending&&currentOwner.value?.invoke()==true){
                    Text(if(exporting)"СОХРАНЯЮ…" else "СОХРАНИТЬ КОПИЮ",color=Ice,fontSize=11.sp)
                }
                Text("Копия вне зашифрованного хранилища. Ты выбираешь место сохранения.",color=Muted,fontSize=10.sp)
                exportStatus?.let{Text(it,color=Ice,fontSize=11.sp)}
            }
        }
    }
}
