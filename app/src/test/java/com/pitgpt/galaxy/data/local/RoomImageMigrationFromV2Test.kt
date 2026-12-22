package com.pitgpt.galaxy.data.local

import android.database.sqlite.SQLiteDatabase
import androidx.room.Room
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import java.util.UUID

@RunWith(RobolectricTestRunner::class)
class RoomImageMigrationFromV2Test {
    @Test fun v2ToV6PreservesThreeExistingTablesAndEnablesImageTables() {
        val context = RuntimeEnvironment.getApplication()
        val name = "image-migration-${UUID.randomUUID()}.db"
        val file = context.getDatabasePath(name)
        file.parentFile?.mkdirs()
        SQLiteDatabase.openOrCreateDatabase(file, null).use { db ->
            db.execSQL("CREATE TABLE character_profiles (id TEXT NOT NULL PRIMARY KEY, displayName TEXT NOT NULL, description TEXT NOT NULL, personaDefinition TEXT NOT NULL, avatarId TEXT, voiceId TEXT, modelProviderId TEXT, isBuiltIn INTEGER NOT NULL, avatarImageUri TEXT)")
            db.execSQL("CREATE TABLE conversation_messages (id TEXT NOT NULL PRIMARY KEY, characterId TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, createdAtEpochMillis INTEGER NOT NULL)")
            db.execSQL("CREATE INDEX index_conversation_messages_characterId_createdAtEpochMillis ON conversation_messages(characterId, createdAtEpochMillis)")
            db.execSQL("CREATE TABLE memory_items (id TEXT NOT NULL PRIMARY KEY, scope TEXT NOT NULL, ownerCharacterId TEXT, content TEXT NOT NULL, importance INTEGER NOT NULL, createdAtEpochMillis INTEGER NOT NULL, updatedAtEpochMillis INTEGER NOT NULL)")
            db.execSQL("CREATE INDEX index_memory_items_scope_ownerCharacterId_updatedAtEpochMillis ON memory_items(scope, ownerCharacterId, updatedAtEpochMillis)")
            db.execSQL("INSERT INTO character_profiles VALUES ('c','Synthetic','','',NULL,NULL,NULL,0,NULL)")
            db.execSQL("INSERT INTO conversation_messages VALUES ('m','c','USER','synthetic message',1)")
            db.execSQL("INSERT INTO memory_items VALUES ('r','CHARACTER','c','synthetic memory',1,1,1)")
            db.version=2
        }
        try {
            val room = Room.databaseBuilder(context,GalaxyDatabase::class.java,name)
                .addMigrations(GalaxyDatabaseFactory.MIGRATION_1_2, GalaxyDatabaseFactory.MIGRATION_2_3,
                    GalaxyDatabaseFactory.MIGRATION_3_4,GalaxyDatabaseFactory.MIGRATION_4_5,GalaxyDatabaseFactory.MIGRATION_5_6)
                .build()
            try {
                    val db=room.openHelper.writableDatabase
                    assertEquals(6,db.version)
                    fun text(sql:String)=db.query(sql).use { assertTrue(it.moveToFirst());it.getString(0) }
                    assertEquals("Synthetic",text("SELECT displayName FROM character_profiles WHERE id='c'"))
                    assertEquals("synthetic message",text("SELECT content FROM conversation_messages WHERE id='m'"))
                    assertEquals("synthetic memory",text("SELECT content FROM memory_items WHERE id='r'"))
                    assertEquals("ok",text("PRAGMA integrity_check"))
                    assertEquals("0",text("SELECT count(*) FROM comfyui_jobs"))
                    assertEquals("0",text("SELECT count(*) FROM generated_images"))
                    assertEquals("0",text("SELECT count(*) FROM image_generation_requests"))
            } finally { room.close() }
        } finally { context.deleteDatabase(name) }
    }
}
