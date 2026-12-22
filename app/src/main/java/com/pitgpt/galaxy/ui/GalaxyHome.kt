package com.pitgpt.galaxy.ui

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.rememberUpdatedState
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.pitgpt.galaxy.data.voice.OfflineDictation
import com.pitgpt.galaxy.data.voice.appendDictation
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.key
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.pitgpt.galaxy.BuildConfig
import com.pitgpt.galaxy.GalaxyApplication
import com.pitgpt.galaxy.core.model.ConversationMessage
import com.pitgpt.galaxy.core.model.MessageRole
import com.pitgpt.galaxy.core.model.CharacterProfile
import com.pitgpt.galaxy.core.model.StoredGeneratedImage
import com.pitgpt.galaxy.data.remote.LilaImageHistoryJob
import com.pitgpt.galaxy.core.repository.GeneratedImageRepository
import com.pitgpt.galaxy.core.usecase.SendMessage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import io.github.jan.supabase.auth.status.SessionStatus
import com.pitgpt.galaxy.data.remote.GalaxyApiException
import com.pitgpt.galaxy.data.remote.HttpLilaProviderCatalog
import java.util.UUID

private val Night = Color(0xFF080B18)
private val Muted = Color(0xFF9AA8C5)
private val Ice = Color(0xFFB8D9FF)
private const val CHARACTER_ID = "galaxy.default"

@Composable
fun GalaxyHome() {
    val context = LocalContext.current
    val app = context.applicationContext as GalaxyApplication
    var characterName by remember { mutableStateOf("Галактика") }
    var activeCharacterId by remember { mutableStateOf(CHARACTER_ID) }
    var characters by remember { mutableStateOf<List<CharacterProfile>>(emptyList()) }
    var initialized by remember { mutableStateOf(false) }
    var isLoading by remember { mutableStateOf(true) }
    var loadError by remember { mutableStateOf<String?>(null) }
    var reloadKey by remember { mutableStateOf(0) }
    var showChat by remember { mutableStateOf(false) }
    var showCoreChat by remember { mutableStateOf(false) }
    val coreAuth = app.auth
    val coreSession = coreAuth?.sessionStatus?.collectAsState()?.value as? SessionStatus.Authenticated
    val coreOwnerId = coreSession?.session?.user?.id
    val coreConfigured = remember { isCoreTextConfigured(BuildConfig.GALAXY_API_BASE_URL) }
    val canOpenCore = coreOwnerId != null && coreConfigured
    var showCoreProviders by remember(coreOwnerId, activeCharacterId) { mutableStateOf(false) }
    var showProfile by remember { mutableStateOf(false) }
    var showCharacters by remember { mutableStateOf(false) }
    var showCreateCharacter by remember { mutableStateOf(false) }
    var showEditCharacter by remember { mutableStateOf(false) }
    var editorProfile by remember { mutableStateOf<CharacterProfile?>(null) }
    var editorError by remember { mutableStateOf<String?>(null) }
    var profile by remember { mutableStateOf<CharacterProfile?>(null) }
    val messages = remember { mutableStateListOf<ConversationMessage>() }
    val scope = rememberCoroutineScope()

    LaunchedEffect(reloadKey) {
        isLoading = true
        loadError = null
        try {
            app.initialize()
            val loadedCharacters = app.characters.getAll()
            val preferredId = context.getSharedPreferences("galaxy_preferences", 0)
                .getString("active_character_id", activeCharacterId) ?: CHARACTER_ID
            val activeProfile = loadedCharacters.firstOrNull { it.id == preferredId }
                ?: loadedCharacters.firstOrNull { it.id == CHARACTER_ID }
                ?: throw IllegalStateException("Built-in character is missing")
            val loadedMessages = app.conversations.getForCharacter(activeProfile.id)
            characters = loadedCharacters
            activeCharacterId = activeProfile.id
            context.getSharedPreferences("galaxy_preferences", 0).edit()
                .putString("active_character_id", activeProfile.id).apply()
            profile = activeProfile
            characterName = activeProfile.displayName
            messages.clear()
            messages.addAll(loadedMessages)
            initialized = true
        } catch (error: Exception) {
            loadError = "Не удалось загрузить данные Galaxy. Проверь хранилище и попробуй ещё раз."
        } finally {
            isLoading = false
        }
    }

    if (showEditCharacter) {
        CharacterEditorScreen(
            initialProfile = editorProfile,
            title = "РЕДАКТИРОВАТЬ ПЕРСОНАЖА",
            saveLabel = "СОХРАНИТЬ ИЗМЕНЕНИЯ",
            errorMessage = editorError,
            onBack = { showEditCharacter = false; editorProfile = null },
            onSave = { updated ->
                scope.launch {
                    try {
                        app.characters.save(updated)
                        characters = app.characters.getAll()
                        if (activeCharacterId == updated.id) {
                            profile = updated
                            characterName = updated.displayName
                        }
                        editorError = null
                        showEditCharacter = false
                        editorProfile = null
                    } catch (error: Exception) {
                        editorError = "Не удалось сохранить изменения персонажа."
                    }
                }
            }
        )
    } else if (showCreateCharacter) {
        CharacterEditorScreen(
            initialProfile = null,
            title = "НОВЫЙ ПЕРСОНАЖ",
            saveLabel = "СОЗДАТЬ ПЕРСОНАЖА",
            errorMessage = editorError,
            onBack = { showCreateCharacter = false },
            onSave = { draft ->
                scope.launch {
                    try {
                        val created = draft.copy(id = UUID.randomUUID().toString(), isBuiltIn = false)
                        app.characters.save(created)
                        characters = app.characters.getAll()
                        activeCharacterId = created.id
                        context.getSharedPreferences("galaxy_preferences", 0).edit()
                            .putString("active_character_id", created.id).apply()
                        profile = created
                        characterName = created.displayName
                        messages.clear()
                        loadError = null
                        showCreateCharacter = false
                    } catch (error: Exception) {
                        editorError = "Не удалось создать персонажа. Проверь хранилище и повтори попытку."
                    }
                }
            }
        )
    } else if (showCharacters) {
        CharacterListScreen(
            characters = characters,
            activeCharacterId = activeCharacterId,
            onBack = { showCharacters = false },
            onCreate = { editorError = null; showCreateCharacter = true },
            onEdit = { selected -> editorProfile = selected; editorError = null; showEditCharacter = true },
            onDelete = { selected ->
                scope.launch {
                    try {
                        app.characters.delete(selected.id)
                        characters = app.characters.getAll()
                        if (activeCharacterId == selected.id) {
                            val fallback = app.characters.getById(CHARACTER_ID)
                                ?: throw IllegalStateException("Built-in character is missing")
                            activeCharacterId = fallback.id
                            context.getSharedPreferences("galaxy_preferences", 0).edit()
                                .putString("active_character_id", fallback.id).apply()
                            profile = fallback
                            characterName = fallback.displayName
                            messages.clear()
                            messages.addAll(app.conversations.getForCharacter(fallback.id))
                        }
                    } catch (error: Exception) {
                        loadError = "Не удалось удалить персонажа. Данные не были изменены."
                    }
                }
            },
            onSelect = { selected ->
                scope.launch {
                    isLoading = true
                    loadError = null
                    try {
                        val selectedProfile = app.characters.getById(selected.id)
                            ?: throw IllegalStateException("Character not found")
                        val selectedMessages = app.conversations.getForCharacter(selectedProfile.id)
                        activeCharacterId = selectedProfile.id
                        context.getSharedPreferences("galaxy_preferences", 0).edit()
                            .putString("active_character_id", selectedProfile.id).apply()
                        profile = selectedProfile
                        characterName = selectedProfile.displayName
                        messages.clear()
                        messages.addAll(selectedMessages)
                        showCharacters = false
                    } catch (error: Exception) {
                        loadError = "Не удалось переключить персонажа. Попробуй ещё раз."
                    } finally {
                        isLoading = false
                    }
                }
            }
        )
    } else if (showProfile) {
        CharacterProfileScreen(
            profile = profile,
            onBack = { showProfile = false },
            onSave = { updated ->
                scope.launch {
                    try {
                        app.characters.save(updated)
                        characters = app.characters.getAll()
                        profile = updated
                        characterName = updated.displayName
                        showProfile = false
                    } catch (error: Exception) {
                        loadError = "Не удалось сохранить профиль. Изменения не применены."
                    }
                }
            }
        )
    } else if (showCoreProviders && canOpenCore) {
        key(coreOwnerId, activeCharacterId) {
            val catalog = remember(coreAuth, coreOwnerId) {
                HttpLilaProviderCatalog(BuildConfig.GALAXY_API_BASE_URL,
                    coreOwnerAccessTokenProvider(coreAuth, coreOwnerId))
            }
            var coreIdentityVerified by remember(coreOwnerId,activeCharacterId){mutableStateOf(false)}
            var coreIdentityError by remember(coreOwnerId,activeCharacterId){mutableStateOf<String?>(null)}
            var verifyAgain by remember(coreOwnerId,activeCharacterId){mutableStateOf(0)}
            LaunchedEffect(catalog,activeCharacterId,verifyAgain) {
                coreIdentityVerified=false
                coreIdentityError=null
                try {
                    catalog.verifyClientSession(coreOwnerId,activeCharacterId,coreConversationId(coreOwnerId,activeCharacterId))
                    coreIdentityVerified=true
                } catch(cancelled:CancellationException){throw cancelled}
                catch(failure:GalaxyApiException){coreIdentityError=failure.message}
            }
            if(coreIdentityVerified) LilaProviderSettingsScreen(
                catalog = catalog,
                conversationId = coreConversationId(coreOwnerId, activeCharacterId),
                onBack = { showCoreProviders = false },
                onModelSelected = { /* Core saves the selection for the next turn. */ }
            ) else Column(Modifier.fillMaxSize().padding(24.dp),verticalArrangement=Arrangement.spacedBy(12.dp)) {
                Text(coreIdentityError ?: "Проверяю учётную запись Lila Core…")
                if(coreIdentityError!=null) Button(onClick={verifyAgain++}){Text("Повторить проверку")}
                TextButton(onClick={showCoreProviders=false}){Text("Назад")}
            }
        }
    } else if (showCoreChat && coreAuth != null && coreOwnerId != null) {
        key(coreOwnerId, activeCharacterId) {
            CoreTextConversation(
                characterName = characterName,
                characterId = activeCharacterId,
                ownerId = coreOwnerId,
                auth = coreAuth,
                onBack = { showCoreChat = false }
            )
        }
    } else if (showChat) {
        ConversationScreen(
            characterName = characterName,
            messages = messages,
            isLoading = isLoading,
            loadError = loadError,
            onRetryLoad = { reloadKey += 1 },
            onBack = { showChat = false },
            onSend = { text ->
                val message = SendMessage(app.conversations).invoke(activeCharacterId, text)
                messages.add(message)
            }
        )
    } else {
        HomeScreen(
            characterName = if (initialized) characterName else null,
            avatarId = profile?.avatarId,
            avatarImageUri = profile?.avatarImageUri,
            isLoading = isLoading,
            loadError = loadError,
            onRetry = { reloadKey += 1 },
            onOpenChat = { showChat = true },
            onOpenCoreChat = if (canOpenCore && initialized) ({ showCoreChat = true }) else null,
            coreChatStatus = coreChatHomeStatus(coreConfigured, coreOwnerId != null, initialized),
            onOpenCoreProviders = if (canOpenCore && initialized) ({ showCoreProviders = true }) else null,
            onOpenProfile = { showProfile = true },
            onOpenCharacters = { showCharacters = true }
        )
    }
}

