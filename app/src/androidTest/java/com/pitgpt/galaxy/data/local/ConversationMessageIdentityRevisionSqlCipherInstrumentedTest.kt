package com.pitgpt.galaxy.data.local

import android.content.Context
import android.util.Base64
import androidx.sqlite.db.SupportSQLiteDatabase
import androidx.sqlite.db.SupportSQLiteOpenHelper
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.io.FileInputStream
import java.security.SecureRandom
import java.util.UUID
import net.zetetic.database.sqlcipher.SupportOpenHelperFactory
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class ConversationMessageIdentityRevisionSqlCipherInstrumentedTest {
    private lateinit var context: Context
    private lateinit var databaseName: String
    private lateinit var helper: SupportSQLiteOpenHelper
    private lateinit var passphrase: ByteArray
    private lateinit var passphraseBytes: ByteArray

    @Before
    fun setUp() {
        System.loadLibrary("sqlcipher")
        context = InstrumentationRegistry.getInstrumentation().targetContext
        databaseName = "conversation-message-identity-${UUID.randomUUID()}.db"
        passphrase = ByteArray(32).also(SecureRandom()::nextBytes)
        passphraseBytes = Base64.encode(passphrase, Base64.NO_WRAP)
        helper = SupportOpenHelperFactory(passphraseBytes, null, true).create(
            SupportSQLiteOpenHelper.Configuration.builder(context)
                .name(databaseName)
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
    }

    @After
    fun tearDown() {
        if (::helper.isInitialized) runCatching { helper.close() }
        if (::context.isInitialized && ::databaseName.isInitialized) {
            val file = context.getDatabasePath(databaseName)
            file.delete()
            File(file.path + "-wal").delete()
            File(file.path + "-shm").delete()
        }
        if (::passphrase.isInitialized) passphrase.fill(0)
        if (::passphraseBytes.isInitialized) passphraseBytes.fill(0)
    }

    @Test
    fun migrationPreservesHistoryInsideSqlCipherAndKeepsDigestNullable() {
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

        val revision = "b".repeat(64)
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

        db.query("PRAGMA integrity_check").use { cursor ->
            assertTrue(cursor.moveToFirst())
            assertEquals("ok", cursor.getString(0))
        }

        val databaseFile = context.getDatabasePath(databaseName)
        val header = ByteArray(16)
        FileInputStream(databaseFile).use { input -> assertEquals(16, input.read(header)) }
        assertFalse(
            "SQLCipher database must not expose the plaintext SQLite file header",
            String(header, 0, 15, Charsets.US_ASCII) == "SQLite format 3"
        )
    }
}
