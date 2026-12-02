package com.pitgpt.galaxy.data.media

import android.content.pm.ApplicationInfo
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pitgpt.galaxy.R
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.xmlpull.v1.XmlPullParser

/**
 * Verifies the backup flag and exclusion XML resources from the installed APK.
 * Android hides the manifest resource-ID fields from the public SDK, so the
 * merged-manifest attributes are checked by the build-time verifier separately.
 * This does not claim to execute the platform backup/restore transport.
 */
@RunWith(AndroidJUnit4::class)
class MediaBackupExclusionsInstrumentedTest {
    private val context
        get() = InstrumentationRegistry.getInstrumentation().targetContext

    @Test
    fun installedApkEnablesBackupWithExplicitLegacyExclusions() {
        val applicationInfo = context.packageManager.getApplicationInfo(context.packageName, 0)
        assertTrue(
            "Backup may remain enabled only with the explicit device-only exclusion policy",
            applicationInfo.flags and ApplicationInfo.FLAG_ALLOW_BACKUP != 0
        )

        val exclusions = readExclusions(R.xml.backup_rules)["root"].orEmpty()
        assertTrue(
            "The installed APK must exclude credentials, encrypted database and media from legacy backup",
            exclusions.containsAll(deviceOnlyExclusions)
        )
    }

    @Test
    fun installedApkContainsCloudBackupAndDeviceTransferExclusions() {
        val exclusions = readExclusions(R.xml.data_extraction_rules)
        listOf("cloud-backup", "device-transfer").forEach { scope ->
            assertTrue(
                "The installed APK must exclude device-bound state from $scope",
                exclusions[scope].orEmpty().containsAll(deviceOnlyExclusions)
            )
        }
    }

    private fun readExclusions(resourceId: Int): Map<String, Set<Pair<String, String>>> {
        val parser = context.resources.getXml(resourceId)
        val exclusions = mutableMapOf<String, MutableSet<Pair<String, String>>>()
        var scope = "root"
        val scopedElements = setOf("cloud-backup", "device-transfer")

        try {
            while (parser.eventType != XmlPullParser.END_DOCUMENT) {
                when (parser.eventType) {
                    XmlPullParser.START_TAG -> {
                        if (parser.name in scopedElements) {
                            scope = parser.name
                        } else if (parser.name == "exclude") {
                            val domain = parser.getAttributeValue(null, "domain")
                            val path = parser.getAttributeValue(null, "path")
                            if (domain != null && path != null) {
                                exclusions.getOrPut(scope) { mutableSetOf() }.add(domain to path)
                            }
                        }
                    }

                    XmlPullParser.END_TAG -> {
                        if (parser.name in scopedElements) scope = "root"
                    }
                }
                parser.next()
            }
        } finally {
            parser.close()
        }

        return exclusions.mapValues { it.value.toSet() }
    }

    private companion object {
        val deviceOnlyExclusions = setOf(
            "sharedpref" to "galaxy_secure_auth.xml",
            "sharedpref" to "galaxy_provider_vault.xml",
            "sharedpref" to "galaxy_database_key.xml",
            "sharedpref" to "galaxy_backend_config.xml",
            "database" to ".",
            "file" to "galaxy_media/"
        )
    }
}
