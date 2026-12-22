package com.pitgpt.galaxy.data.media

import com.pitgpt.galaxy.R
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.xmlpull.v1.XmlPullParser

@RunWith(RobolectricTestRunner::class)
class ImageDeviceBackupRulesTest {
    @Test fun allBackupScopesExcludeMediaAndRetainCoreStateExclusions() {
        fun read(id: Int): Map<String, Set<Pair<String, String>>> {
            val parser=RuntimeEnvironment.getApplication().resources.getXml(id)
            val result=mutableMapOf<String, MutableSet<Pair<String,String>>>()
            var scope="root"
            parser.use {
                while(parser.eventType!=XmlPullParser.END_DOCUMENT) {
                    if(parser.eventType==XmlPullParser.START_TAG) {
                        if(parser.name in setOf("cloud-backup","device-transfer")) scope=parser.name
                        if(parser.name=="exclude") result.getOrPut(scope){mutableSetOf()}.add(parser.getAttributeValue(null,"domain") to parser.getAttributeValue(null,"path"))
                    }
                    parser.next()
                }
            }
            return result
        }
        val expected=setOf("file" to "galaxy_media/", "database" to ".", "sharedpref" to "galaxy_database_key.xml", "sharedpref" to "galaxy_secure_auth.xml", "sharedpref" to "galaxy_core_attempts.xml")
        val legacy=read(R.xml.backup_rules)
        val modern=read(R.xml.data_extraction_rules)
        assertTrue(legacy["root"].orEmpty().containsAll(expected))
        assertTrue(modern["cloud-backup"].orEmpty().containsAll(expected))
        assertTrue(modern["device-transfer"].orEmpty().containsAll(expected))
    }
}
