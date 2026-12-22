package com.pitgpt.galaxy.ui

import com.pitgpt.galaxy.data.remote.LilaModelSelection
import com.pitgpt.galaxy.data.remote.LilaTurnResult
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import java.util.UUID

@RunWith(RobolectricTestRunner::class)
class CorePendingRouteTest {
    private val key=UUID.randomUUID().toString()
    private val first=LilaModelSelection("cloud-a","model-x")
    private val second=LilaModelSelection("cloud-a","model-y")

    @Test fun persistedAttemptDoesNotExposeRouteAndBindsRetryToOriginalSelection() {
        val attempt=CorePendingRoute.create(key,first)
        val encoded=attempt.encode()
        assertFalse(encoded.contains(first.providerId))
        assertFalse(encoded.contains(first.modelId))
        val recovered=CorePendingRoute.decode(encoded)!!
        assertEquals(key,recovered.key)
        assertTrue(recovered.mayResend(first))
        assertFalse(recovered.mayResend(second))
        assertFalse(recovered.mayResend(null))
        assertTrue(recovered.confirms(LilaTurnResult("chat","answer","cloud-a","model-x")))
        assertFalse(recovered.confirms(LilaTurnResult("chat","answer","cloud-a","model-y")))
        assertFalse(recovered.confirms(LilaTurnResult("chat","answer","cloud-a","model-x",fallbackUsed=true)))
    }

    @Test fun legacyAttemptCanOnlyBeReconciledAndMalformedRecordIsNotReplaced() {
        val legacy=CorePendingRoute.decode(key)!!
        assertEquals(key,legacy.key)
        assertFalse(legacy.mayResend(first))
        assertFalse(legacy.mayResend(null))
        assertTrue(legacy.confirms(LilaTurnResult("chat","answer","cloud-a","model-x")))
        assertNull(CorePendingRoute.decode("corrupt"))
    }

    @Test fun defaultOperatorAttemptCannotSilentlySwitchToOwnerManagedModel() {
        val recovered=CorePendingRoute.decode(CorePendingRoute.create(key,null).encode())!!
        assertTrue(recovered.mayResend(null))
        assertFalse(recovered.mayResend(first))
        assertTrue(recovered.confirms(LilaTurnResult("chat","answer","operator","model-default")))
    }
    @Test fun changingLessonNeverResendsAnUnresolvedAttemptAndOldVersionMeansNoLesson(){
        val scope="project-notes"
        val attempt=CorePendingRoute.decode(CorePendingRoute.create(key,first,scope).encode())!!
        assertFalse(attempt.encode().contains(scope))
        assertTrue(attempt.mayResend(first,scope))
        assertFalse(attempt.mayResend(first,"other"))
        assertFalse(attempt.mayResend(first,null))
        val unexpected=com.pitgpt.galaxy.data.remote.LilaLessonObservation(UUID.randomUUID().toString(),1,"other","single_line",true)
        assertFalse(attempt.confirms(LilaTurnResult("chat","answer","cloud-a","model-x",lessonObservation=unexpected)))
        assertTrue(attempt.confirms(LilaTurnResult("chat","answer","cloud-a","model-x",lessonObservation=unexpected.copy(scope=scope))))
        val oldJson=org.json.JSONObject(CorePendingRoute.create(key,first).encode()).put("v",1).also{it.remove("lesson")}
        val old=CorePendingRoute.decode(oldJson.toString())!!
        assertTrue(old.mayResend(first))
        assertFalse(old.mayResend(first,scope))
    }

    @Test fun changingReportCannotResendAndLegacyVersionMeansNoReport() {
        val report="00000000-0000-0000-0000-000000000001"
        val other="00000000-0000-0000-0000-000000000002"
        val encoded=CorePendingRoute.create(key,first,reportReviewId=report).encode()
        assertFalse(encoded.contains(report))
        val current=CorePendingRoute.decode(encoded)!!
        assertTrue(current.mayResend(first,reportReviewId=report))
        assertFalse(current.mayResend(first,reportReviewId=other))
        assertFalse(current.mayResend(first))
        val legacy=org.json.JSONObject(encoded).put("v",2).also{it.remove("report")}
        val old=CorePendingRoute.decode(legacy.toString())!!
        assertTrue(old.mayResend(first))
        assertFalse(old.mayResend(first,reportReviewId=report))
    }
}
