package com.pitgpt.galaxy.data.auth

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class LocalCoreAuthTest {
    private val token = "lila_" + "A".repeat(43)
    private val origin = "https://core.example.test"

    @Test fun signsInOnlyAfterCoreConfirmsActualOwnerAndKeepsTokenPrivate()=runBlocking {
        var seen:String?=null
        val auth=LocalCoreAuth(origin,verify={ candidate ->
            seen=candidate
            LocalCorePrincipal("owner-a")
        })
        assertNull(auth.principal.value)
        auth.signIn(token)
        assertEquals(token,seen)
        assertEquals("owner-a",auth.principal.value?.ownerId)
        assertEquals(token,auth.accessTokenFor("owner-a"))
        assertNull(auth.accessTokenFor("owner-b"))
        assertFalse(auth.principal.value.toString().contains(token))
        auth.signOut()
        assertNull(auth.principal.value)
        assertNull(auth.accessTokenFor("owner-a"))
    }

    @Test fun rejectsWrongTokenTypeAndRemoteCleartextBeforeAnyNetworkCall()=runBlocking {
        var called=false
        val auth=LocalCoreAuth(origin,verify={called=true;LocalCorePrincipal("owner-a")})
        try {auth.signIn("jwt.not-local.token");fail("JWT accepted")} catch(_:IllegalArgumentException){}
        assertFalse(called)
        try {LocalCoreAuth("http://public.example.test",verify={called=true;LocalCorePrincipal("owner-a")});fail("cleartext accepted")}
        catch(_:IllegalArgumentException){}
        assertFalse(called)
    }

    @Test fun rememberedTokenMustBeReverifiedBeforeRestore()=runBlocking {
        var saved:String?=null
        val storage=object:LocalCoreTokenStore {
            override suspend fun load()=saved
            override suspend fun save(token:String){saved=token}
            override suspend fun clear(){saved=null}
        }
        val auth=LocalCoreAuth(origin,verify={LocalCorePrincipal("owner-a")},storage=storage)
        auth.signIn(token,remember=true)
        assertEquals(token,saved)
        var verified=false
        val reopened=LocalCoreAuth(origin,verify={verified=true;LocalCorePrincipal("owner-a")},storage=storage)
        assertNull(reopened.principal.value)
        reopened.restore()
        assertTrue(verified)
        assertEquals(token,reopened.accessTokenFor("owner-a"))
        reopened.signOut()
        assertNull(saved)
    }

    @Test fun tokenCipherDoesNotStorePlaintextAndRejectsOtherOrigin() {
        val key=javax.crypto.spec.SecretKeySpec(ByteArray(32){7},"AES")
        val crypto=LocalCoreTokenCipher(origin)
        val encrypted=crypto.encrypt(token,key)
        assertFalse(encrypted.toString(Charsets.UTF_8).contains(token))
        assertEquals(token,crypto.decrypt(encrypted,key))
        try {LocalCoreTokenCipher("https://different.example.test").decrypt(encrypted,key);fail("Other origin accepted")}
        catch(_:javax.crypto.AEADBadTagException){}
    }

    @Test fun fixtureOriginCannotReceiveAnEnteredToken()=runBlocking {
        var called=false
        val fixture=LocalCoreAuth("https://preview-core.example.invalid",verify={called=true;LocalCorePrincipal("owner-a")})
        assertFalse(fixture.isConfigured)
        try{fixture.signIn(token);fail("Fixture token accepted")}catch(_:IllegalArgumentException){}
        assertFalse(called)
    }

    @Test fun failedVerificationDoesNotCreateSession()=runBlocking {
        val auth=LocalCoreAuth(origin,verify={throw IllegalStateException("unauthorized")})
        try {auth.signIn(token);fail("invalid session accepted")}catch(_:IllegalStateException){}
        assertNull(auth.principal.value)
        assertNull(auth.accessTokenFor("owner-a"))
    }
}
