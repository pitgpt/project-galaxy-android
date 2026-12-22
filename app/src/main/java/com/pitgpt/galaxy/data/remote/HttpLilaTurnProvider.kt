package com.pitgpt.galaxy.data.remote

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.util.UUID

data class LilaLessonObservation(val lessonId:String,val revision:Long,val scope:String,val format:String,val matched:Boolean)

internal data class LilaRoutePresentation(val actual:String,val fallbackNotice:String?)
private fun safeRoutePart(value:String)=buildString{
    value.take(256).forEach{c->if(c.isISOControl()||c.category==CharCategory.FORMAT)append("\\u"+c.code.toString(16).padStart(4,'0'))else append(c)}
}
private fun routeLabel(provider:String?,model:String?):String?{
    if(provider==null||model==null)return null
    return "${safeRoutePart(provider)} · ${safeRoutePart(model)}"
}
internal fun routePresentation(provider:String?,model:String?,used:Boolean,fromProvider:String?,fromModel:String?,reason:String?):LilaRoutePresentation?{
    val actual=routeLabel(provider,model) ?: return null
    val fallback=if(used){
        val from=routeLabel(fromProvider,fromModel) ?: return null
        val explanation=when(reason){
            "primary_connection_unavailable"->"нет соединения с основной моделью"
            "primary_provider_unavailable"->"основной провайдер недоступен"
            else->return null
        }
        "Резервная модель: вместо $from ($explanation)."
    }else null
    return LilaRoutePresentation(actual,fallback)
}

data class LilaTurnResult(
    val conversationId: String,
    val text: String,
    val providerId: String?,
    val modelId: String?,
    val fallbackUsed: Boolean = false,
    val fallbackFromProviderId: String? = null,
    val fallbackFromModelId: String? = null,
    val fallbackReason: String? = null,
    val lessonObservation:LilaLessonObservation?=null
) {
    internal val routePresentation get()=routePresentation(providerId,modelId,fallbackUsed,fallbackFromProviderId,fallbackFromModelId,fallbackReason)
    val displayModel: String
        get() = listOfNotNull(providerId, modelId)
            .map(::safeRoutePart).joinToString(" · ")
            .take(96)
            .ifBlank { "модель не указана" }
}

data class LilaModelSelection(val providerId: String, val modelId: String) {
    val displayLabel: String get() = "$providerId · $modelId".take(96)
}

data class LilaHistoryMessage(
    val sequence: Long,
    val role: String,
    val content: String,
    val createdAtEpochMillis: Long,
    val providerId: String? = null,
    val modelId: String? = null,
    val fallbackUsed: Boolean = false,
    val fallbackFromProviderId: String? = null,
    val fallbackFromModelId: String? = null,
    val fallbackReason: String? = null
) {
    internal val routePresentation get()=if(role=="assistant")routePresentation(providerId,modelId,fallbackUsed,fallbackFromProviderId,fallbackFromModelId,fallbackReason)else null
    val displayModelLabel: String?
        get() = listOfNotNull(providerId, modelId)
            .map(::safeRoutePart).joinToString(" · ")
            .take(96)
            .takeIf { it.isNotBlank() }
}

enum class LilaTurnStatus {
    PENDING,
    OUTCOME_UNKNOWN,
    COMPLETED,
    NOT_FOUND
}

data class LilaTurnReconciliation(
    val status: LilaTurnStatus,
    val result: LilaTurnResult? = null
)

private fun LilaTurnReconciliation?.hasUnresolvedOutcome(): Boolean =
    this?.status == LilaTurnStatus.PENDING ||
        this?.status == LilaTurnStatus.OUTCOME_UNKNOWN

/**
 * Stable across Galaxy and Desktop for the same authenticated owner partition
 * and character. This is an identifier, not an authentication credential.
 */
internal fun stableLilaConversationId(ownerKey: String, characterId: String): String {
    require(ownerKey.isNotBlank() && ownerKey.length <= 128)
    require(characterId.isNotBlank() && characterId.length <= 128)
    val digest = MessageDigest.getInstance("SHA-256")
        .digest("lila-conversation-v1\u0000$ownerKey\u0000$characterId".toByteArray(Charsets.UTF_8))
    val uuidBytes = digest.copyOfRange(0, 16)
    uuidBytes[6] = ((uuidBytes[6].toInt() and 0x0f) or 0x50).toByte()
    uuidBytes[8] = ((uuidBytes[8].toInt() and 0x3f) or 0x80).toByte()
    val buffer = ByteBuffer.wrap(uuidBytes)
    return UUID(buffer.long, buffer.long).toString()
}