@Composable
private fun HomeScreen(
    characterName: String?,
    avatarId: String?,
    avatarImageUri: String?,
    isLoading: Boolean,
    loadError: String?,
    onRetry: () -> Unit,
    onOpenChat: () -> Unit,
    onOpenCoreChat: (() -> Unit)?,
    coreChatStatus: String,
    onOpenCoreProviders: (() -> Unit)?,
    onOpenProfile: () -> Unit,
    onOpenCharacters: () -> Unit
) {
    BoxWithConstraints(
        modifier = Modifier.fillMaxSize().background(
            Brush.verticalGradient(listOf(Color(0xFF111A35), Night, Color(0xFF100D25)))
        )
    ) {
        val viewportHeight = maxHeight
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .heightIn(min = viewportHeight)
                .padding(horizontal = 26.dp, vertical = 22.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Column {
                    Text("PROJECT", color = Muted, fontSize = 10.sp,
                        fontWeight = FontWeight.SemiBold, letterSpacing = 3.sp)
                    Text("GALAXY", color = Color.White, fontSize = 20.sp,
                        fontWeight = FontWeight.Bold, letterSpacing = 2.sp)
                }
                Spacer(Modifier.weight(1f))
                Column(horizontalAlignment = Alignment.End) {
                    Box(
                        Modifier.clip(RoundedCornerShape(50)).background(Color(0x2227D7A0))
                            .border(1.dp, Color(0x5546D9AC), RoundedCornerShape(50))
                            .padding(horizontal = 12.dp, vertical = 7.dp)
                    ) {
                        Text("●  LOCAL PREVIEW", color = Color(0xFF75E2BD),
                            fontSize = 9.sp, fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
                    }
                    Spacer(Modifier.height(5.dp))
                    Text("v${BuildConfig.VERSION_NAME} · build ${BuildConfig.VERSION_CODE}",
                        color = Color(0xFF91A5CC), fontSize = 9.sp)
                    Text(BuildConfig.GIT_SHA, color = Color(0xFF657AAB), fontSize = 8.sp)
                }
            }
            Spacer(Modifier.weight(1f))
            Box(Modifier.size(238.dp), contentAlignment = Alignment.Center) {
                Box(Modifier.size(230.dp).border(1.dp, Color(0x447C8DDB), CircleShape)
                    .padding(13.dp).border(1.dp, Color(0x337FCBFF), CircleShape))
                Box(Modifier.size(174.dp).background(
                    Brush.radialGradient(listOf(Color(0xFF7D83E8), Color(0xFF394A91),
                        Color(0xFF172448), Color.Transparent)), CircleShape))
                AvatarPortrait(avatarId = avatarId, modifier = Modifier.size(112.dp), imageUri = avatarImageUri)
            }
            Spacer(Modifier.height(34.dp))
            Text("Я рядом.", color = Color.White, fontSize = 34.sp,
                fontWeight = FontWeight.Light)
            Spacer(Modifier.height(10.dp))
            Text(
                characterName?.let { "$it • Твоё личное пространство" }
                    ?: "Твоё личное пространство для мыслей, идей и разговоров.",
                color = Muted, fontSize = 15.sp, lineHeight = 23.sp, textAlign = TextAlign.Center
            )
            Spacer(Modifier.weight(1f))
            Column(
                Modifier.fillMaxWidth().clip(RoundedCornerShape(22.dp))
                    .background(Color(0xAA18213B))
                    .border(1.dp, Color(0x334F6598), RoundedCornerShape(22.dp)).padding(18.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp)
            ) {
                StatusLine("Приложение", "Базовая оболочка работает", Color(0xFF65DDB2))
                StatusLine("Персонаж", if (characterName != null) "Профиль сохранён локально"
                    else if (isLoading) "Загрузка профиля…" else "Профиль недоступен",
                    if (loadError == null) Color(0xFF65DDB2) else Color(0xFFFF9B9B))
                StatusLine("Диалоги", if (loadError == null) "Локальная переписка доступна"
                    else "Не удалось загрузить историю",
                    if (loadError == null) Color(0xFF65DDB2) else Color(0xFFFF9B9B))
                if (loadError != null) {
                    Text(loadError, color = Color(0xFFFF9B9B), fontSize = 11.sp)
                    TextButton(onClick = onRetry) { Text("ПОВТОРИТЬ", color = Ice) }
                }
                StatusLine("AI", coreChatStatus, Color(0xFFE9BD70))
            }
            Spacer(Modifier.height(18.dp))
            Button(
                onClick = onOpenProfile,
                modifier = Modifier.fillMaxWidth().height(48.dp),
                colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF28375D)),
                shape = RoundedCornerShape(16.dp)
            ) {
                Text("ПРОФИЛЬ ПЕРСОНАЖА", fontWeight = FontWeight.SemiBold,
                    letterSpacing = 0.8.sp)
            }
            Spacer(Modifier.height(10.dp))
            Button(
                onClick = onOpenCharacters,
                modifier = Modifier.fillMaxWidth().height(48.dp),
                colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF28375D)),
                shape = RoundedCornerShape(16.dp)
            ) {
                Text("ПЕРСОНАЖИ И ПРОФИЛИ", fontWeight = FontWeight.SemiBold)
            }
            Spacer(Modifier.height(10.dp))
            Button(
                onClick = onOpenChat,
                modifier = Modifier.fillMaxWidth().height(54.dp),
                colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF6578D8)),
                shape = RoundedCornerShape(16.dp)
            ) {
                Text("ОТКРЫТЬ ДИАЛОГ", fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
            }
            if (onOpenCoreChat != null) {
                Spacer(Modifier.height(8.dp))
                Button(onClick = onOpenCoreChat, modifier = Modifier.fillMaxWidth()) {
                    Text("ДИАЛОГ С LILA CORE")
                }
            }
            if (onOpenCoreProviders != null) {
                Spacer(Modifier.height(8.dp))
                Button(onClick = onOpenCoreProviders, modifier = Modifier.fillMaxWidth()) {
                    Text("ПРОВАЙДЕРЫ И МОДЕЛИ LILA CORE")
                }
            }
            Spacer(Modifier.height(16.dp))
            Text("MADE FOR ONE UNIVERSE", color = Color(0x667F91B8),
                fontSize = 9.sp, letterSpacing = 2.5.sp)
        }
    }
}

