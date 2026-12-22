package com.pitgpt.galaxy.ui

import android.content.Context
import com.pitgpt.galaxy.GalaxyApplication
import com.pitgpt.galaxy.core.model.StoredGeneratedImage
import com.pitgpt.galaxy.data.remote.LilaImageHistoryJob
import com.pitgpt.galaxy.data.remote.HttpLilaProviderCatalog
import com.pitgpt.galaxy.data.remote.LilaCoreImageGenerationProvider
import androidx.compose.ui.Modifier
import androidx.compose.foundation.layout.heightIn
import androidx.compose.ui.unit.dp
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.delay
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import com.pitgpt.galaxy.BuildConfig
import com.pitgpt.galaxy.core.model.ConversationMessage
import com.pitgpt.galaxy.core.model.MessageRole
import com.pitgpt.galaxy.data.auth.SupabaseAuthService
import com.pitgpt.galaxy.data.remote.GalaxyAccessTokenProvider
import com.pitgpt.galaxy.data.remote.GalaxyApiException
import com.pitgpt.galaxy.data.remote.HttpLilaTurnProvider
import com.pitgpt.galaxy.data.remote.LilaModelSelection
import com.pitgpt.galaxy.data.remote.LilaSharedMemoryClient
import com.pitgpt.galaxy.data.remote.LilaCoreIdentityClient
import com.pitgpt.galaxy.data.remote.LilaTaskDirectoryClient
import com.pitgpt.galaxy.data.remote.LilaTurnStatus
import com.pitgpt.galaxy.data.remote.stableLilaConversationId
import io.github.jan.supabase.auth.status.SessionStatus
import kotlinx.coroutines.CancellationException
import java.security.MessageDigest
import java.util.UUID

internal fun isCoreTextConfigured(baseUrl: String): Boolean =
    HttpLilaTurnProvider(baseUrl, null).isConfigured

internal fun coreDigest(value: String): String =
    MessageDigest.getInstance("SHA-256").digest(value.toByteArray(Charsets.UTF_8))
        .joinToString("") { "%02x".format(it.toInt() and 0xff) }

internal fun coreConversationId(ownerId: String, characterId: String): String =
    stableLilaConversationId(coreDigest(ownerId).take(32), characterId)

internal fun coreTokenForOwner(expectedOwner: String, actualOwner: String?, token: String?): String? =
    token?.takeIf { actualOwner == expectedOwner && it.isNotBlank() }

internal fun coreOwnerAccessTokenProvider(auth: SupabaseAuthService, ownerId: String) =
    GalaxyAccessTokenProvider {
        val snapshot = auth.sessionStatus.value as? SessionStatus.Authenticated
        coreTokenForOwner(ownerId, snapshot?.session?.user?.id, snapshot?.session?.accessToken)
    }

@Composable
internal fun CoreTextConversation(
    characterName: String,
    characterId: String,
    ownerId: String,
    auth: SupabaseAuthService,
    onBack: () -> Unit
) {
    val tokenProvider=remember(auth,ownerId){coreOwnerAccessTokenProvider(auth,ownerId)}
    CoreTextConversation(characterName,characterId,ownerId,tokenProvider,
        isCurrentOwner={ (auth.sessionStatus.value as? SessionStatus.Authenticated)?.session?.user?.id==ownerId },
        onBack=onBack)
}

