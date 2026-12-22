package com.pitgpt.galaxy.ui

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CoreAutoSpeechTest {
    @Test fun onlyFreshForegroundReplyInCurrentChatIsSpoken() {
        assertTrue(shouldAutoSpeakNewReply(true, true, true, true, true))
        assertFalse(shouldAutoSpeakNewReply(false, true, true, true, true))
        assertFalse(shouldAutoSpeakNewReply(true, false, true, true, true))
        assertFalse(shouldAutoSpeakNewReply(true, true, false, true, true))
        assertFalse(shouldAutoSpeakNewReply(true, true, true, false, true))
        assertFalse(shouldAutoSpeakNewReply(true, true, true, true, false))
    }
}
