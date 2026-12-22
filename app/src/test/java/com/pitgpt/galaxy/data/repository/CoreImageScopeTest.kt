package com.pitgpt.galaxy.data.repository

import androidx.room.Room
import com.pitgpt.galaxy.core.model.GeneratedImageAsset
import com.pitgpt.galaxy.core.model.ImageGenerationRequest
import com.pitgpt.galaxy.data.local.GalaxyDatabase
import com.pitgpt.galaxy.data.media.EncryptedMediaStore
import com.pitgpt.galaxy.data.media.MediaEncryptionKeyProvider
import com.pitgpt.galaxy.data.providers.comfyui.ComfyUiJobRecord
import com.pitgpt.galaxy.data.providers.comfyui.RoomComfyUiJobStore
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import java.nio.file.Files
import java.security.MessageDigest
import javax.crypto.SecretKey
import javax.crypto.spec.SecretKeySpec

@RunWith(RobolectricTestRunner::class)
class CoreImageScopeTest {
    @Test fun sameCharacterAcrossOwnersCannotExposeRequestsJobsOrMedia() = runBlocking {
        val db=Room.inMemoryDatabaseBuilder(RuntimeEnvironment.getApplication(),GalaxyDatabase::class.java).allowMainThreadQueries().build()
        val dir=Files.createTempDirectory("core-scope").toFile()
        val key=SecretKeySpec(ByteArray(32){7},"AES")
        val media=EncryptedMediaStore(dir,object:MediaEncryptionKeyProvider {
            override fun getOrCreateKey(): SecretKey=key
            override fun getExistingKey(): SecretKey=key
        })
        val rawJobs=RoomComfyUiJobStore(db.comfyUiJobDao())
        val rawImages=RoomGeneratedImageRepository(db.generatedImageDao(),media)
        var owner="a"
        fun runtime(scope:String)=scopedImageStores(scope,"shared-character",{owner==scope},db.imageGenerationRequestDao(),rawJobs,rawImages)
        val a=runtime("a")
        val request=ImageGenerationRequest(id="request-a",conversationId="a",characterId="shared-character",prompt="private a",width=64,height=64,createdAtEpochMillis=1)
        a.requests.put(request)
        a.jobs.put(ComfyUiJobRecord("job-a",request.id,1,submissionStarted=true))
        val bytes=byteArrayOf(3,4,5)
        val digest=MessageDigest.getInstance("SHA-256").digest(bytes).joinToString(""){"%02x".format(it.toInt() and 0xff)}
        val saved=a.images.save(request,GeneratedImageAsset("provider-id",request.id,"image/png",64,64,3,digest,1),bytes)
        assertArrayEquals(bytes,a.images.read(saved.assetId))
        owner="b"
        val b=runtime("b")
        assertTrue(b.requests.all().isEmpty());assertNull(b.requests.get(request.id));assertTrue(b.jobs.all().isEmpty());assertNull(b.jobs.get("job-a"));assertNull(b.images.get(saved.assetId));assertTrue(b.images.listForConversation("b").isEmpty())
        try { b.images.read(saved.assetId); fail("cross-owner read") } catch (_: IllegalStateException) {}
        try { b.jobs.markCancelled("job-a"); fail("cross-owner update") } catch (_: IllegalStateException) {}
        try { a.requests.all(); fail("stale session") } catch (_: IllegalStateException) {}
        owner="a"
        assertEquals("private a",a.requests.get(request.id)?.prompt)
        assertFalse(requireNotNull(a.jobs.get("job-a")).cancelled)
        assertArrayEquals(bytes,a.images.read(saved.assetId))
        db.close();dir.deleteRecursively(); Unit
    }
}
