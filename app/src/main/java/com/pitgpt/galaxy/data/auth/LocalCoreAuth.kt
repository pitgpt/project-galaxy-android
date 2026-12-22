package com.pitgpt.galaxy.data.auth

import com.pitgpt.galaxy.data.remote.GalaxyApiException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.net.URI

data class LocalCorePrincipal(val ownerId: String)

interface LocalCoreTokenStore {
    suspend fun load(): String?
    suspend fun save(token: String)
    suspend fun clear()
}

/** Optional local Core login for a separate, explicitly configured HTTPS Preview. */
class LocalCoreAuth(
    origin: String,
    private val verify: suspend (String) -> LocalCorePrincipal,
    private val storage: LocalCoreTokenStore? = null,
) {
    private val lock = Mutex()
    private class Session(val owner: LocalCorePrincipal, val token: String)
    @Volatile private var session: Session? = null
    private val mutablePrincipal = MutableStateFlow<LocalCorePrincipal?>(null)
    val principal: StateFlow<LocalCorePrincipal?> = mutablePrincipal.asStateFlow()
    val trustedOrigin: String = origin.trim().trimEnd('/')
    val isConfigured: Boolean get() = URI(trustedOrigin).host.lowercase().endsWith(".invalid").not()

    init {
        val uri = URI(trustedOrigin)
        require(uri.scheme == "https" && !uri.host.isNullOrBlank() &&
            uri.userInfo == null && uri.rawQuery == null && uri.rawFragment == null &&
            uri.rawPath.orEmpty().isEmpty() && (uri.port == -1 || uri.port in 1..65535)) {
            "Для локального токена нужен заранее настроенный доверенный HTTPS-адрес Core."
        }
    }

    private fun validateToken(token: String): String = token.trim().also {
        require(Regex("lila_[A-Za-z0-9_-]{43}").matches(it)) { "Нужен локальный токен Lila Core." }
    }

    private suspend fun verified(token: String): Session {
        val owner = verify(token)
        require(owner.ownerId.length in 1..128 && owner.ownerId.none { it.code < 32 || it.code == 127 }) {
            "Core не подтвердил владельца."
        }
        return Session(owner, token)
    }

    suspend fun signIn(rawToken: String, remember: Boolean = false) = lock.withLock {
        require(isConfigured) { "В этой сборке задан тестовый адрес Core." }
        val token = validateToken(rawToken)
        val candidate = verified(token)
        if (remember) checkNotNull(storage) { "Защищённое хранилище недоступно." }.save(token)
        else storage?.clear()
        session = candidate
        mutablePrincipal.value = candidate.owner
    }

    /** Never restore a local session from ciphertext alone; reauthenticate with Core first. */
    suspend fun restore() = lock.withLock {
        if (!isConfigured || session != null) return@withLock
        val saved = storage?.load() ?: return@withLock
        val candidate = try { verified(validateToken(saved)) }
        catch (failure: IllegalArgumentException) { storage?.clear();throw failure }
        catch (failure: GalaxyApiException) {
            if (failure.httpStatus == 401) storage?.clear()
            throw failure
        }
        session = candidate
        mutablePrincipal.value = candidate.owner
    }

    suspend fun signOut() = lock.withLock {
        session = null
        mutablePrincipal.value = null
        storage?.clear()
    }

    fun accessTokenFor(expectedOwner: String): String? =
        session?.let { it.token.takeIf { _ -> it.owner.ownerId == expectedOwner } }
}
