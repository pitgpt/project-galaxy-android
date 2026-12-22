package com.pitgpt.galaxy.ui

internal fun coreChatHomeStatus(configured: Boolean, signedIn: Boolean, initialized: Boolean): String = when {
    !configured -> "Сервер Lila Core не настроен в этой сборке"
    !signedIn -> "Войди в Galaxy, чтобы открыть чат с Lila Core"
    !initialized -> "Чат с Lila Core пока недоступен"
    else -> "Текстовый диалог через Lila Core"
}
