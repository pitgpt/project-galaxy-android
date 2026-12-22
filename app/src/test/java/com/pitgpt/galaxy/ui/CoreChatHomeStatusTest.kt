package com.pitgpt.galaxy.ui

import org.junit.Assert.assertEquals
import org.junit.Test

class CoreChatHomeStatusTest {
    @Test fun unconfiguredBuildExplainsTheMissingServerEvenBeforeSignIn() {
        assertEquals("Сервер Lila Core не настроен в этой сборке", coreChatHomeStatus(false, false, false))
    }

    @Test fun configuredBuildPromptsForSignIn() {
        assertEquals("Войди в Galaxy, чтобы открыть чат с Lila Core", coreChatHomeStatus(true, false, true))
    }

    @Test fun signedInBuildDoesNotClaimAvailabilityBeforeInitialization() {
        assertEquals("Чат с Lila Core пока недоступен", coreChatHomeStatus(true, true, false))
    }

    @Test fun readyBuildIdentifiesTheCoreChat() {
        assertEquals("Текстовый диалог через Lila Core", coreChatHomeStatus(true, true, true))
    }
}
