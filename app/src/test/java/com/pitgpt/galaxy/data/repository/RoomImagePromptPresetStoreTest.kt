package com.pitgpt.galaxy.data.repository

import androidx.room.Room
import com.pitgpt.galaxy.core.model.ImagePromptPreset
import com.pitgpt.galaxy.data.local.GalaxyDatabase
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

@RunWith(RobolectricTestRunner::class)
class RoomImagePromptPresetStoreTest {
    private lateinit var database: GalaxyDatabase
    private lateinit var store: RoomImagePromptPresetStore

    @Before
    fun setUp() {
        database = Room.inMemoryDatabaseBuilder(RuntimeEnvironment.getApplication(), GalaxyDatabase::class.java)
            .allowMainThreadQueries().build()
        store = RoomImagePromptPresetStore(database.imagePromptPresetDao())
    }

    @After
    fun tearDown() { database.close() }

    @Test
    fun savesAndListsPresetsInConversationScope() = runBlocking {
        val first = preset("one", "conversation-a", 100L)
        val second = preset("two", "conversation-a", 200L)
        store.save(first); store.save(second)
        assertEquals(listOf(second, first), store.listForConversation("conversation-a"))
        assertEquals(emptyList<ImagePromptPreset>(), store.listForConversation("conversation-b"))
        assertEquals(first, store.get(first.id))
    }

    @Test
    fun sameIdCanBeUpdatedOnlyWithinItsOriginalConversation() = runBlocking {
        val original = preset("preset-1", "conversation-a", 100L)
        store.save(original)
        store.save(original.copy(title = "Updated title", updatedAtEpochMillis = 200L))
        assertEquals("Updated title", store.get(original.id)?.title)
        val conflict = assertThrows(IllegalStateException::class.java) {
            runBlocking { store.save(preset(original.id, "conversation-b", 300L)) }
        }
        assertTrue(conflict.message.orEmpty().contains("another conversation"))
        assertEquals("Updated title", store.get(original.id)?.title)
    }

    @Test
    fun deleteIsConversationScoped() = runBlocking {
        val original = preset("preset-1", "conversation-a", 100L)
        store.save(original)
        store.delete(original.id, "conversation-b")
        assertEquals(original, store.get(original.id))
        store.delete(original.id, "conversation-a")
        assertNull(store.get(original.id))
    }

    @Test
    fun entityAndDomainStringRepresentationsRedactPromptText() = runBlocking {
        val original = preset("private-preset", "conversation-a", 100L)
        store.save(original)
        val entity = database.imagePromptPresetDao().get(original.id)
        assertFalse(original.toString().contains(original.prompt))
        assertFalse(entity.toString().contains(original.prompt))
        assertTrue(original.toString().contains("<redacted>"))
        assertTrue(entity.toString().contains("<redacted>"))
    }

    private fun preset(id: String, conversationId: String, time: Long) = ImagePromptPreset(
        id = id, conversationId = conversationId, characterId = "character-a",
        title = "Portrait study", prompt = "Private positive prompt",
        negativePrompt = "Private negative prompt", tags = listOf("portrait", "cinematic"),
        favorite = false, createdAtEpochMillis = time, updatedAtEpochMillis = time
    )
}
