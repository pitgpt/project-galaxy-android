package com.pitgpt.galaxy.data.local

import android.content.Context
import android.content.ContextWrapper
import androidx.room.Room
import androidx.sqlite.db.SupportSQLiteDatabase
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.nio.file.Files

@RunWith(AndroidJUnit4::class)
class P0aRoomV2MigrationInstrumentedTest {
    @Test
    fun productionOpenEncryptsSyntheticVersionTwoAndPreservesThreeTables() {
        val target = InstrumentationRegistry.getInstrumentation().targetContext
        check(target.packageName.endsWith(".p0a")) { "Use the isolated P0-A test application only." }
        val root = Files.createTempDirectory(target.cacheDir.toPath(), "room-v2-").toFile()
        val databaseFile = File(root, "galaxy.db")
        val context = object : ContextWrapper(target) {
            override fun getApplicationContext(): Context = this
            override fun getDatabasePath(name: String): File =
                if (name == "galaxy.db") databaseFile else super.getDatabasePath(name)
        }
        val plaintextHeader = "SQLite format 3\u0000".toByteArray(Charsets.US_ASCII)
        var opened: GalaxyDatabase? = null
        try {
            val original = Room.databaseBuilder(context, GalaxyDatabase::class.java, "galaxy.db").build()
            try {
                val db = original.openHelper.writableDatabase
                db.execSQL("INSERT INTO character_profiles (id, displayName, description, personaDefinition, avatarId, voiceId, modelProviderId, isBuiltIn, avatarImageUri) VALUES ('c', 'Synthetic', '', '', NULL, NULL, NULL, 0, NULL)")
                db.execSQL("INSERT INTO conversation_messages (id, characterId, role, content, createdAtEpochMillis) VALUES ('m', 'c', 'USER', 'synthetic message', 1)")
                db.execSQL("INSERT INTO memory_items (id, scope, ownerCharacterId, content, importance, createdAtEpochMillis, updatedAtEpochMillis) VALUES ('r', 'CHARACTER', 'c', 'synthetic memory', 1, 1, 1)")
                assertEquals(2, db.version)
            } finally {
                original.close()
            }
            assertArrayEquals(plaintextHeader, header(databaseFile))
            opened = GalaxyDatabaseFactory.get(context)
            val actual = opened.openHelper.writableDatabase
            assertEquals(2, actual.version)
            assertEquals("Synthetic", text(actual, "SELECT displayName FROM character_profiles WHERE id='c'"))
            assertEquals("synthetic message", text(actual, "SELECT content FROM conversation_messages WHERE id='m'"))
            assertEquals("synthetic memory", text(actual, "SELECT content FROM memory_items WHERE id='r'"))
            assertEquals("ok", text(actual, "PRAGMA integrity_check"))
            assertFalse("The migrated file must not have a plaintext SQLite header", plaintextHeader.contentEquals(header(databaseFile)))
            assertTrue(root.listFiles().orEmpty().none { it.name.contains(".plaintext-backup") })
        } finally {
            opened?.close()
            root.deleteRecursively()
        }
    }

    private fun header(file: File): ByteArray = file.inputStream().use { input ->
        ByteArray(16).also { java.io.DataInputStream(input).readFully(it) }
    }

    private fun text(db: SupportSQLiteDatabase, sql: String): String =
        db.query(sql).use { cursor ->
            assertTrue(cursor.moveToFirst())
            cursor.getString(0)
        }
}
