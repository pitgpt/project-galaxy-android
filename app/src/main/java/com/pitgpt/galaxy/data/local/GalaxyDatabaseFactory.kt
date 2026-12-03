package com.pitgpt.galaxy.data.local

import android.content.Context
import android.util.Base64
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase
import java.io.File

object GalaxyDatabaseFactory {
    internal val MIGRATION_1_2 = object : Migration(1, 2) {
        override fun migrate(db: SupportSQLiteDatabase) {
            db.execSQL("ALTER TABLE character_profiles ADD COLUMN avatarImageUri TEXT")
        }
    }

    internal val MIGRATION_2_3 = object : Migration(2, 3) {
        override fun migrate(db: SupportSQLiteDatabase) {
            db.execSQL(
                """
                CREATE TABLE IF NOT EXISTS comfyui_jobs (
                    promptId TEXT NOT NULL PRIMARY KEY,
                    requestId TEXT NOT NULL,
                    createdAtEpochMillis INTEGER NOT NULL,
                    cancelled INTEGER NOT NULL
                )
                """.trimIndent()
            )
            db.execSQL(
                "CREATE INDEX IF NOT EXISTS index_comfyui_jobs_requestId ON comfyui_jobs(requestId)"
            )
        }
    }

    internal val MIGRATION_4_5 = object : Migration(4, 5) {
        override fun migrate(db: SupportSQLiteDatabase) {
            db.execSQL(
                "ALTER TABLE comfyui_jobs ADD COLUMN submissionStarted INTEGER NOT NULL DEFAULT 0"
            )
            // Version-4 rows were inserted only after ComfyUI returned a prompt ID.
            // Treat those legacy rows as already submitted so upgrades never re-enqueue them.
            db.execSQL("UPDATE comfyui_jobs SET submissionStarted = 1")
        }
    }

    internal val MIGRATION_3_4 = object : Migration(3, 4) {
        override fun migrate(db: SupportSQLiteDatabase) {
            db.execSQL(
                """
                CREATE TABLE IF NOT EXISTS generated_images (
                    assetId TEXT NOT NULL PRIMARY KEY,
                    requestId TEXT NOT NULL,
                    conversationId TEXT NOT NULL,
                    characterId TEXT NOT NULL,
                    mimeType TEXT NOT NULL,
                    width INTEGER NOT NULL,
                    height INTEGER NOT NULL,
                    byteSize INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    createdAtEpochMillis INTEGER NOT NULL
                )
                """.trimIndent()
            )
            db.execSQL(
                "CREATE INDEX IF NOT EXISTS index_generated_images_conversationId_createdAtEpochMillis ON generated_images(conversationId, createdAtEpochMillis)"
            )
            db.execSQL(
                "CREATE INDEX IF NOT EXISTS index_generated_images_characterId_createdAtEpochMillis ON generated_images(characterId, createdAtEpochMillis)"
            )
            db.execSQL(
                "CREATE INDEX IF NOT EXISTS index_generated_images_requestId ON generated_images(requestId)"
            )
        }
    }

    internal val MIGRATION_5_6 = object : Migration(5, 6) {
        override fun migrate(db: SupportSQLiteDatabase) {
            db.execSQL(
                """
                CREATE TABLE IF NOT EXISTS image_generation_requests (
                    requestId TEXT NOT NULL PRIMARY KEY,
                    conversationId TEXT NOT NULL,
                    characterId TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    negativePrompt TEXT,
                    preferredMimeType TEXT,
                    workflowId TEXT,
                    width INTEGER NOT NULL,
                    height INTEGER NOT NULL,
                    seed INTEGER,
                    referenceAssetIdsJson TEXT NOT NULL,
                    createdAtEpochMillis INTEGER NOT NULL
                )
                """.trimIndent()
            )
            db.execSQL(
                "CREATE INDEX IF NOT EXISTS index_image_generation_requests_conversationId_createdAtEpochMillis ON image_generation_requests(conversationId, createdAtEpochMillis)"
            )
            db.execSQL(
                "CREATE INDEX IF NOT EXISTS index_image_generation_requests_characterId_createdAtEpochMillis ON image_generation_requests(characterId, createdAtEpochMillis)"
            )
        }
    }

