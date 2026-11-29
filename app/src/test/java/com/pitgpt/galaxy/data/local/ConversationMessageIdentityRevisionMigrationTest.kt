package com.pitgpt.galaxy.data.local

import android.database.sqlite.SQLiteConstraintException
import androidx.sqlite.db.SupportSQLiteDatabase
import androidx.sqlite.db.SupportSQLiteOpenHelper
import androidx.sqlite.db.framework.FrameworkSQLiteOpenHelperFactory
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

@RunWith(RobolectricTestRunner::class)
class ConversationMessageIdentityRevisionMigrationTest {
    @Test
    fun migrationFromVersionSixAddsNullableRevisionAndPreservesExistingMessages() {
        val helper = FrameworkSQLiteOpenHelperFactory().create(
            SupportSQLiteOpenHelper.Configuration.builder(RuntimeEnvironment.getApplication())
                .name(null)
                .callback(object : SupportSQLiteOpenHelper.Callback(6) {
                    override fun onCreate(db: SupportSQLiteDatabase) {
                        db.execSQL(
                            """
                            CREATE TABLE conversation_messages (
                                id TEXT NOT NULL PRIMARY KEY,
                                characterId TEXT NOT NULL,
                                role TEXT NOT NULL,
                                content TEXT NOT NULL,
                                createdAtEpochMillis INTEGER NOT NULL
                            )
                            """.trimIndent()
                        )
                        db.execSQL(
                            "CREATE INDEX index_conversation_messages_characterId_createdAtEpochMillis " +
                                "ON conversation_messages(characterId, createdAtEpochMillis)"
                        )
                        db.execSQL(
                            "INSERT INTO conversation_messages " +
                                "(id, characterId, role, content, createdAtEpochMillis) " +
                                "VALUES ('user-1', 'galaxy.default', 'USER', 'hello', 1000)"
                        )
                        db.execSQL(
                            "INSERT INTO conversation_messages " +
                                "(id, characterId, role, content, createdAtEpochMillis) " +
                                "VALUES ('assistant-1', 'galaxy.default', 'CHARACTER', 'world', 1001)"
                        )
                    }

                    override fun onUpgrade(
                        db: SupportSQLiteDatabase,
                        oldVersion: Int,
                        newVersion: Int
                    ) = Unit
                })
                .build()
        )

        try {
            val db = helper.writableDatabase
            GalaxyDatabaseFactory.MIGRATION_6_7.migrate(db)

            var revisionColumnNotNull: Int? = null
            db.query("PRAGMA table_info(conversation_messages)").use { cursor ->
                val nameIndex = cursor.getColumnIndexOrThrow("name")
                val notNullIndex = cursor.getColumnIndexOrThrow("notnull")
                while (cursor.moveToNext()) {
                    if (cursor.getString(nameIndex) == "identityRevision") {
                        revisionColumnNotNull = cursor.getInt(notNullIndex)
                    }
                }
            }
            assertEquals(0, revisionColumnNotNull ?: -1)

            db.query(
                "SELECT content, identityRevision FROM conversation_messages WHERE id = ?",
                arrayOf("assistant-1")
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("world", cursor.getString(0))
                assertTrue(cursor.isNull(1))
            }
            db.query(
                "SELECT content, identityRevision FROM conversation_messages WHERE id = ?",
                arrayOf("user-1")
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("hello", cursor.getString(0))
                assertTrue(cursor.isNull(1))
            }

            val revision = "a".repeat(64)
            db.execSQL(
                "UPDATE conversation_messages SET identityRevision = ? WHERE id = ?",
                arrayOf(revision, "assistant-1")
            )
            db.query(
                "SELECT identityRevision FROM conversation_messages WHERE id = ?",
                arrayOf("assistant-1")
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals(revision, cursor.getString(0))
            }

            var invalidDigestRejected = false
            try {
                db.execSQL(
                    "UPDATE conversation_messages SET identityRevision = ? WHERE id = ?",
                    arrayOf("not-a-sha256-digest", "assistant-1")
                )
            } catch (_: SQLiteConstraintException) {
                invalidDigestRejected = true
            }
            assertTrue(invalidDigestRejected)

            var nonAssistantRevisionRejected = false
            try {
                db.execSQL(
                    "UPDATE conversation_messages SET identityRevision = ? WHERE id = ?",
                    arrayOf(revision, "user-1")
                )
            } catch (_: SQLiteConstraintException) {
                nonAssistantRevisionRejected = true
            }
            assertTrue(nonAssistantRevisionRejected)

            val indexes = mutableSetOf<String>()
            db.query("PRAGMA index_list(conversation_messages)").use { cursor ->
                val nameIndex = cursor.getColumnIndexOrThrow("name")
                while (cursor.moveToNext()) indexes += cursor.getString(nameIndex)
            }
            assertTrue(
                indexes.contains("index_conversation_messages_characterId_createdAtEpochMillis")
            )
        } finally {
            helper.close()
        }
    }
}
