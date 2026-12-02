package com.pitgpt.galaxy.data.media

import android.content.pm.ApplicationInfo
import android.os.Build
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.xmlpull.v1.XmlPullParser

/**
 * Verifies the backup policy from the installed APK's merged ApplicationInfo, not only
 * from source-manifest text or raw XML resources. This checks resource wiring and packaged
 * exclusions; it does not claim to execute the platform backup/restore transport.
 */
@RunWith(AndroidJUnit4::class)
class MediaBackupExclusionsInstrumentedTest {
    private val context
        get() = InstrumentationRegistry.getInstrumentation().targetContext

    @Test
    fun installedManifestWiresLegacyFullBackupExclusions() {
        val applicationInfo = installedApplicationInfo()

        assertTrue(
            "Backup may remain enabled only with the explicit device-only exclusion policy",
            applicationInfo.flags and ApplicationInfo.FLAG_ALLOW_BACKUP != 0
        )
        assertNotEquals(
            "The merged manifest must reference the legacy full-backup rules",
            0,
            applicationInfo.fullBackupContent
        )

        val exclusions = readExclusions(applicationInfo.fullBackupContent)["root"].orEmpty()
        assertTrue(
            "The installed APK must exclude credentials, encrypted database and media from legacy backup",
            exclusions.containsAll(deviceOnlyExclusions)
        )
    }

    @Test
    fun installedManifestWiresCloudBackupAndDeviceTransferExclusions() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return

        val applicationInfo = installedApplicationInfo()
        assertNotEquals(
            "The merged manifest must reference Android 12+ data-extraction rules",
            0,
            applicationInfo.dataExtractionRules
        )

        val exclusions = readExclusions(applicationInfo.dataExtractionRules)
        listOf("cloud-backup", "device-transfer").forEach { scope ->
            assertTrue(
                "The installed APK must exclude device-bound state from $scope",
                exclusions[scope].orEmpty().containsAll(deviceOnlyExclusions)
            )
        }
    }

    private fun installedApplicationInfo(): ApplicationInfo =
        context.packageManager.getApplicationInfo(context.packageName, 0)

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