/**
 * Authenticated Galaxy -> Lila Core text-turn client.
 *
 * Provider credentials stay on the backend. The Android client sends only the
 * Supabase access token and the conversation turn; it never receives model API keys.
 */
class HttpLilaTurnProvider(
    baseUrl: String,
    private val accessTokenProvider: GalaxyAccessTokenProvider?,
    private val connectTimeoutMillis: Int = 10_000,
    private val readTimeoutMillis: Int = 125_000,
    private val connectionFactory: (URL) -> HttpURLConnection = {
        it.openConnection() as HttpURLConnection
    }
) {
    private val normalizedBaseUrl = baseUrl.trim().trimEnd('/')
    private val parsedUri: URI? = runCatching { URI(normalizedBaseUrl) }.getOrNull()
    private val host = parsedUri?.host?.lowercase()
    private val configurationError: String? = when {
        parsedUri == null -> "Galaxy API base URL is invalid"
        host.isNullOrBlank() -> "Galaxy API base URL must include a host"
        parsedUri.userInfo != null || parsedUri.query != null || parsedUri.fragment != null ->
            "Galaxy API base URL must not contain credentials, query parameters, or fragments"
        parsedUri.port != -1 && parsedUri.port !in 1..65535 ->
            "Galaxy API base URL port is invalid"
        parsedUri.scheme == "https" -> null
        parsedUri.scheme == "http" && host in setOf("127.0.0.1", "10.0.2.2", "localhost") -> null
        else -> "Galaxy API base URL must use HTTPS except for exact local development hosts"
    }
    val isConfigured: Boolean =
        configurationError == null && host?.endsWith(".invalid") == false

    init {
        require(connectTimeoutMillis > 0 && readTimeoutMillis > 0)
    }

    suspend fun sendTurn(conversationId: String, message: String, idempotencyKey: String,
                         expectedRoute: LilaModelSelection? = null, lessonScope:String?=null,
                         reportReviewId:String?=null): LilaTurnResult =
        withContext(Dispatchers.IO) {
            require(conversationId.isNotBlank() && conversationId.length <= 128)
            require(message.isNotBlank() && message.length <= 12_000)
            require(runCatching { UUID.fromString(idempotencyKey) }.isSuccess)
            if (expectedRoute != null && (!safeRouteId(expectedRoute.providerId,64) || !safeRouteId(expectedRoute.modelId,256))) {
                throw GalaxyApiException(422,"Некорректный выбор модели. Запрос не отправлен.",requestNotSent=true)
            }

            if(lessonScope!=null&&!Regex("[a-zA-Z0-9._-]{1,96}").matches(lessonScope))
                throw GalaxyApiException(422,"Некорректная область урока. Запрос не отправлен.",requestNotSent=true)
            if(reportReviewId!=null&&!runCatching{UUID.fromString(reportReviewId).toString()==reportReviewId}.getOrDefault(false))
                throw GalaxyApiException(422,"Некорректный ID проверки. Запрос не отправлен.",requestNotSent=true)


            configurationError?.let { error ->
                throw GalaxyApiException(null, error)
            }
            if (!isConfigured) {
                throw GalaxyApiException(null, "Сервер Lila не настроен в этой сборке Galaxy.")
            }

            val token = try {
                accessTokenProvider?.accessToken()?.takeIf { it.isNotBlank() }
            } catch (exception: CancellationException) {
                throw exception
            } catch (exception: Exception) {
                throw GalaxyApiException(null, "Не удалось проверить авторизацию Galaxy.")
            }
            if (token == null) {
                throw GalaxyApiException(401, "Войди в аккаунт Galaxy, чтобы отправить сообщение Лиле.")
            }

            if (expectedRoute != null) requireExpectedRouteCapability(token)

            val connection = try {
                connectionFactory(URL("$normalizedBaseUrl/v1/lila/turns"))
            } catch (exception: CancellationException) {
                throw exception
            } catch (exception: Exception) {
                throw GalaxyApiException(null, "Не удалось подключиться к сервису Galaxy.")
            }

            var requestBytes: ByteArray? = null
            var requestMayHaveReachedCore = false
            try {
                connection.requestMethod = "POST"
                connection.instanceFollowRedirects = false
                connection.connectTimeout = connectTimeoutMillis
                connection.readTimeout = readTimeoutMillis
                connection.useCaches = false
                connection.doInput = true
                connection.doOutput = true
                connection.setRequestProperty("Accept", "application/json")
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                connection.setRequestProperty("Authorization", "Bearer $token")
                connection.setRequestProperty("Idempotency-Key", idempotencyKey)
                val body = JSONObject()
                    .put("conversation_id", conversationId)
                    .put("message", message)
                if(expectedRoute!=null) body.put("expected_route",JSONObject()
                    .put("provider_id",expectedRoute.providerId).put("model_id",expectedRoute.modelId))
                if(lessonScope!=null)body.put("lesson_scope",lessonScope)
                if(reportReviewId!=null)body.put("report_review_id",reportReviewId)
                requestBytes = body.toString().toByteArray(Charsets.UTF_8)
                connection.setFixedLengthStreamingMode(requestBytes.size)
                connection.executeCancellable {
                    connection.outputStream.use { output ->
                        // Once the request stream is acquired, a partial write may already
                        // have reached Core; reconcile by idempotency key if the write fails.
                        requestMayHaveReachedCore = true
                        output.write(requestBytes)
                    }
                }

                val status = connection.executeCancellable { connection.responseCode }
                if (status !in 200..299) {
                    val retrySafe = connection.getHeaderField("X-Lila-Retry-Safe")
                        ?.trim()
                        ?.equals("true", ignoreCase = true) == true
                    val outcomeUnknown = connection.getHeaderField("X-Lila-Outcome-Unknown")
                        ?.trim()
                        ?.equals("true", ignoreCase = true) == true
                    val routeMismatch = expectedRoute != null && status == 409 &&
                        connection.getHeaderField("X-Lila-Route-Mismatch")?.trim()?.equals("true",ignoreCase=true)==true
                    val message = when {
                        routeMismatch -> "Выбор провайдера или модели изменился. Core не отправил запрос модели; подтверди выбор снова."
                        retrySafe ->
                            "Не удалось установить соединение с выбранной моделью до отправки запроса. Повтор безопасен."
                        outcomeUnknown ->
                            OUTCOME_UNKNOWN_MESSAGE
                        else -> safeMessageFor(status)
                    }
                    val originalError = GalaxyApiException(status, message, routeMismatch=routeMismatch,requestNotSent=routeMismatch || retrySafe)
                    if (requestMayHaveReachedCore && !retrySafe &&
                        (outcomeUnknown || status in 500..599)
                    ) {
                        connection.disconnect()
                        val reconciliation = reconcileTurnResultBlocking(
                            conversationId, idempotencyKey, token
                        )
                        if (reconciliation?.status == LilaTurnStatus.COMPLETED) {
                            return@withContext confirmExpectedRoute(reconciliation.result!!,expectedRoute,lessonScope)
                        }
                        if (reconciliation.hasUnresolvedOutcome()) {
                            throw GalaxyApiException(status, OUTCOME_UNKNOWN_MESSAGE)
                        }
                    }
                    throw originalError
                }

                val responseText = connection.executeCancellable { readBounded(connection.inputStream) }
                val payload = try {
                    JSONObject(responseText)
                } catch (exception: Exception) {
                    throw GalaxyApiException(null, "Сервис Lila вернул некорректный ответ.")
                }

                val responseConversationId = payload.optString("conversation_id", "")
                if (responseConversationId != conversationId) {
                    throw GalaxyApiException(null, "Сервис Lila вернул ответ для другого диалога.")
                }
                val assistantText = payload.optString("text", "")
                if (assistantText.isBlank() || assistantText.length > MAX_ASSISTANT_TEXT_CHARS) {
                    throw GalaxyApiException(null, "Сервис Lila вернул пустой или слишком длинный ответ.")
                }

                val providerId = optionalString(payload, "provider_id", 64)
                val modelId = optionalString(payload, "model_id", 256)
                val fallback = parseFallbackDisclosure(payload, "assistant", providerId, modelId)
                confirmExpectedRoute(LilaTurnResult(
                    conversationId = responseConversationId,
                    text = assistantText,
                    providerId = providerId,
                    modelId = modelId,
                    fallbackUsed = fallback.used,
                    fallbackFromProviderId = fallback.fromProviderId,
                    fallbackFromModelId = fallback.fromModelId,
                    fallbackReason = fallback.reason,
                    lessonObservation=parseLessonObservation(payload)
                ),expectedRoute,lessonScope)
            } catch (exception: GalaxyApiException) {
                if (requestMayHaveReachedCore && exception.httpStatus == null) {
                    val reconciliation = reconcileTurnResultBlocking(
                        conversationId, idempotencyKey, token
                    )
                    if (reconciliation?.status == LilaTurnStatus.COMPLETED) {
                        return@withContext confirmExpectedRoute(reconciliation.result!!,expectedRoute,lessonScope)
                    }
                    if (reconciliation.hasUnresolvedOutcome()) {
                        throw GalaxyApiException(null, OUTCOME_UNKNOWN_MESSAGE)
                    }
                }
                throw exception
            } catch (exception: CancellationException) {
                throw exception
            } catch (exception: Exception) {
                if (requestMayHaveReachedCore) {
                    val reconciliation = reconcileTurnResultBlocking(
                        conversationId, idempotencyKey, token
                    )
                    if (reconciliation?.status == LilaTurnStatus.COMPLETED) {
                        return@withContext confirmExpectedRoute(reconciliation.result!!,expectedRoute,lessonScope)
                    }
                    if (reconciliation.hasUnresolvedOutcome()) {
                        throw GalaxyApiException(null, OUTCOME_UNKNOWN_MESSAGE)
                    }
                }
                throw GalaxyApiException(null, "Не удалось получить ответ от Lila Core.")
            } finally {
                requestBytes?.fill(0)
                connection.disconnect()
            }
        }

    private fun safeRouteId(value:String,max:Int):Boolean =
        value.isNotBlank() && value.length<=max && value.none{it.isISOControl()}

    private fun confirmExpectedRoute(result:LilaTurnResult,expected:LilaModelSelection?,lessonScope:String?):LilaTurnResult {
        if(result.lessonObservation!=null&&result.lessonObservation.scope!=lessonScope)
            throw GalaxyApiException(null,"Core вернул наблюдение другого урока. Исходный ключ сохранён.")
        if(expected!=null && (result.providerId!=expected.providerId || result.modelId!=expected.modelId || result.fallbackUsed))
            throw GalaxyApiException(null,"Core не подтвердил точный маршрут ответа. Исходный ключ запроса сохранён.")
        return result
    }

    private fun parseLessonObservation(payload:JSONObject):LilaLessonObservation? {
        if(!payload.has("chat_lesson_observation")||payload.isNull("chat_lesson_observation"))return null
        fun invalid():Nothing=throw GalaxyApiException(null,"Core вернул некорректное наблюдение урока.")
        val row=payload.optJSONObject("chat_lesson_observation") ?: invalid()
        val id=row.opt("lesson_id") as? String ?: invalid()
        if(!runCatching{UUID.fromString(id).toString()==id}.getOrDefault(false))invalid()
        val rev=when(val value=row.opt("revision")){is Int->value.toLong();is Long->value;else->invalid()}
        val scope=row.opt("scope") as? String ?: invalid()
        val format=row.opt("response_format") as? String ?: invalid()
        val matched=row.opt("observed_matches_format") as? Boolean ?: invalid()
        if(rev<1||!Regex("[a-zA-Z0-9._-]{1,96}").matches(scope)||format !in setOf("single_line","bullet_list"))invalid()
        return LilaLessonObservation(id,rev,scope,format,matched)
    }

    private suspend fun requireExpectedRouteCapability(token:String) {
        val connection=try{
            connectionFactory(URL("$normalizedBaseUrl/v1/lila/turn-route-capabilities"))
        }catch(cancelled:CancellationException){throw cancelled}
        catch(_:Exception){throw GalaxyApiException(null,"Не удалось проверить точный маршрут. Запрос не отправлен.",requestNotSent=true)}
        try{
            connection.requestMethod="GET"
            connection.instanceFollowRedirects=false
            connection.connectTimeout=connectTimeoutMillis
            connection.readTimeout=connectTimeoutMillis
            connection.useCaches=false
            connection.doInput=true
            connection.doOutput=false
            connection.setRequestProperty("Accept","application/json")
            connection.setRequestProperty("Authorization","Bearer $token")
            val status=connection.executeCancellable{connection.responseCode}
            if(status !in 200..299 || JSONObject(connection.executeCancellable{readBounded(connection.inputStream,4096)})
                    .optString("expected_owner_route")!="v1")
                throw GalaxyApiException(status,"Core не подтвердил поддержку точного маршрута. Запрос не отправлен.",requestNotSent=true)
        }catch(cancelled:CancellationException){throw cancelled}
        catch(error:GalaxyApiException){throw error}
        catch(_:Exception){throw GalaxyApiException(null,"Не удалось проверить точный маршрут. Запрос не отправлен.",requestNotSent=true)}
        finally{connection.disconnect()}
    }

    /**
     * Reads the durable result of an earlier turn without issuing another model request.
     * Used after process recreation to reconcile locally persisted pending messages.
     */
    suspend fun getTurnStatus(
        conversationId: String,
        idempotencyKey: String
    ): LilaTurnReconciliation? = withContext(Dispatchers.IO) {
        if (runCatching { UUID.fromString(conversationId) }.isFailure ||
            runCatching { UUID.fromString(idempotencyKey) }.isFailure
        ) {
            throw GalaxyApiException(422, "Идентификатор запроса Lila некорректен.")
        }
        configurationError?.let { error -> throw GalaxyApiException(null, error) }
        if (!isConfigured) {
            throw GalaxyApiException(null, "Сервер Lila не настроен в этой сборке Galaxy.")
        }
        val token = try {
            accessTokenProvider?.accessToken()?.takeIf { it.isNotBlank() }
        } catch (exception: CancellationException) {
            throw exception
        } catch (exception: Exception) {
            throw GalaxyApiException(null, "Не удалось проверить авторизацию Galaxy.")
        }
        if (token == null) {
            throw GalaxyApiException(401, "Войди в аккаунт Galaxy, чтобы восстановить ответ Лилы.")
        }
        reconcileTurnResultBlocking(conversationId, idempotencyKey, token)
    }

    /**
     * Fetch a previously committed response by its idempotency key. This never
     * sends a new model request. A pending reservation remains non-retryable.
     */
    private suspend fun reconcileTurnResultBlocking(
        conversationId: String,
        idempotencyKey: String,
        token: String
    ): LilaTurnReconciliation? {
        val connection = try {
            connectionFactory(
                URL("$normalizedBaseUrl/v1/lila/conversations/$conversationId/turns/$idempotencyKey")
            )
        } catch (exception: CancellationException) {
            throw exception
        } catch (exception: Exception) {
            return null
        }

        try {
            connection.requestMethod = "GET"
            connection.instanceFollowRedirects = false
            connection.connectTimeout = connectTimeoutMillis
            connection.readTimeout = readTimeoutMillis
            connection.useCaches = false
            connection.doInput = true
            connection.doOutput = false
            connection.setRequestProperty("Accept", "application/json")
            connection.setRequestProperty("Authorization", "Bearer $token")

            val status = connection.executeCancellable { connection.responseCode }
            if (status == 404) return LilaTurnReconciliation(LilaTurnStatus.NOT_FOUND)
            if (status !in 200..299) return null

            val payload = JSONObject(connection.executeCancellable { readBounded(connection.inputStream, MAX_RESPONSE_BYTES) })
            if (payload.optString("conversation_id", "") != conversationId) return null
            return when (payload.optString("status", "")) {
                "pending" -> LilaTurnReconciliation(LilaTurnStatus.PENDING)
                "outcome_unknown" -> LilaTurnReconciliation(LilaTurnStatus.OUTCOME_UNKNOWN)
                "completed" -> {
                    val response = payload.optJSONObject("response") ?: return null
                    val responseConversationId = response.optString("conversation_id", "")
                    val assistantText = response.optString("text", "")
                    if (responseConversationId != conversationId ||
                        assistantText.isBlank() ||
                        assistantText.length > MAX_ASSISTANT_TEXT_CHARS
                    ) {
                        return null
                    }
                    val providerId = optionalString(response, "provider_id", 64)
                    val modelId = optionalString(response, "model_id", 256)
                    val fallback = parseFallbackDisclosure(response, "assistant", providerId, modelId)
                    LilaTurnReconciliation(
                        status = LilaTurnStatus.COMPLETED,
                        result = LilaTurnResult(
                            conversationId = responseConversationId,
                            text = assistantText,
                            providerId = providerId,
                            modelId = modelId,
                            fallbackUsed = fallback.used,
                            fallbackFromProviderId = fallback.fromProviderId,
                            fallbackFromModelId = fallback.fromModelId,
                            fallbackReason = fallback.reason,
                            lessonObservation=parseLessonObservation(response)
                        )
                    )
                }
                else -> null
            }
        } catch (exception: CancellationException) {
            throw exception
        } catch (exception: Exception) {
            return null
        } finally {
            connection.disconnect()
        }
    }

    /**
     * Downloads the complete owner-scoped history using bounded cursor pages.
     * No local cache mutation happens here; callers commit only after all pages
     * have been validated and assembled.
     */
    /** Reads the owner's saved choice. Null means the Core has no explicit selection. */
    suspend fun loadModelSelection(conversationId: String): LilaModelSelection? =
        withContext(Dispatchers.IO) {
            if (runCatching { UUID.fromString(conversationId) }.isFailure) {
                throw GalaxyApiException(422, "Идентификатор диалога Lila некорректен.")
            }
            configurationError?.let { throw GalaxyApiException(null, it) }
            if (!isConfigured) throw GalaxyApiException(null, "Сервер Lila не настроен.")
            val token = try {
                accessTokenProvider?.accessToken()?.takeIf { it.isNotBlank() }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                throw GalaxyApiException(null, "Не удалось проверить авторизацию Galaxy.")
            } ?: throw GalaxyApiException(401, "Войди в аккаунт Galaxy, чтобы узнать модель диалога.")
            val connection = try {
                connectionFactory(URL("$normalizedBaseUrl/v1/lila/conversations/$conversationId/model"))
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                throw GalaxyApiException(null, "Не удалось связаться с Lila Core.")
            }
            try {
                connection.requestMethod = "GET"
                connection.instanceFollowRedirects = false
                connection.connectTimeout = connectTimeoutMillis
                connection.readTimeout = readTimeoutMillis
                connection.useCaches = false
                connection.setRequestProperty("Accept", "application/json")
                connection.setRequestProperty("Authorization", "Bearer $token")
                val status = connection.executeCancellable { connection.responseCode }
                if (status !in 200..299) throw GalaxyApiException(status, safeMessageFor(status))
                val payload = JSONObject(connection.executeCancellable { readBounded(connection.inputStream, 4096) })
                val selected = payload.opt("selected") as? Boolean
                val provider = (payload.opt("provider_id") as? String)?.takeIf { it.isNotBlank() && it.length <= 64 }
                val model = (payload.opt("model_id") as? String)?.takeIf { it.isNotBlank() && it.length <= 256 }
                if (payload.optString("conversation_id") != conversationId || selected == null ||
                    (selected && (provider == null || model == null)) ||
                    (!selected && (!payload.isNull("provider_id") || !payload.isNull("model_id")))
                ) {
                    throw GalaxyApiException(null, "Сервис Lila вернул некорректный выбор модели.")
                }
                if (selected) LilaModelSelection(requireNotNull(provider), requireNotNull(model)) else null
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: GalaxyApiException) {
                throw failure
            } catch (_: Exception) {
                throw GalaxyApiException(null, "Не удалось прочитать модель диалога Lila.")
            } finally {
                connection.disconnect()
            }
        }

    suspend fun loadAllHistory(conversationId: String): List<LilaHistoryMessage> =
        withContext(Dispatchers.IO) {
            if (runCatching { UUID.fromString(conversationId) }.isFailure) {
                throw GalaxyApiException(null, "Идентификатор диалога Lila некорректен.")
            }
            configurationError?.let { error -> throw GalaxyApiException(null, error) }
            if (!isConfigured) {
                throw GalaxyApiException(null, "Сервер Lila не настроен в этой сборке Galaxy.")
            }
            val token = try {
                accessTokenProvider?.accessToken()?.takeIf { it.isNotBlank() }
            } catch (exception: CancellationException) {
                throw exception
            } catch (exception: Exception) {
                throw GalaxyApiException(null, "Не удалось проверить авторизацию Galaxy.")
            }
            if (token == null) {
                throw GalaxyApiException(401, "Войди в аккаунт Galaxy, чтобы загрузить историю Лилы.")
            }

            val messages = mutableListOf<LilaHistoryMessage>()
            val seenSequences = mutableSetOf<Long>()
            val seenCursors = mutableSetOf<Long>()
            var cursor: Long? = null
            var previousPageOldest: Long? = null
            var totalBytes = 0L
            var pageCount = 0

            while (true) {
                if (pageCount >= MAX_HISTORY_PAGES) {
                    throw GalaxyApiException(null, "История диалога слишком велика для безопасной синхронизации.")
                }
                val page = loadHistoryPageBlocking(conversationId, token, cursor)
                pageCount++
                if (page.messages.isEmpty()) {
                    if (page.nextBeforeSequence != null || cursor != null) {
                        throw GalaxyApiException(null, "Сервис Lila вернул неполную историю диалога.")
                    }
                    break
                }

                val oldest = page.messages.first().sequence
                val newest = page.messages.last().sequence
                if (previousPageOldest != null && newest >= previousPageOldest) {
                    throw GalaxyApiException(null, "Порядок страниц истории Lila некорректен.")
                }
                if (page.nextBeforeSequence != null && page.nextBeforeSequence != oldest) {
                    throw GalaxyApiException(null, "Курсор истории Lila некорректен.")
                }

                for (message in page.messages) {
                    if (!seenSequences.add(message.sequence)) {
                        throw GalaxyApiException(null, "История Lila содержит повторяющиеся сообщения.")
                    }
                    val encoded = message.content.toByteArray(Charsets.UTF_8)
                    try {
                        totalBytes += encoded.size
                    } finally {
                        encoded.fill(0)
                    }
                    if (messages.size + page.messages.size > MAX_HISTORY_MESSAGES ||
                        totalBytes > MAX_HISTORY_BYTES
                    ) {
                        throw GalaxyApiException(null, "История диалога слишком велика для безопасной синхронизации.")
                    }
                }

                messages.addAll(page.messages)
                previousPageOldest = oldest
                val next = page.nextBeforeSequence ?: break
                if (!seenCursors.add(next)) {
                    throw GalaxyApiException(null, "Сервис Lila вернул повторяющийся курсор истории.")
                }
                cursor = next
            }

            messages.sortedBy { it.sequence }
        }

    private suspend fun loadHistoryPageBlocking(
        conversationId: String,
        token: String,
        beforeSequence: Long?
    ): HistoryPage {
        val query = buildString {
            append("limit=")
            append(HISTORY_PAGE_SIZE)
            if (beforeSequence != null) {
                append("&before_sequence=")
                append(beforeSequence)
            }
        }
        val connection = try {
            connectionFactory(
                URL("$normalizedBaseUrl/v1/lila/conversations/$conversationId/messages?$query")
            )
        } catch (exception: Exception) {
            throw GalaxyApiException(null, "Не удалось подключиться к сервису Galaxy.")
        }

        try {
            connection.requestMethod = "GET"
            connection.instanceFollowRedirects = false
            connection.connectTimeout = connectTimeoutMillis
            connection.readTimeout = readTimeoutMillis
            connection.useCaches = false
            connection.doInput = true
            connection.doOutput = false
            connection.setRequestProperty("Accept", "application/json")
            connection.setRequestProperty("Authorization", "Bearer $token")

            val status = connection.executeCancellable { connection.responseCode }
            if (status !in 200..299) {
                throw GalaxyApiException(status, safeMessageFor(status))
            }
            val payload = try {
                JSONObject(connection.executeCancellable { readBounded(connection.inputStream, MAX_HISTORY_PAGE_BYTES) })
            } catch (exception: GalaxyApiException) {
                throw exception
            } catch (exception: Exception) {
                throw GalaxyApiException(null, "Сервис Lila вернул некорректную историю.")
            }
            if (payload.optString("conversation_id", "") != conversationId) {
                throw GalaxyApiException(null, "Сервис Lila вернул историю другого диалога.")
            }
            val array = payload.optJSONArray("messages")
                ?: throw GalaxyApiException(null, "Сервис Lila вернул некорректную историю.")
            if (array.length() > HISTORY_PAGE_SIZE) {
                throw GalaxyApiException(null, "Страница истории Lila превышает допустимый размер.")
            }

            val pageMessages = mutableListOf<LilaHistoryMessage>()
            var previousSequence = 0L
            for (index in 0 until array.length()) {
                val item = array.optJSONObject(index)
                    ?: throw GalaxyApiException(null, "Сервис Lila вернул некорректную историю.")
                val sequence = item.optLong("sequence", -1L)
                val role = item.optString("role", "")
                val content = item.optString("content", "")
                val createdAt = item.optLong("created_at_epoch_millis", -1L)
                val providerId = optionalString(item, "provider_id", 64)
                val modelId = optionalString(item, "model_id", 256)
                val fallback = parseFallbackDisclosure(item, role, providerId, modelId)
                if (sequence <= previousSequence ||
                    role !in setOf("user", "assistant") ||
                    content.isBlank() || content.length > MAX_ASSISTANT_TEXT_CHARS ||
                    createdAt < 0 ||
                    (role == "user" && (providerId != null || modelId != null || fallback.used))
                ) {
                    throw GalaxyApiException(null, "Сервис Lila вернул некорректную историю.")
                }
                pageMessages += LilaHistoryMessage(
                    sequence = sequence,
                    role = role,
                    content = content,
                    createdAtEpochMillis = createdAt,
                    providerId = providerId,
                    modelId = modelId,
                    fallbackUsed = fallback.used,
                    fallbackFromProviderId = fallback.fromProviderId,
                    fallbackFromModelId = fallback.fromModelId,
                    fallbackReason = fallback.reason
                )
                previousSequence = sequence
            }

            val nextCursor = if (payload.isNull("next_before_sequence")) {
                null
            } else {
                payload.optLong("next_before_sequence", -1L).takeIf { it > 0 }
                    ?: throw GalaxyApiException(null, "Сервис Lila вернул некорректный курсор истории.")
            }
            if (nextCursor != null &&
                (pageMessages.isEmpty() || nextCursor != pageMessages.first().sequence)
            ) {
                throw GalaxyApiException(null, "Сервис Lila вернул некорректный курсор истории.")
            }
            return HistoryPage(pageMessages, nextCursor)
        } catch (exception: GalaxyApiException) {
            throw exception
        } catch (exception: CancellationException) {
            throw exception
        } catch (exception: Exception) {
            throw GalaxyApiException(null, "Не удалось загрузить историю Lila Core.")
        } finally {
            connection.disconnect()
        }
    }

    private data class HistoryPage(
        val messages: List<LilaHistoryMessage>,
        val nextBeforeSequence: Long?
    )

    private data class FallbackDisclosure(
        val used: Boolean,
        val fromProviderId: String?,
        val fromModelId: String?,
        val reason: String?
    )

    private fun parseFallbackDisclosure(
        payload: JSONObject,
        role: String,
        providerId: String?,
        modelId: String?
    ): FallbackDisclosure {
        val used = payload.optBoolean("fallback_used", false)
        val fromProviderId = optionalString(payload, "fallback_from_provider_id", 64)
        val fromModelId = optionalString(payload, "fallback_from_model_id", 256)
        val reason = optionalString(payload, "fallback_reason", 64)
        val hasMetadata = fromProviderId != null || fromModelId != null || reason != null
        if (used) {
            if (
                role != "assistant" ||
                providerId == null ||
                modelId == null ||
                fromProviderId == null ||
                fromModelId == null ||
                reason == null ||
                reason !in setOf("primary_connection_unavailable", "primary_provider_unavailable") ||
                providerId == fromProviderId
            ) {
                throw GalaxyApiException(null, "Сервис Lila вернул некорректные данные резервной модели.")
            }
        } else if (hasMetadata) {
            throw GalaxyApiException(null, "Сервис Lila вернул несогласованные данные резервной модели.")
        }
        return FallbackDisclosure(used, fromProviderId, fromModelId, reason)
    }

    private fun optionalString(payload: JSONObject, key: String, maxLength: Int): String? {
        if (payload.isNull(key)) return null
        val value = payload.optString(key).takeIf { it.isNotBlank() && it != "null" } ?: return null
        if (value.length > maxLength) {
            throw GalaxyApiException(null, "Сервис Lila вернул некорректные данные модели.")
        }
        return value
    }

    private fun readBounded(input: InputStream, maxBytes: Int = MAX_RESPONSE_BYTES): String {
        val output = ZeroizingByteArrayOutputStream()
        val scratch = ByteArray(8 * 1024)
        try {
            input.use { stream ->
                while (true) {
                    val count = stream.read(scratch)
                    if (count < 0) break
                    if (output.size() + count > maxBytes) {
                        throw GalaxyApiException(null, "Ответ Lila превышает допустимый размер.")
                    }
                    output.write(scratch, 0, count)
                }
            }
            return output.toUtf8String()
        } finally {
            scratch.fill(0)
            output.wipe()
        }
    }

    private fun safeMessageFor(status: Int): String = when (status) {
        301, 302, 303, 307, 308 -> "Сервис Galaxy перенаправил запрос. Проверь HTTPS-адрес backend."
        401 -> "Сессия Galaxy истекла. Войди снова."
        403 -> "У этого аккаунта нет доступа к диалогу."
        404 -> "Маршрут Lila Core не найден на backend."
        409 -> "Проверь выбор модели или дождись завершения предыдущей отправки. Для повтора используй то же сообщение."
        422 -> "Сообщение не прошло проверку Lila Core."
        429 -> "Достигнут лимит сообщений. Попробуй позже."
        502 -> "Провайдер модели вернул некорректный ответ."
        in 500..599 -> "Lila Core или модель сейчас недоступны."
        else -> "Запрос Galaxy завершился ошибкой (HTTP $status)."
    }

    private class ZeroizingByteArrayOutputStream : ByteArrayOutputStream() {
        fun toUtf8String(): String = String(buf, 0, count, Charsets.UTF_8)

        fun wipe() {
            buf.fill(0)
            reset()
        }
    }

    private companion object {
        const val MAX_RESPONSE_BYTES = 128 * 1024
        const val OUTCOME_UNKNOWN_MESSAGE = "Модель могла получить сообщение, но ответ не подтверждён. Не отправляй его повторно: это может запустить вторую генерацию."
        const val MAX_HISTORY_PAGE_BYTES = 1024 * 1024
        const val HISTORY_PAGE_SIZE = 20
        const val MAX_HISTORY_PAGES = 25
        const val MAX_HISTORY_MESSAGES = 500
        const val MAX_HISTORY_BYTES = 4 * 1024 * 1024
        const val MAX_ASSISTANT_TEXT_CHARS = 12_000
    }
}
