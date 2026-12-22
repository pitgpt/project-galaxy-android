package com.pitgpt.galaxy.ui

import com.pitgpt.galaxy.core.model.ConversationMessage
import com.pitgpt.galaxy.core.model.MessageRole
import com.pitgpt.galaxy.core.model.StoredGeneratedImage
import com.pitgpt.galaxy.data.remote.LilaImageHistoryJob
import org.junit.Assert.*
import org.junit.Test

class UnifiedCoreImageTimelineTest {
    @Test fun textAndImagesShareOneChronologicalTimelineWithoutDuplicateJob() {
        val text=ConversationMessage("m","c",MessageRole.USER,"hello",1)
        val image=StoredGeneratedImage("asset","request","conversation","c","image/png",64,64,5,"a".repeat(64),3)
        val completed=LilaImageHistoryJob("job","conversation","prompt",null,64,64,1,"completed",2,5)
        val queued=LilaImageHistoryJob("q","conversation","next",null,64,64,2,"queued",4,null)
        val timeline=buildConversationTimeline(listOf(text),listOf(image),listOf(completed,queued),mapOf("job" to "request"))
        assertEquals(listOf("message:m","image:asset","image-job:q"),timeline.map{it.key})
    }
}
