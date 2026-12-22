package com.pitgpt.galaxy.data.voice

import org.junit.Assert.*
import org.junit.Test

class OfflineReplySpeechTest {
    @Test fun selectsInstalledRussianVoiceOnlyAndNeverNetworkFallback() {
        val voices=listOf(
            OfflineVoiceOption("cloud","ru-RU",true,true,500,50),
            OfflineVoiceOption("uninstalled","ru-RU",false,false,500,50),
            OfflineVoiceOption("english","en-US",false,true,500,50),
            OfflineVoiceOption("ru-local","ru-RU",false,true,300,100))
        assertEquals("ru-local",chooseOfflineRussianVoice(voices)?.name)
        assertNull(chooseOfflineRussianVoice(voices.dropLast(1)))
    }
    @Test fun chunksKeepAllCharactersWithoutSplittingSurrogatePairs() {
        val text="абв гд 😀 е" + " тест".repeat(900)
        val chunks=splitReplyForSpeech(text,128)
        assertEquals(text,chunks.joinToString(""))
        assertTrue(chunks.all{it.length<=128 && !it.last().isHighSurrogate()})
    }
    @Test fun stalePlaybackCompletionCannotEndNewUtterance() {
        val state=ReplySpeechStateMachine()
        val first=state.start(2)
        assertEquals(2,first.size)
        val second=state.start(1)
        assertFalse(state.finished(first.last()))
        assertTrue(state.isActive)
        assertTrue(state.finished(second.single()))
        assertFalse(state.isActive)
        val late=state.start(1).single()
        state.stop()
        assertFalse(state.finished(late))
    }
}
