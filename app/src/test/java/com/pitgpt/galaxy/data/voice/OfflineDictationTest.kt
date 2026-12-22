package com.pitgpt.galaxy.data.voice

import org.junit.Assert.*
import org.junit.Test

class OfflineDictationTest {
    @Test fun onlyCurrentSessionMayProduceOneFinalTranscript() {
        val fence=DictationSessionFence()
        val previous=fence.begin()
        val active=fence.begin()
        assertNull(fence.complete(previous,"late"))
        assertEquals("текст",fence.complete(active," текст "))
        assertNull(fence.complete(active,"duplicated"))
        val cancelled=fence.begin()
        fence.cancel()
        assertNull(fence.complete(cancelled,"after cancel"))
    }
    @Test fun retainsExistingDraftAndRejectsOverflowRatherThanTruncating() {
        assertEquals("existing text recognised",appendDictation("existing text","recognised",100))
        assertEquals("existing text\nrecognised",appendDictation("existing text\n","recognised",100))
        assertEquals("recognised",appendDictation("","recognised",100))
        assertNull(appendDictation("1234","1234",5))
        assertEquals("existing",appendDictation("existing","   ",100))
    }
}
