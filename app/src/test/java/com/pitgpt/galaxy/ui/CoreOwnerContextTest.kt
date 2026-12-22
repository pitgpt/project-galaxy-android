package com.pitgpt.galaxy.ui

import com.pitgpt.galaxy.data.remote.stableLilaConversationId
import org.junit.Assert.*
import org.junit.Test
import java.security.MessageDigest

class CoreOwnerContextTest {
    @Test fun providerSettingsUsesExistingChatConversationId() {
        val owner = "fixture-owner"
        val character = "galaxy.default"
        val legacyOwnerKey = MessageDigest.getInstance("SHA-256").digest(owner.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it.toInt() and 0xff) }.take(32)
        assertEquals(stableLilaConversationId(legacyOwnerKey, character), coreConversationId(owner, character))
        assertNotEquals(coreConversationId(owner, character), coreConversationId("other-owner", character))
        assertNotEquals(coreConversationId(owner, character), coreConversationId(owner, "other-character"))
    }

    @Test fun credentialsAreNeverSubstitutedAfterAccountSwitch() {
        assertEquals("fixture-token", coreTokenForOwner("owner-a", "owner-a", "fixture-token"))
        assertNull(coreTokenForOwner("owner-a", "owner-b", "other-token"))
        assertNull(coreTokenForOwner("owner-a", null, "fixture-token"))
        assertNull(coreTokenForOwner("owner-a", "owner-a", null))
        assertNull(coreTokenForOwner("owner-a", "owner-a", " "))
    }
}