    internal val MIGRATION_6_7 = object : Migration(6, 7) {
        override fun migrate(db: SupportSQLiteDatabase) {
            db.execSQL("""
                CREATE TABLE IF NOT EXISTS image_prompt_presets (
                    id TEXT NOT NULL PRIMARY KEY,
                    conversationId TEXT NOT NULL,
                    characterId TEXT,
                    title TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    negativePrompt TEXT NOT NULL,
                    tagsJson TEXT NOT NULL,
                    favorite INTEGER NOT NULL,
                    createdAtEpochMillis INTEGER NOT NULL,
                    updatedAtEpochMillis INTEGER NOT NULL
                )
                """.trimIndent()
            )
            db.execSQL("CREATE INDEX IF NOT EXISTS index_image_prompt_presets_conversationId_updatedAtEpochMillis ON image_prompt_presets(conversationId, updatedAtEpochMillis)")
            db.execSQL("CREATE INDEX IF NOT EXISTS index_image_prompt_presets_characterId_updatedAtEpochMillis ON image_prompt_presets(characterId, updatedAtEpochMillis)")
        }
    }

    private val encryptor = PlaintextDatabaseEncryptor()

    @Volatile
    private var instance: GalaxyDatabase? = null

    fun get(context: Context): GalaxyDatabase =
        instance ?: synchronized(this) {
            instance ?: openEncryptedDatabase(context.applicationContext).also { instance = it }
        }

    private fun openEncryptedDatabase(context: Context): GalaxyDatabase {
        System.loadLibrary("sqlcipher")
        val databaseFile = context.getDatabasePath(DATABASE_NAME)
        check(databaseFile.parentFile?.exists() == true || databaseFile.parentFile?.mkdirs() == true) {
            "Could not create the Galaxy database directory."
        }

        val encryptedTemporaryFile = File(
            databaseFile.parentFile,
            databaseFile.name + ENCRYPTED_TEMPORARY_SUFFIX
        )
        val keyStore = EncryptedDatabaseKeyStore(context)
        val databaseKey = keyStore.getOrCreateDatabaseKey(
            databaseExists = databaseFile.exists(),
            databaseIsPlaintext = encryptor.isPlaintextDatabase(databaseFile),
            encryptedTemporaryExists = encryptedTemporaryFile.exists()
        )
        val pendingMigration = try {
            encryptor.migrateIfNeeded(databaseFile, databaseKey)
        } catch (failure: Exception) {
            databaseKey.fill(0)
            throw IllegalStateException(
                "Galaxy could not safely encrypt its local database. The original data has been preserved.",
                failure
            )
        }
        databaseKey.fill(0)

        val passphraseProvider = {
            val key = keyStore.getOrCreateDatabaseKey(
                databaseExists = databaseFile.exists(),
                databaseIsPlaintext = encryptor.isPlaintextDatabase(databaseFile),
                encryptedTemporaryExists = encryptedTemporaryFile.exists()
            )
            try {
                Base64.encode(key, Base64.NO_WRAP)
            } finally {
                key.fill(0)
            }
        }

        return try {
            openDatabaseWithMigrationRecovery(
                buildDatabase = {
                    Room.databaseBuilder(
                        context,
                        GalaxyDatabase::class.java,
                        DATABASE_NAME
                    )
                        .setJournalMode(RoomDatabase.JournalMode.WRITE_AHEAD_LOGGING)
                        .openHelperFactory(ZeroizingSqlCipherOpenHelperFactory(passphraseProvider))
                        .addMigrations(MIGRATION_1_2, MIGRATION_2_3, MIGRATION_3_4, MIGRATION_4_5, MIGRATION_5_6, MIGRATION_6_7)
                        .build()
                },
                openDatabase = { database -> database.openHelper.writableDatabase },
                completeMigration = { encryptor.complete(pendingMigration) },
                closeDatabase = { database -> database.close() },
                rollbackMigration = { encryptor.rollback(pendingMigration) }
            )
        } catch (failure: Exception) {
            throw IllegalStateException(
                "Galaxy could not open its encrypted local database. The original data was retained where possible; inspect suppressed recovery errors before retrying.",
                failure
            )
        }
    }

    private const val DATABASE_NAME = "galaxy.db"
    private const val ENCRYPTED_TEMPORARY_SUFFIX = ".encrypted-tmp"
}
