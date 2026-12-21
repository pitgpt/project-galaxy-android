package com.pitgpt.galaxy.ui

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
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
import com.pitgpt.galaxy.data.remote.stableLilaConversationId
import io.github.jan.supabase.auth.status.SessionStatus
import kotlinx.coroutines.CancellationException
import java.security.MessageDigest
import java.util.UUID

internal fun isCoreTextConfigured(baseUrl: String): Boolean =
    HttpLilaTurnProvider(baseUrl, null).isConfigured

private fun digest(value: String): String =
    MessageDigest.getInstance("SHA-256").digest(value.toByteArray(Charsets.UTF_8))
        .joinToString("") { "%02x".format(it.toInt() and 0xff) }

@Composable
internal fun CoreTextConversation(
    characterName: String,
    characterId: String,
    ownerId: String,
    auth: SupabaseAuthService,
    onBack: () -> Unit
) {
    val context = LocalContext.current.applicationContext
    val conversationId = remember(ownerId, characterId) {
        stableLilaConversationId(digest(ownerId).take(32), characterId)
    }
    val provider = remember(auth, ownerId) {
        HttpLilaTurnProvider(BuildConfig.GALAXY_API_BASE_URL, object : GalaxyAccessTokenProvider {
            override suspend fun accessToken(): String? {
                val snapshot = auth.sessionStatus.value as? SessionStatus.Authenticated ?: return null
                return snapshot.session.accessToken.takeIf { snapshot.session.user?.id == ownerId }
            }
        })
    }
    val messages = remember(conversationId) { mutableStateListOf<ConversationMessage>() }
    val attempts = remember(context) { context.getSharedPreferences("galaxy_core_attempts", Context.MODE_PRIVATE) }
    var loadError by remember(conversationId) { mutableStateOf<String?>(null) }
    var reload by remember(conversationId) { mutableStateOf(0) }
    var loading by remember(conversationId) { mutableStateOf(true) }
    var displayModel by remember(conversationId) { mutableStateOf<String?>(null) }

    fun currentOwnerMatches(): Boolean =
        (auth.sessionStatus.value as? SessionStatus.Authenticated)?.session?.user?.id == ownerId

    LaunchedEffect(conversationId, reload) {
        loading = true
        loadError = null
        try {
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

    ConversationScreen(
        characterName = characterName,
        messages = messages,
        isLoading = loading,
        loadError = loadError,
        onRetryLoad = { reload += 1 },
        onBack = onBack,
        inputAllowed = !loading && loadError == null,
        statusLabel = displayModel?.let { "LILA CORE · $it" } ?: "ТЕКСТОВЫЙ ДИАЛОГ · LILA CORE",
        onSend = { text ->
            if (!currentOwnerMatches()) throw GalaxyApiException(401, "Сеанс Galaxy изменился. Войди снова.")
            val fingerprint = digest("$conversationId\u0000$text")
            val previous = attempts.getString(fingerprint, null)
            val requestId = previous ?: UUID.randomUUID().toString().also {
                if (!attempts.edit().putString(fingerprint, it).commit()) {
                    throw GalaxyApiException(null, "Не удалось сохранить идентификатор отправки. Запрос не отправлен.")
                }
            }
            val result = provider.sendTurn(conversationId, text, requestId)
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
    )
}