@Composable
internal fun ConversationScreen(
    characterName: String,
    messages: List<ConversationMessage>,
    isLoading: Boolean,
    loadError: String?,
    onRetryLoad: () -> Unit,
    onBack: () -> Unit,
    statusLabel: String = "ЛОКАЛЬНЫЙ ДИАЛОГ · AI НЕ ПОДКЛЮЧЁН",
    inputAllowed: Boolean = true,
    configuredModelLabel: String? = null,
    modelLoadWarning: String? = null,
    onRetryModelLoad: (() -> Unit)? = null,
    openCoreChats: (() -> Unit)? = null,
    newCoreChat: (() -> Unit)? = null,
    openCoreModels: (() -> Unit)? = null,
    openCoreMemory: (() -> Unit)? = null,
    openCoreIdentity: (() -> Unit)? = null,
    openCoreTasks: (() -> Unit)? = null,
    openCoreLessons: (() -> Unit)? = null,
    openCoreReport: (() -> Unit)? = null,
    attachedReport:com.pitgpt.galaxy.data.remote.LilaProjectReport?=null,
    clearReport:(()->Unit)?=null,
    attachedLessonScope:String?=null,
    lessonOutcome:String?=null,
    onClearLesson:(()->Unit)?=null,
    onSpeakCoreReply: ((ConversationMessage) -> Unit)? = null,
    onCoreFeedback: (suspend (ConversationMessage,Boolean) -> Unit)? = null,
    onCoreCorrection: (suspend (ConversationMessage,ConversationMessage) -> Unit)? = null,
    speakingReplyId: String? = null,
    speechStatus: String? = null,
    autoSpeakNewCoreReplies: Boolean = false,
    onToggleCoreAutoSpeech: (() -> Unit)? = null,
    isCoreVoiceOwner: (() -> Boolean)? = null,
    onBeforeCoreDictation: (() -> Unit)? = null,
    emptyStateText: String = "Здесь можно записывать сообщения. Они сохраняются на телефоне и останутся после перезапуска приложения. Ответы AI появятся после подключения модели.",
    imageEntries: List<StoredGeneratedImage> = emptyList(),
    imageJobs: List<LilaImageHistoryJob> = emptyList(),
    requestCancelCoreImage: ((LilaImageHistoryJob) -> Unit)? = null,
    imageCancelBlocked: Set<String> = emptySet(),
    imageJobIds: Map<String,String> = emptyMap(),
    imageRepository: GeneratedImageRepository? = null,
    imagePanel: (@Composable () -> Unit)? = null,
    toggleImages: (() -> Unit)? = null,
    openImageSettings: (() -> Unit)? = null,
    imageSubmitting: Boolean = false,
    imageWarning: String? = null,
    onRetryImageHistory: (() -> Unit)? = null,
    onSend: suspend (String) -> Unit
) {
    var draft by remember { mutableStateOf("") }
    var isSending by remember { mutableStateOf(false) }
    val feedbackScope=rememberCoroutineScope()
    val feedbackPending=remember{mutableStateMapOf<String,Boolean>()}
    val feedbackResult=remember{mutableStateMapOf<String,String>()}
    var correctionSource by remember{mutableStateOf<ConversationMessage?>(null)}
    var correctionChosen by remember{mutableStateOf<ConversationMessage?>(null)}

    val voiceContext=LocalContext.current.applicationContext
    val voiceOwner=rememberUpdatedState(isCoreVoiceOwner)
    val beforeDictation=rememberUpdatedState(onBeforeCoreDictation)
    var dictationOverflow by remember{mutableStateOf(false)}
    val dictation=remember(isCoreVoiceOwner!=null){
        if(isCoreVoiceOwner==null)null else OfflineDictation(voiceContext,
            isCurrentOwner={voiceOwner.value?.invoke()==true},
            onTranscript={text->
                if(voiceOwner.value?.invoke()==true){
                    val updated=appendDictation(draft,text)
                    if(updated==null)dictationOverflow=true else{draft=updated;dictationOverflow=false}
                }
            })
    }
    val voiceLifecycle=LocalLifecycleOwner.current
    var permissionRequested by remember{mutableStateOf(false)}
    val microphonePermission=rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()){granted->
        if(permissionRequested&&voiceOwner.value?.invoke()==true){
            if(granted){beforeDictation.value?.invoke();dictation?.start()}else dictation?.permissionDenied()
        }
        permissionRequested=false
    }
    DisposableEffect(dictation,voiceLifecycle){
        val observer=LifecycleEventObserver{_,event->if(event==Lifecycle.Event.ON_STOP){
            permissionRequested=false;dictation?.cancel()
        }}
        voiceLifecycle.lifecycle.addObserver(observer)
        onDispose{permissionRequested=false;voiceLifecycle.lifecycle.removeObserver(observer);dictation?.close()}
    }
    var sendError by remember { mutableStateOf<String?>(null) }
    val sendScope = rememberCoroutineScope()
    val listState = rememberLazyListState()
    val timeline=buildConversationTimeline(messages,imageEntries,imageJobs,imageJobIds)

    fun submitDraft() {
        val value = draft.trim()
        if (value.isEmpty() || isSending || !inputAllowed) return
        dictation?.cancel()
        isSending = true
        sendScope.launch {
            sendError = null
            try {
                onSend(value)
                draft = ""
            } catch (error: CancellationException) {
                throw error
            } catch (error: GalaxyApiException) {
                sendError = error.message ?: "Не удалось связаться с Lila Core."
            } catch (error: Exception) {
                sendError = "Не удалось сохранить сообщение. Текст остался в поле, попробуй ещё раз."
            } finally {
                isSending = false
            }
        }
    }
    LaunchedEffect(timeline.size) {
        if (timeline.isNotEmpty()) listState.animateScrollToItem(timeline.lastIndex)
    }
    Box(
        Modifier.fillMaxSize().background(
            Brush.verticalGradient(listOf(Color(0xFF111A35), Night, Color(0xFF100D25)))
        )
    ) {
        Column(Modifier.fillMaxSize().padding(horizontal = 16.dp, vertical = 14.dp)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = {dictation?.cancel();onBack()}, enabled=!imageSubmitting) { Text("‹  НАЗАД", color = Ice) }
                Spacer(Modifier.weight(1f))
                Column(horizontalAlignment = Alignment.End) {
                    Text(characterName, color = Color.White, fontSize = 18.sp,
                        fontWeight = FontWeight.SemiBold)
                    if (configuredModelLabel != null) {
                        Text(configuredModelLabel, color = Ice, fontSize = 10.sp, maxLines = 1)
                    }
                    Text(statusLabel,
                        color = Color(0xFFE9BD70), fontSize = 8.sp, letterSpacing = 0.7.sp)
                }
            }
            if(openCoreChats!=null || newCoreChat!=null || openCoreModels!=null || openCoreMemory!=null) {
                Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween) {
                    if(openCoreChats!=null) TextButton(onClick={dictation?.cancel();openCoreChats()},enabled=!isSending&&!imageSubmitting){Text("ЧАТЫ",color=Ice)}
                    if(newCoreChat!=null) TextButton(onClick={dictation?.cancel();newCoreChat()},enabled=!isSending&&!imageSubmitting){Text("НОВЫЙ",color=Ice)}
                    if(openCoreModels!=null) TextButton(onClick={dictation?.cancel();openCoreModels()},enabled=!isSending&&!imageSubmitting){Text("МОДЕЛЬ",color=Ice)}
                    if(openCoreMemory!=null) TextButton(onClick={dictation?.cancel();openCoreMemory()},enabled=!isSending&&!imageSubmitting){Text("ПАМЯТЬ",color=Ice)}
                }
            }
            if(openCoreLessons!=null)TextButton(onClick={dictation?.cancel();openCoreLessons()},enabled=!isSending&&!imageSubmitting){Text("УРОКИ ИЗ ИСПРАВЛЕНИЙ",color=Ice)}
            if(openCoreReport!=null) TextButton(onClick={dictation?.cancel();openCoreReport()},enabled=!isSending&&!imageSubmitting){
                Text("ПРОВЕРКА ПРОЕКТА",color=Ice)
            }
            if(openCoreIdentity!=null || openCoreTasks!=null) Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween){
                if(openCoreIdentity!=null)TextButton(onClick={dictation?.cancel();openCoreIdentity()},enabled=!isSending&&!imageSubmitting){Text("ЛИЧНОСТЬ CORE",color=Ice)}
                if(openCoreTasks!=null)TextButton(onClick={dictation?.cancel();openCoreTasks()},enabled=!isSending&&!imageSubmitting){Text("ЗАДАЧИ CORE",color=Ice)}
            }
            modelLoadWarning?.let { warning ->
                Text(warning,color=Color(0xFFE9BD70),fontSize=11.sp)
                if(onRetryModelLoad!=null) TextButton(onClick=onRetryModelLoad) { Text("ОБНОВИТЬ МОДЕЛЬ",color=Ice) }
            }
            if(toggleImages!=null) {
                TextButton(onClick={dictation?.cancel();toggleImages()},enabled=!imageSubmitting) { Text(if(imagePanel==null) "ИЗОБРАЖЕНИЯ В ДИАЛОГЕ" else "СКРЫТЬ ПАНЕЛЬ ИЗОБРАЖЕНИЙ",color=Ice) }
            }
            if(openImageSettings!=null) TextButton(onClick={dictation?.cancel();openImageSettings()},enabled=!imageSubmitting) { Text("НАСТРОЙКИ COMFYUI",color=Ice) }
            imagePanel?.invoke()
            imageWarning?.let { warning ->
                Text(warning,color=Color(0xFFE9BD70),fontSize=11.sp)
                if(onRetryImageHistory!=null) TextButton(onClick=onRetryImageHistory) { Text("ОБНОВИТЬ ИЗОБРАЖЕНИЯ",color=Ice) }
            }
            Spacer(Modifier.height(12.dp))
            if (loadError != null) {
                Column(
                    Modifier.fillMaxWidth().weight(1f).padding(horizontal = 18.dp),
                    verticalArrangement = Arrangement.Center,
                    horizontalAlignment = Alignment.CenterHorizontally
                ) {
                    Text("История пока недоступна", color = Color.White, fontSize = 22.sp,
                        textAlign = TextAlign.Center)
                    Spacer(Modifier.height(10.dp))
                    Text(loadError, color = Color(0xFFFF9B9B), fontSize = 13.sp,
                        textAlign = TextAlign.Center)
                    TextButton(onClick = onRetryLoad) { Text("ПОВТОРИТЬ ЗАГРУЗКУ", color = Ice) }
                }
            } else if (isLoading && timeline.isEmpty()) {
                Box(Modifier.fillMaxWidth().weight(1f), contentAlignment = Alignment.Center) {
                    Text("Загружаю историю…", color = Muted, fontSize = 14.sp)
                }
            } else if (timeline.isEmpty()) {
                Column(
                    Modifier.fillMaxWidth().weight(1f).padding(horizontal = 18.dp),
                    verticalArrangement = Arrangement.Center,
                    horizontalAlignment = Alignment.CenterHorizontally
                ) {
                    Text("Начало нашей истории", color = Color.White, fontSize = 24.sp,
                        fontWeight = FontWeight.Light, textAlign = TextAlign.Center)
                    Spacer(Modifier.height(12.dp))
                    Text(
                        emptyStateText,
                        color = Muted, fontSize = 14.sp, lineHeight = 21.sp,
                        textAlign = TextAlign.Center
                    )
                }
            } else {
                LazyColumn(
                    state = listState,
                    modifier = Modifier.weight(1f).fillMaxWidth(),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                    reverseLayout = false
                ) {
                    items(timeline, key = { it.key }) { entry ->
                        val image=entry.image
                        val job=entry.imageJob
                        val message=entry.message
                        if(image!=null && imageRepository!=null) { GeneratedImageTimelineBubble(imageRepository,image,characterName,isCoreVoiceOwner) }
                        else if(job!=null) {
                            ImageJobTimelineBubble(job, if(job.state=="queued" && job.jobId !in imageCancelBlocked &&
                                voiceOwner.value?.invoke()==true) requestCancelCoreImage?.let{cancel->{cancel(job)}} else null)
                        }
                        else if(message!=null) {
                        val isUser = message.role == MessageRole.USER
                        Row(
                            Modifier.fillMaxWidth(),
                            horizontalArrangement = if (isUser) Arrangement.End else Arrangement.Start
                        ) {
                            Column(
                                Modifier.fillMaxWidth(0.86f)
                                    .clip(RoundedCornerShape(18.dp))
                                    .background(if (isUser) Color(0xFF354779) else Color(0xFF202A46))
                                    .padding(horizontal = 14.dp, vertical = 11.dp)
                            ) {
                                Text(if (isUser) "ТЫ" else characterName.uppercase(),
                                    color = Ice, fontSize = 9.sp, fontWeight = FontWeight.Bold,
                                    letterSpacing = 1.sp)
                                Spacer(Modifier.height(5.dp))
                                Text(message.content, color = Color.White, fontSize = 15.sp,
                                    lineHeight = 21.sp)
                                if(message.role==MessageRole.CHARACTER){
                                    message.coreModelAttribution?.let{Text("Ответ: $it",color=Muted,fontSize=10.sp)}
                                    message.coreFallbackNotice?.let{Text(it,color=Color(0xFFE9BD70),fontSize=11.sp)}
                                }
                                if(message.role==MessageRole.CHARACTER && onCoreFeedback!=null){
                                    if(com.pitgpt.galaxy.data.remote.committedAssistantSequence(message)!=null){
                                        Row(horizontalArrangement=Arrangement.spacedBy(4.dp)){
                                            for(helpful in listOf(true,false)){
                                                TextButton(onClick={
                                                    if(voiceOwner.value?.invoke()==true&&feedbackPending[message.id]!=true){
                                                        feedbackPending[message.id]=true
                                                        feedbackScope.launch{
                                                            try{
                                                                onCoreFeedback(message,helpful)
                                                                if(voiceOwner.value?.invoke()==true)feedbackResult[message.id]=if(helpful)"Записано: полезно" else "Записано: не помогло"
                                                            }catch(cancelled:kotlinx.coroutines.CancellationException){throw cancelled}
                                                            catch(_:Exception){if(voiceOwner.value?.invoke()==true)feedbackResult[message.id]="Core не подтвердил запись. Можно повторить ту же оценку."}
                                                            finally{feedbackPending[message.id]=false}
                                                        }
                                                    }
                                                },enabled=feedbackPending[message.id]!=true&&voiceOwner.value?.invoke()==true){
                                                    Text(if(helpful)"ПОЛЕЗНО" else "НЕ ПОМОГЛО",color=Ice,fontSize=10.sp)
                                                }
                                            }
                                        }
                                        if(onCoreCorrection!=null&&messages.any{com.pitgpt.galaxy.data.remote.committedCorrectionSequence(message,it)!=null})
                                            TextButton(onClick={if(voiceOwner.value?.invoke()==true){correctionSource=message;correctionChosen=null}},
                                                enabled=feedbackPending[message.id]!=true){Text("СВЯЗАТЬ С ИСПРАВЛЕНИЕМ",color=Ice,fontSize=10.sp)}
                                        feedbackResult[message.id]?.let{Text(it,color=Muted,fontSize=10.sp)}
                                    } else TextButton(onClick=onRetryLoad,enabled=!isSending&&!isLoading){Text("ОБНОВИТЬ ИСТОРИЮ ДЛЯ ОЦЕНКИ",color=Ice,fontSize=10.sp)}
                                }
                                if(!isUser && onSpeakCoreReply!=null)TextButton(onClick={dictation?.cancel();onSpeakCoreReply(message)}){
                                    Text(if(speakingReplyId==message.id)"ОСТАНОВИТЬ ОЗВУЧКУ" else "ОЗВУЧИТЬ ЛОКАЛЬНО",color=Ice,fontSize=11.sp)
                                }
                            }
                        }
                        }
                    }
                }
            }
            val source=correctionSource
            if(source!=null&&onCoreCorrection!=null&&voiceOwner.value?.invoke()==true){
                val choices=messages.filter{com.pitgpt.galaxy.data.remote.committedCorrectionSequence(source,it)!=null}
                AlertDialog(onDismissRequest={correctionSource=null;correctionChosen=null},
                    title={Text("Связать исправление с ответом")},
                    text={Column(verticalArrangement=Arrangement.spacedBy(4.dp)){
                        Text("Выбери более позднюю свою реплику. Core запишет связь, а не изменит личность или память автоматически.")
                        LazyColumn(Modifier.heightIn(max=240.dp)){
                            items(choices,key={it.id}){choice->
                                TextButton(onClick={correctionChosen=choice}){
                                    Text((if(correctionChosen==choice)"✓ " else "")+choice.content.take(300))
                                }
                            }
                        }
                    }},
                    dismissButton={TextButton(onClick={correctionSource=null;correctionChosen=null}){Text("ОТМЕНА")}},
                    confirmButton={TextButton(onClick={
                        val chosen=correctionChosen
                        if(chosen!=null&&chosen in choices&&voiceOwner.value?.invoke()==true){
                            correctionSource=null;correctionChosen=null;feedbackPending[source.id]=true
                            feedbackScope.launch{
                                try{
                                    onCoreCorrection(source,chosen)
                                    if(voiceOwner.value?.invoke()==true)feedbackResult[source.id]="Связь с исправлением записана."
                                }catch(cancelled:kotlinx.coroutines.CancellationException){throw cancelled}
                                catch(_:Exception){if(voiceOwner.value?.invoke()==true)feedbackResult[source.id]="Core не подтвердил исправление. Можно выбрать ту же реплику снова."}
                                finally{feedbackPending[source.id]=false}
                            }
                        }
                    },enabled=correctionChosen!=null&&correctionChosen in choices){Text("СОХРАНИТЬ СВЯЗЬ")}})
            }
            attachedReport?.let{report->
                Row(horizontalArrangement=Arrangement.spacedBy(4.dp),verticalAlignment=Alignment.CenterVertically){
                    Text("Следующий ответ · проверка: "+report.workspace+" · "+report.requestedCommit.take(8),
                        color=Ice,fontSize=11.sp,modifier=Modifier.weight(1f))
                    TextButton(onClick={clearReport?.invoke()},enabled=!isSending){Text("УБРАТЬ",color=Ice,fontSize=10.sp)}
                }
            }
            attachedLessonScope?.let{scope->
                Row(horizontalArrangement=Arrangement.spacedBy(4.dp),verticalAlignment=Alignment.CenterVertically){
                    Text("Следующий ответ · урок: "+scope,color=Ice,fontSize=11.sp,modifier=Modifier.weight(1f))
                    TextButton(onClick={onClearLesson?.invoke()},enabled=!isSending){Text("УБРАТЬ",color=Ice,fontSize=10.sp)}
                }
                Text("Core проверит актуальную доступность урока и сообщит наблюдение.",color=Muted,fontSize=10.sp)
            }
            lessonOutcome?.let{Text(it,color=Ice,fontSize=11.sp)}
            speechStatus?.let{Text(it,color=Ice,fontSize=11.sp)}
            if(onToggleCoreAutoSpeech!=null){
                TextButton(onClick=onToggleCoreAutoSpeech,enabled=voiceOwner.value?.invoke()==true){
                    Text(if(autoSpeakNewCoreReplies)"АВТООЗВУЧКА: ВКЛ" else "АВТООЗВУЧКА: ВЫКЛ",color=Ice,fontSize=11.sp)
                }
            }
            if(dictation!=null){
                Row(horizontalArrangement=Arrangement.spacedBy(8.dp)){
                    TextButton(onClick={
                        if(dictation.active){dictation.finish()}
                        else if(voiceOwner.value?.invoke()==true){
                            dictationOverflow=false
                            if(voiceContext.checkSelfPermission(Manifest.permission.RECORD_AUDIO)==PackageManager.PERMISSION_GRANTED){
                                beforeDictation.value?.invoke();dictation.start()
                            } else if(dictation.available()){
                                permissionRequested=true;microphonePermission.launch(Manifest.permission.RECORD_AUDIO)
                            } else dictation.start()
                        }
                    },enabled=!isSending&&!imageSubmitting&&!dictation.finishing&&voiceOwner.value?.invoke()==true){
                        Text(if(dictation.active)"ЗАВЕРШИТЬ ДИКТОВКУ" else "ДИКТОВКА ЛОКАЛЬНО",color=Ice,fontSize=11.sp)
                    }
                    if(dictation.active)TextButton(onClick={dictation.cancel()}){Text("ОТМЕНА",color=Ice,fontSize=11.sp)}
                }
                dictation.status?.let{Text(it,color=Ice,fontSize=11.sp)}
                if(dictationOverflow)Text("Диктовка превысила лимит; исходный черновик сохранён.",color=Ice,fontSize=11.sp)
            }
            Spacer(Modifier.height(12.dp))
            Row(
                Modifier.fillMaxWidth().clip(RoundedCornerShape(18.dp))
                    .background(Color(0xFF1A2440)).padding(6.dp),
                verticalAlignment = Alignment.Bottom
            ) {
                OutlinedTextField(
                    value = draft,
                    onValueChange = { draft = it },
                    modifier = Modifier.weight(1f),
                    placeholder = { Text("Написать сообщение…", color = Muted) },
                    maxLines = 4,
                    shape = RoundedCornerShape(14.dp),
                    colors = androidx.compose.material3.OutlinedTextFieldDefaults.colors(
                        focusedTextColor = Color.White,
                        unfocusedTextColor = Color.White,
                        disabledTextColor = Color.White,
                        cursorColor = Ice,
                        focusedBorderColor = Color(0xFF8060C8),
                        unfocusedBorderColor = Color(0xFF536A9E),
                        focusedPlaceholderColor = Muted,
                        unfocusedPlaceholderColor = Muted
                    ),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                    keyboardActions = KeyboardActions(onSend = { submitDraft() }),
                    enabled = !isSending && inputAllowed
                )
                Spacer(Modifier.size(6.dp))
                Button(
                    onClick = { submitDraft() },
                    enabled = draft.isNotBlank() && !isSending && inputAllowed,
                    modifier = Modifier.height(52.dp),
                    shape = RoundedCornerShape(14.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF6578D8))
                ) { Text(if (isSending) "…" else "➤") }
            }
            sendError?.let { error ->
                Spacer(Modifier.height(6.dp))
                Text(error, color = Color(0xFFFF9B9B), fontSize = 11.sp,
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp))
            }
        }
    }
}

