package com.pitgpt.galaxy.ui

import org.junit.Assert.*
import org.junit.Test

class CoreQueuedImageCancellationTest {
    @Test fun onlyExactQueuedJobInActiveOwnerConversationCanBeCancelled() {
        val wanted=CoreImageCancelScope("chat-a","job-a")
        assertTrue(wanted.mayCancel(true,"chat-a","job-a","queued"))
        assertFalse(wanted.mayCancel(false,"chat-a","job-a","queued"))
        assertFalse(wanted.mayCancel(true,"chat-b","job-a","queued"))
        assertFalse(wanted.mayCancel(true,"chat-a","job-b","queued"))
        for(state in listOf("running","prepared","completed","cancelled","submission_unknown")) {
            assertFalse(wanted.mayCancel(true,"chat-a","job-a",state))
        }
    }
}
