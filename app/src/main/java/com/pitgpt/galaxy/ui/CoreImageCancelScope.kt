package com.pitgpt.galaxy.ui

internal data class CoreImageCancelScope(val conversationId: String, val jobId: String) {
    fun mayCancel(ownerCurrent: Boolean, currentConversation: String, candidateJob: String, state: String): Boolean =
        ownerCurrent && conversationId == currentConversation && jobId == candidateJob && state == "queued"
}