@Composable
private fun CharacterProfileScreen(
    profile: CharacterProfile?,
    onBack: () -> Unit,
    onSave: (CharacterProfile) -> Unit
) {
    var displayName by remember(profile?.id) { mutableStateOf(profile?.displayName.orEmpty()) }
    var description by remember(profile?.id) { mutableStateOf(profile?.description.orEmpty()) }
    var personaDefinition by remember(profile?.id) { mutableStateOf(profile?.personaDefinition.orEmpty()) }
    var avatarImageUri by remember(profile?.id) { mutableStateOf(profile?.avatarImageUri) }
    var error by remember { mutableStateOf<String?>(null) }
    val context = LocalContext.current
    val imagePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            runCatching {
                context.contentResolver.takePersistableUriPermission(
                    uri,
                    android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION
                )
            }.onSuccess {
                avatarImageUri = uri.toString()
                error = null
            }.onFailure {
                error = "Не удалось сохранить доступ к изображению. Выбери другой файл."
            }
        }
    }

    Box(
        Modifier.fillMaxSize().background(
            Brush.verticalGradient(listOf(Color(0xFF111A35), Night, Color(0xFF100D25)))
        )
    ) {
        Column(
            Modifier.fillMaxSize().padding(horizontal = 18.dp, vertical = 14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = onBack) { Text("‹  НАЗАД", color = Ice) }
                Spacer(Modifier.weight(1f))
                Text("ПРОФИЛЬ", color = Color.White, fontSize = 17.sp,
                    fontWeight = FontWeight.SemiBold, letterSpacing = 1.sp)
            }
            if (profile == null) {
                Text("Профиль пока недоступен. Вернись назад и повтори загрузку.",
                    color = Color(0xFFFF9B9B), fontSize = 14.sp)
            } else {
                Text("Эти настройки принадлежат персонажу и сохраняются локально.",
                    color = Muted, fontSize = 13.sp, lineHeight = 19.sp)
                OutlinedTextField(
                    value = displayName,
                    onValueChange = { displayName = it; error = null },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("Имя персонажа") },
                    singleLine = true,
                    colors = androidx.compose.material3.OutlinedTextFieldDefaults.colors(
                        focusedTextColor = Color.White, unfocusedTextColor = Color.White,
                        focusedLabelColor = Ice, unfocusedLabelColor = Muted,
                        focusedBorderColor = Ice, unfocusedBorderColor = Color(0xFF536A9E)
                    )
                )
                OutlinedTextField(
                    value = description,
                    onValueChange = { description = it; error = null },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("Краткое описание") },
                    minLines = 2, maxLines = 3,
                    colors = androidx.compose.material3.OutlinedTextFieldDefaults.colors(
                        focusedTextColor = Color.White, unfocusedTextColor = Color.White,
                        focusedLabelColor = Ice, unfocusedLabelColor = Muted,
                        focusedBorderColor = Ice, unfocusedBorderColor = Color(0xFF536A9E)
                    )
                )
                Row(verticalAlignment = Alignment.CenterVertically) {
                    AvatarPortrait(
                        avatarId = profile.avatarId,
                        modifier = Modifier.size(76.dp),
                        imageUri = avatarImageUri
                    )
                    Spacer(Modifier.size(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text("АВАТАР ГАЛАКТИКИ", color = Ice, fontSize = 11.sp,
                            fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
                        Text(
                            if (avatarImageUri != null) "Пользовательское изображение"
                            else avatarVisualSpec(profile.avatarId ?: "avatar.cosmic").title,
                            color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.SemiBold
                        )
                        Text("Изображение будет использоваться в главном экране и списке персонажей.",
                            color = Muted, fontSize = 11.sp, lineHeight = 15.sp)
                    }
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextButton(onClick = { imagePicker.launch(arrayOf("image/*")) }) {
                        Text("ВЫБРАТЬ ИЗОБРАЖЕНИЕ", color = Ice, fontSize = 11.sp)
                    }
                    if (avatarImageUri != null) {
                        TextButton(onClick = { avatarImageUri = null }) {
                            Text("УБРАТЬ", color = Color(0xFFFF9B9B), fontSize = 11.sp)
                        }
                    }
                }
                OutlinedTextField(
                    value = personaDefinition,
                    onValueChange = { personaDefinition = it; error = null },
                    modifier = Modifier.fillMaxWidth().weight(1f),
                    label = { Text("Личность и инструкции персонажа") },
                    minLines = 5,
                    colors = androidx.compose.material3.OutlinedTextFieldDefaults.colors(
                        focusedTextColor = Color.White, unfocusedTextColor = Color.White,
                        focusedLabelColor = Ice, unfocusedLabelColor = Muted,
                        focusedBorderColor = Ice, unfocusedBorderColor = Color(0xFF536A9E)
                    )
                )
                error?.let { Text(it, color = Color(0xFFFF9B9B), fontSize = 12.sp) }
                Button(
                    onClick = {
                        val name = displayName.trim()
                        val shortDescription = description.trim()
                        val persona = personaDefinition.trim()
                        if (name.isEmpty()) {
                            error = "Укажи имя персонажа."
                        } else if (persona.isEmpty()) {
                            error = "Опиши личность и инструкции персонажа."
                        } else {
                            onSave(profile.copy(
                                displayName = name,
                                description = shortDescription,
                                personaDefinition = persona,
                                avatarImageUri = avatarImageUri
                            ))
                        }
                    },
                    modifier = Modifier.fillMaxWidth().height(52.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF6578D8)),
                    shape = RoundedCornerShape(16.dp)
                ) { Text("СОХРАНИТЬ ПРОФИЛЬ", fontWeight = FontWeight.Bold) }
            }
        }
    }
}


