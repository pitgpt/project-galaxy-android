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
}