@Composable
internal fun CoreTextConversation(
    characterName: String,
    characterId: String,
    ownerId: String,
    tokenProvider: GalaxyAccessTokenProvider,
    isCurrentOwner: () -> Boolean,
    onBack: () -> Unit
) {
    val context = LocalContext.current.applicationContext
    val mainConversationId=remember(ownerId,characterId){coreConversationId(ownerId,characterId)}
    var activeConversationId by remember(ownerId,characterId){mutableStateOf(mainConversationId)}
    val conversationId=activeConversationId
    var showDirectory by remember(ownerId,characterId){mutableStateOf(false)}
    var showTextProviders by remember(conversationId){mutableStateOf(false)}
    var showSharedMemory by remember(ownerId,characterId){mutableStateOf(false)}
    var showCoreIdentity by remember(ownerId,characterId,conversationId){mutableStateOf(false)}
    var showCoreTasks by remember(ownerId,characterId){mutableStateOf(false)}
    val provider = remember(tokenProvider, ownerId) {
        HttpLilaTurnProvider(BuildConfig.GALAXY_API_BASE_URL, tokenProvider)
    }
    val messages = remember(conversationId) { mutableStateListOf<ConversationMessage>() }
    val attempts = remember(context) { context.getSharedPreferences("galaxy_core_attempts", Context.MODE_PRIVATE) }
    var loadError by remember(conversationId) { mutableStateOf<String?>(null) }
    var reload by remember(conversationId) { mutableStateOf(0) }
    var loading by remember(conversationId) { mutableStateOf(true) }
    var identityReady by remember(conversationId) { mutableStateOf(false) }
    var displayModel by remember(conversationId) { mutableStateOf<String?>(null) }
    var configuredModel by remember(conversationId) { mutableStateOf<String?>(null) }
    var expectedRoute by remember(conversationId) { mutableStateOf<LilaModelSelection?>(null) }
    var routeReady by remember(conversationId) { mutableStateOf(false) }
    var routeWarning by remember(conversationId) { mutableStateOf<String?>(null) }

    fun currentOwnerMatches(): Boolean = isCurrentOwner()

    val app = context as GalaxyApplication
    val imageStores = remember(ownerId, conversationId) { app.coreImageStores(conversationId, characterId) { currentOwnerMatches() } }
    val coreCatalog = remember(tokenProvider,ownerId) {
        HttpLilaProviderCatalog(BuildConfig.GALAXY_API_BASE_URL,tokenProvider)
    }
    val imageProvider = remember(coreCatalog, conversationId) {
        LilaCoreImageGenerationProvider(coreCatalog,imageStores.jobs)
    }
    var showImages by remember(conversationId) { mutableStateOf(false) }
    var showImageSettings by remember(conversationId) { mutableStateOf(false) }
    var imageSubmitting by remember(conversationId) { mutableStateOf(false) }
    var images by remember(conversationId) { mutableStateOf<List<StoredGeneratedImage>>(emptyList()) }
    var imageJobs by remember(conversationId) { mutableStateOf<List<LilaImageHistoryJob>>(emptyList()) }
    var imageJobIds by remember(conversationId) { mutableStateOf<Map<String,String>>(emptyMap()) }
    var imageReady by remember(conversationId) { mutableStateOf(false) }
    var imageRefresh by remember(conversationId) { mutableStateOf(0) }
    var imageWarning by remember(conversationId) { mutableStateOf<String?>(null) }

    LaunchedEffect(conversationId, imageRefresh, identityReady) {
        if(!identityReady) return@LaunchedEffect
        imageWarning=null
        try {
            images=imageStores.images.listForConversation(conversationId)
            do {
                val history=imageProvider.history(conversationId)
                val sync=syncCoreImageHistory(imageProvider,conversationId,characterId,imageStores.requests,imageStores.jobs,imageStores.images,history)
                if (!currentOwnerMatches()) break
                imageJobs=history
                imageJobIds=imageStores.jobs.all().associate { it.promptId to it.requestId }
                images=imageStores.images.listForConversation(conversationId)
                imageWarning=coreImageHistorySyncWarning(sync)
                imageReady=true
                if (!history.any { shouldPollCoreImageJobState(it.state) }) break
                delay(5000)
            } while(currentOwnerMatches())
        } catch (cancelled: CancellationException) { throw cancelled }
        catch (_:Exception) { if (currentOwnerMatches()) imageWarning="История изображений сейчас недоступна; текстовый чат работает отдельно." }
        finally { imageReady=true }
    }

    LaunchedEffect(conversationId, reload) {
        loading = true
        loadError = null
        identityReady = false
        try {
            coreCatalog.verifyClientSession(ownerId,characterId,mainConversationId)
            if(!currentOwnerMatches()) throw GalaxyApiException(401,"Сеанс Galaxy изменился.")
            identityReady = true
            val history = provider.loadAllHistory(conversationId)
            if (currentOwnerMatches()) {
                messages.clear()
                messages.addAll(history.map {
                    ConversationMessage(
                        id = "core-${it.sequence}",
                        characterId = characterId,
                        role = when (it.role) {
                            "user" -> MessageRole.USER
                            "assistant" -> MessageRole.CHARACTER
                            else -> MessageRole.SYSTEM
                        },
                        content = it.content,
                        createdAtEpochMillis = it.createdAtEpochMillis
                    )
                })
                displayModel = history.lastOrNull { it.role == "assistant" }?.displayModelLabel
            }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (failure: GalaxyApiException) {
            loadError = failure.message
        } finally {
            loading = false
        }
    }

    // History stays readable even when the current model cannot be confirmed.
    // Send only after Core has confirmed the choice (including explicit no choice).
    LaunchedEffect(conversationId, reload, identityReady) {
        configuredModel = null
        expectedRoute = null
        routeReady = false
        routeWarning = null
        if(!identityReady) return@LaunchedEffect
        try {
            val selection = provider.loadModelSelection(conversationId)
            if (currentOwnerMatches()) {
                expectedRoute = selection
                configuredModel = selection?.let { "Выбрана: ${it.displayLabel}" }
                    ?: "Модель по умолчанию в Core"
                routeReady = true
            }
        } catch (cancelled:CancellationException) {
            throw cancelled
        } catch (_: GalaxyApiException) {
            if(currentOwnerMatches()) routeWarning="Не удалось подтвердить модель Core. История доступна; обнови выбор перед отправкой."
        }
    }

    if(showImageSettings && identityReady) {
        ComfyUiSettingsScreen(imageProvider) { showImageSettings=false; imageRefresh++ }
        return
    }

    if(showDirectory && identityReady) {
        Dialog(onDismissRequest={showDirectory=false},properties=DialogProperties(usePlatformDefaultWidth=false)) {
            CoreConversationDirectoryScreen(coreCatalog,mainConversationId,{currentOwnerMatches()},
                onOpen={id->if(currentOwnerMatches() && isCoreChatId(id)){showDirectory=false;activeConversationId=id}},
                onNew={if(currentOwnerMatches()){showDirectory=false;activeConversationId=UUID.randomUUID().toString()}},
                onBack={showDirectory=false})
        }
    }
    if(showSharedMemory && identityReady) {
        Dialog(onDismissRequest={showSharedMemory=false},properties=DialogProperties(usePlatformDefaultWidth=false,dismissOnBackPress=false,dismissOnClickOutside=false)) {
            val memoryClient=remember(coreCatalog){LilaSharedMemoryClient(coreCatalog)}
            CoreSharedMemoryScreen(memoryClient,{currentOwnerMatches()},{showSharedMemory=false})
        }
    }
    if(showCoreIdentity && identityReady && currentOwnerMatches()) {
        Dialog(onDismissRequest={showCoreIdentity=false},properties=DialogProperties(usePlatformDefaultWidth=false)) {
            val identityClient=remember(coreCatalog){LilaCoreIdentityClient(coreCatalog)}
            CoreIdentityScreen(identityClient,conversationId,{currentOwnerMatches()},{showCoreIdentity=false})
        }
    }
    if(showCoreTasks && identityReady && currentOwnerMatches()) {
        Dialog(onDismissRequest={showCoreTasks=false},properties=DialogProperties(usePlatformDefaultWidth=false)) {
            val tasksClient=remember(coreCatalog){LilaTaskDirectoryClient(coreCatalog)}
            CoreTaskDirectoryScreen(tasksClient,{currentOwnerMatches()},{showCoreTasks=false})
        }
    }
    if(showTextProviders && identityReady) {
        fun close(){showTextProviders=false;reload++}
        Dialog(onDismissRequest={close()},properties=DialogProperties(usePlatformDefaultWidth=false)) {
            androidx.compose.material3.Surface {
                LilaProviderSettingsScreen(coreCatalog,conversationId,onBack={close()},onModelSelected={})
            }
        }
    }

    key(conversationId) { ConversationScreen(
        characterName = characterName,
        messages = if(identityReady) messages else emptyList(),
        isLoading = loading,
        loadError = loadError,
        onRetryLoad = { reload += 1 },
        onBack = onBack,
        inputAllowed = identityReady && routeReady && !loading && loadError == null,
        statusLabel = displayModel?.let { "Ответила: $it" } ?: "ТЕКСТОВЫЙ ДИАЛОГ · LILA CORE",
        configuredModelLabel = configuredModel,
        modelLoadWarning=routeWarning, onRetryModelLoad={reload++},
        openCoreChats={if(identityReady && currentOwnerMatches())showDirectory=true},
        newCoreChat={if(identityReady && currentOwnerMatches())activeConversationId=UUID.randomUUID().toString()},
        openCoreModels={if(identityReady && currentOwnerMatches())showTextProviders=true},
        openCoreMemory={if(identityReady && currentOwnerMatches())showSharedMemory=true},
        openCoreIdentity={if(identityReady && currentOwnerMatches())showCoreIdentity=true},
        openCoreTasks={if(identityReady && currentOwnerMatches())showCoreTasks=true},
        emptyStateText = "Отправь первое сообщение. История этого диалога хранится в Lila Core.",
        imageEntries=if(identityReady) images else emptyList(),
        imageJobs=if(identityReady) imageJobs else emptyList(),
        imageJobIds=imageJobIds,
        imageRepository=imageStores.images,
        imagePanel=if(showImages && identityReady) ({ ImageGenerationPanel(imageProvider,imageStores,characterId,
            modifier=Modifier.heightIn(max=260.dp), imageHistoryReady=imageReady,
            onSubmittingChanged={imageSubmitting=it},conversationId=conversationId,
            onImagePersisted={imageRefresh++},onJobStateChanged={imageRefresh++}) }) else null,
        toggleImages={ if(identityReady && !imageSubmitting) showImages=!showImages },
        openImageSettings=if(showImages && identityReady) ({ if(!imageSubmitting) showImageSettings=true }) else null,
        imageSubmitting=imageSubmitting,
        imageWarning=if(showImages) imageWarning else null,
        onRetryImageHistory={imageRefresh++},
        onSend = { text ->
            if (!identityReady || !currentOwnerMatches()) throw GalaxyApiException(401, "Сеанс Galaxy изменился. Войди снова.")
            if(!routeReady) throw GalaxyApiException(409,"Сначала подтверди выбранную модель. Запрос не отправлен.")
            val route=expectedRoute
            val fingerprint = coreDigest("$conversationId\u0000$text")
            val previous = attempts.getString(fingerprint, null)
            val attempt=if(previous!=null) CorePendingRoute.decode(previous)
                ?: throw GalaxyApiException(null,"Сохранённая попытка повреждена. Новый запрос не отправлен.")
            else CorePendingRoute.create(UUID.randomUUID().toString(),route)
            val encoded=attempt.encode()
            if(previous==null && !attempts.edit().putString(fingerprint,encoded).commit())
                throw GalaxyApiException(null,"Не удалось сохранить идентификатор и маршрут отправки. Запрос не отправлен.")
            val requestId=attempt.key
            val result=if(previous!=null && !attempt.mayResend(route)) {
                val receipt=provider.getTurnStatus(conversationId,requestId)
                val recovered=receipt?.result
                if(receipt?.status==LilaTurnStatus.COMPLETED && recovered!=null && attempt.confirms(recovered)) recovered
                else throw GalaxyApiException(409,"Исход прошлой попытки не подтверждён для нового выбора. Запрос не повторён; верни прежнюю модель или проверь историю.")
            } else try {
                provider.sendTurn(conversationId,text,requestId,expectedRoute=route)
            } catch(error:GalaxyApiException) {
                // Only a new request with a proven pre-send refusal can discard its key.
                // A retry might refer to an older accepted operation; retain it.
                if(previous==null && error.requestNotSent && attempts.getString(fingerprint,null)==encoded)
                    attempts.edit().remove(fingerprint).commit()
                if(error.routeMismatch){routeReady=false;reload++}
                throw error
            }
            if(!attempt.confirms(result))
                throw GalaxyApiException(null,"Core не подтвердил точный маршрут ответа. Исходный ключ сохранён.")
            if (currentOwnerMatches()) {
                val timestamp = System.currentTimeMillis()
                if (messages.none { it.id == "$requestId:assistant" }) {
                    messages.add(ConversationMessage("$requestId:user", characterId, MessageRole.USER, text, timestamp))
                    messages.add(ConversationMessage("$requestId:assistant", characterId, MessageRole.CHARACTER, result.text, timestamp + 1))
                }
                displayModel = result.displayModel
                attempts.edit().remove(fingerprint).commit()
            }
        }
    ) }
}