@Composable
private fun CharacterListScreen(
    characters: List<CharacterProfile>,
    activeCharacterId: String,
    onBack: () -> Unit,
    onCreate: () -> Unit,
    onEdit: (CharacterProfile) -> Unit,
    onDelete: (CharacterProfile) -> Unit,
    onSelect: (CharacterProfile) -> Unit
) {
    Box(
        Modifier.fillMaxSize().background(
            Brush.verticalGradient(listOf(Color(0xFF111A35), Night, Color(0xFF100D25)))
        )
    ) {
        var pendingDelete by remember { mutableStateOf<CharacterProfile?>(null) }
        Column(
            Modifier.fillMaxSize().padding(horizontal = 18.dp, vertical = 14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = onBack) { Text("‹  НАЗАД", color = Ice) }
                Spacer(Modifier.weight(1f))
                Text("ПЕРСОНАЖИ", color = Color.White, fontSize = 17.sp,
                    fontWeight = FontWeight.SemiBold, letterSpacing = 1.sp)
            }
            Text("У каждого персонажа своя личность и отдельная история диалога.",
                color = Muted, fontSize = 13.sp, lineHeight = 19.sp)
            LazyColumn(
                modifier = Modifier.weight(1f).fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                items(characters, key = { it.id }) { character ->
                    val selected = character.id == activeCharacterId
                    Column(
                        Modifier.fillMaxWidth().clip(RoundedCornerShape(18.dp))
                            .background(if (selected) Color(0xFF29385F) else Color(0xAA18213B))
                            .border(1.dp, if (selected) Color(0xFF8DAEFF) else Color(0x334F6598),
                                RoundedCornerShape(18.dp))
                            .padding(15.dp)
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            AvatarPortrait(
                                avatarId = character.avatarId,
                                modifier = Modifier.size(52.dp),
                                imageUri = character.avatarImageUri
                            )
                            Spacer(Modifier.size(12.dp))
                            Column(Modifier.weight(1f)) {
                                Text(character.displayName, color = Color.White, fontSize = 17.sp,
                                    fontWeight = FontWeight.SemiBold)
                                if (character.description.isNotBlank()) {
                                    Spacer(Modifier.height(4.dp))
                                    Text(character.description, color = Muted, fontSize = 12.sp,
                                        lineHeight = 17.sp, maxLines = 2)
                                }
                            }
                            if (selected) Text("АКТИВЕН", color = Color(0xFF9EDCCB),
                                fontSize = 9.sp, fontWeight = FontWeight.Bold)
                            else if (character.isBuiltIn) Text("ВСТРОЕННЫЙ", color = Ice,
                                fontSize = 9.sp)
                        }
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            if (!selected) {
                                TextButton(onClick = { onSelect(character) }) {
                                    Text("ВЫБРАТЬ", color = Ice)
                                }
                            }
                            if (!character.isBuiltIn) {
                                Spacer(Modifier.weight(1f))
                                TextButton(onClick = { onEdit(character) }) { Text("ИЗМЕНИТЬ", color = Ice) }
                                TextButton(onClick = { pendingDelete = character }) {
                                    Text("УДАЛИТЬ", color = Color(0xFFFF9B9B))
                                }
                            }
                        }
                    }
                }
            }
            Button(
                onClick = onCreate,
                modifier = Modifier.fillMaxWidth().height(52.dp),
                colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF6578D8)),
                shape = RoundedCornerShape(16.dp)
            ) { Text("＋  СОЗДАТЬ ПЕРСОНАЖА", fontWeight = FontWeight.Bold) }
        }
        pendingDelete?.let { character ->
            AlertDialog(
                onDismissRequest = { pendingDelete = null },
                title = { Text("Удалить персонажа?") },
                text = { Text("Профиль «" + character.displayName + "» будет удалён. История диалога останется в локальной базе.") },
                confirmButton = {
                    TextButton(onClick = { onDelete(character); pendingDelete = null }) {
                        Text("УДАЛИТЬ", color = Color(0xFFFF7777))
                    }
                },
                dismissButton = {
                    TextButton(onClick = { pendingDelete = null }) { Text("ОТМЕНА") }
                }
            )
        }
    }
}

