package com.pitgpt.galaxy.data.repository

import com.pitgpt.galaxy.core.model.*
import com.pitgpt.galaxy.core.repository.GeneratedImageRepository
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.security.MessageDigest

class GeneratedImageExportTest {
    private val source=byteArrayOf(1,2,3,4)
    private fun metadata()=StoredGeneratedImage(
        "11111111-2222-4333-8444-555555555555","request","chat","character","image/png",1,1,source.size.toLong(),
        MessageDigest.getInstance("SHA-256").digest(source).joinToString(""){"%02x".format(it)},10
    )
    @Test fun explicitExportWritesExactBytesAndWipesTemporaryPlaintext()=runBlocking {
        val expected=metadata();val bytes=source.copyOf();val repo=FakeRepo(expected,bytes)
        val out=ByteArrayOutputStream()
        exportGeneratedImageCopy(repo,expected,{true},{out})
        assertArrayEquals(source,out.toByteArray())
        assertTrue(bytes.all{it==0.toByte()})
        assertEquals(1,repo.reads)
    }
    @Test fun mismatchedBytesOrChangedOwnerNeverOpensDestination()=runBlocking {
        val expected=metadata();val bytes=byteArrayOf(9,8,7,6);val repo=FakeRepo(expected,bytes)
        var opened=false
        try{exportGeneratedImageCopy(repo,expected,{true},{opened=true;ByteArrayOutputStream()});fail("mismatched hash exported")}
        catch(_:IllegalStateException){}
        assertFalse(opened);assertTrue(bytes.all{it==0.toByte()})
        val other=FakeRepo(expected,source.copyOf())
        try{exportGeneratedImageCopy(other,expected,{false},{opened=true;ByteArrayOutputStream()});fail("owner revoked")}
        catch(_:IllegalStateException){}
        assertFalse(opened);assertEquals(0,other.reads)
    }
    @Test fun ownerChangesAfterDecryptionBlocksExternalCopyAndWipesBytes()=runBlocking {
        var current=true
        var opened=false
        val expected=metadata();val bytes=source.copyOf()
        val repo=FakeRepo(expected,bytes){current=false}
        try{exportGeneratedImageCopy(repo,expected,{current},{opened=true;ByteArrayOutputStream()});fail("owner revoked")}
        catch(_:IllegalStateException){}
        assertFalse(opened);assertTrue(bytes.all{it==0.toByte()});assertEquals(1,repo.reads)
    }
    private class FakeRepo(val record:StoredGeneratedImage,val bytes:ByteArray,val onRead:()->Unit={}):GeneratedImageRepository {
        var reads=0
        override suspend fun save(request:ImageGenerationRequest,asset:GeneratedImageAsset,imageBytes:ByteArray)=
            throw AssertionError("unexpected save")
        override suspend fun getForRequest(requestId:String)=record
        override suspend fun get(assetId:String)=record.takeIf{it.assetId==assetId}
        override suspend fun listForConversation(conversationId:String)=listOf(record)
        override suspend fun read(assetId:String):ByteArray {reads++;onRead();return bytes}
        override suspend fun delete(assetId:String){throw AssertionError("unexpected delete")}
    }
}