@Composable
private fun CharacterEditorScreen(
    initialProfile: CharacterProfile?,
    title: String,
    saveLabel: String,
    errorMessage: String?,
    onBack: () -> Unit,
    onSave: (CharacterProfile) -> Unit
) {
    var displayName by remember(initialProfile?.id) { mutableStateOf(initialProfile?.displayName.orEmpty()) }
    var description by remember(initialProfile?.id) { mutableStateOf(initialProfile?.description.orEmpty()) }
    var personaDefinition by remember(initialProfile?.id) { mutableStateOf(initialProfile?.personaDefinition.orEmpty()) }
    var avatarId by remember(initialProfile?.id) { mutableStateOf(initialProfile?.avatarId ?: "avatar.cosmic") }
    var voiceId by remember(initialProfile?.id) { mutableStateOf(initialProfile?.voiceId ?: "coral") }
    var avatarImageUri by remember(initialProfile?.id) { mutableStateOf(initialProfile?.avatarImageUri) }
    val context = LocalContext.current
    var error by remember { mutableStateOf<String?>(null) }
    val imagePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            runCatching {
                context.contentResolver.takePersistableUriPermission(
                    uri,
                    android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION
                )
            }.onSuccess { avatarImageUri = uri.toString() }
                .onFailure { error = "Не удалось сохранить доступ к изображению. Выбери другой файл." }
        }
    }

    Box(
        Modifier.fillMaxSize().background(
            Brush.verticalGradient(listOf(Color(0xFF111A35), Night, Color(0xFF100D25)))
        )
    ) {
        Column(
            Modifier.fillMaxSize().padding(horizontal = 18.dp, vertical = 14.dp),
            verticalArrangement = Arrangement.spacedBy(9.dp)
        ) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = onBack) { Text("‹  НАЗАД", color = Ice) }
                Spacer(Modifier.weight(1f))
                Text(title, color = Color.White, fontSize = 17.sp,
                    fontWeight = FontWeight.SemiBold, letterSpacing = 1.sp)
            }
            Text("Имя и описание будут видны в списке. Инструкции задают основу личности персонажа.",
                color = Muted, fontSize = 13.sp, lineHeight = 19.sp)
            OutlinedTextField(
                value = displayName,
                onValueChange = { displayName = it; error = null },
                modifier = Modifier.fillMaxWidth(),
                label = { Text("Имя персонажа") },
                singleLine = true,
                colors = androidx.compose.material3.OutlinedTextFieldDefaults.colors(
                    focusedTextColor = Color.White, unfocusedTextColor = Color.White,
                    focusedLabelColor = Ice, unfocusedLabelColor = Muted,
                    focusedBorderColor = Ice, unfocusedBorderColor = Color(0xFF536A9E)
                )
            )
            OutlinedTextField(
                value = description,
                onValueChange = { description = it },
                modifier = Modifier.fillMaxWidth(),
                label = { Text("Краткое описание") },
                minLines = 2, maxLines = 2,
                colors = androidx.compose.material3.OutlinedTextFieldDefaults.colors(
                    focusedTextColor = Color.White, unfocusedTextColor = Color.White,
                    focusedLabelColor = Ice, unfocusedLabelColor = Muted,
                    focusedBorderColor = Ice, unfocusedBorderColor = Color(0xFF536A9E)
                )
            )
            Row(verticalAlignment = Alignment.CenterVertically) {
                AvatarPortrait(avatarId = avatarId, modifier = Modifier.size(76.dp), imageUri = avatarImageUri)
                Spacer(Modifier.size(12.dp))
                Column(Modifier.weight(1f)) {
                    Text("ПРЕДПРОСМОТР АВАТАРА", color = Ice, fontSize = 11.sp,
                        fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
                    Text(avatarVisualSpec(avatarId).title, color = Color.White, fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold)
                    Text(avatarVisualSpec(avatarId).description, color = Muted, fontSize = 11.sp,
                        lineHeight = 15.sp)
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { imagePicker.launch(arrayOf("image/*")) }) {
                    Text("ВЫБРАТЬ ИЗОБРАЖЕНИЕ", color = Ice, fontSize = 11.sp)
                }
                if (avatarImageUri != null) {
                    TextButton(onClick = { avatarImageUri = null }) {
                        Text("УБРАТЬ", color = Color(0xFFFF9B9B), fontSize = 11.sp)
                    }
                }
            }
            Text("ВНЕШНОСТЬ АВАТАРА", color = Ice, fontSize = 11.sp,
                fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
            PresetChoiceRow(
                selectedId = avatarId,
                options = listOf(
                    "avatar.cosmic" to "Космос",
                    "avatar.cyber" to "Кибер",
                    "avatar.minimal" to "Минимал"
                ),
                onSelect = { avatarId = it }
            )
            Text("ГОЛОС ПЕРСОНАЖА", color = Ice, fontSize = 11.sp,
                fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
            PresetChoiceRow(
                selectedId = voiceId,
                options = listOf(
                    "coral" to "Тёплый",
                    "shimmer" to "Спокойный",
                    "alloy" to "Нейтральный"
                ),
                onSelect = { voiceId = it }
            )
            Text("Аватар уже отображается в интерфейсе. Голосовой пресет задаёт голос ответа в голосовом режиме.",
                color = Muted, fontSize = 11.sp, lineHeight = 15.sp)
            OutlinedTextField(
                value = personaDefinition,
                onValueChange = { personaDefinition = it; error = null },
                modifier = Modifier.fillMaxWidth().weight(1f),
                label = { Text("Личность и инструкции персонажа") },
                minLines = 3,
                colors = androidx.compose.material3.OutlinedTextFieldDefaults.colors(
                    focusedTextColor = Color.White, unfocusedTextColor = Color.White,
                    focusedLabelColor = Ice, unfocusedLabelColor = Muted,
                    focusedBorderColor = Ice, unfocusedBorderColor = Color(0xFF536A9E)
                )
            )
            errorMessage?.let { Text(it, color = Color(0xFFFF9B9B), fontSize = 12.sp) }
            error?.let { Text(it, color = Color(0xFFFF9B9B), fontSize = 12.sp) }
            Button(
                onClick = {
                    val name = displayName.trim()
                    val persona = personaDefinition.trim()
                    if (name.isEmpty()) error = "Укажи имя персонажа."
                    else if (persona.isEmpty()) error = "Опиши личность и инструкции персонажа."
                    else onSave(
                        (initialProfile ?: CharacterProfile(
                            id = "",
                            displayName = name,
                            description = description.trim(),
                            personaDefinition = persona
                        )).copy(
                            displayName = name,
                            description = description.trim(),
                            personaDefinition = persona,
                            avatarId = avatarId,
                            voiceId = voiceId,
                            isBuiltIn = initialProfile?.isBuiltIn ?: false,
                            avatarImageUri = avatarImageUri
                        )
                    )
                },
                modifier = Modifier.fillMaxWidth().height(52.dp),
                colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF6578D8)),
                shape = RoundedCornerShape(16.dp)
            ) { Text(saveLabel, fontWeight = FontWeight.Bold) }
        }
    }
}

@Composable
private fun PresetChoiceRow(
    selectedId: String,
    options: List<Pair<String, String>>,
    onSelect: (String) -> Unit
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(4.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        options.forEach { (id, label) ->
            val selected = id == selectedId
            TextButton(
                onClick = { onSelect(id) },
                modifier = Modifier.weight(1f),
                colors = ButtonDefaults.textButtonColors(
                    contentColor = if (selected) Color.White else Muted
                )
            ) {
                Text(
                    label,
                    fontSize = 11.sp,
                    fontWeight = if (selected) FontWeight.Bold else FontWeight.Normal
                )
            }
        }
    }
}


@Composable
private fun StatusLine(title: String, detail: String, dot: Color) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(8.dp).background(dot, CircleShape))
        Spacer(Modifier.size(12.dp))
        Column {
            Text(title, color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.Medium)
            Text(detail, color = Muted, fontSize = 11.sp)
        }
    }
}
