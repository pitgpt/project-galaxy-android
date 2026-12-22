package com.pitgpt.galaxy.data.auth

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pitgpt.galaxy.BuildConfig
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class LocalCoreTokenStoreInstrumentedTest {
    @Test fun onlyIsolatedFixtureAppUsesNativeKeystoreForLocalToken()=runBlocking {
        val context=InstrumentationRegistry.getInstrumentation().targetContext
        check(context.packageName=="com.pitgpt.galaxy.localcorepreview")
        check(BuildConfig.GALAXY_LOCAL_CORE_AUTH_PREVIEW && BuildConfig.GALAXY_API_BASE_URL.contains(".invalid"))
        val origin="https://preview-core.example.invalid"
        val store=KeystoreLocalCoreTokenStore(context,origin)
        val token="lila_"+"A".repeat(43)
        store.clear()
        try {
            store.save(token)
            val payload=context.getSharedPreferences("galaxy_local_core_auth",0).getString("token_v1",null)
            assertNotNull(payload);assertFalse(payload!!.contains(token))
            assertEquals(token,KeystoreLocalCoreTokenStore(context,origin).load())
            assertNull(KeystoreLocalCoreTokenStore(context,"https://different.invalid").load())
            assertNull(store.load())
        } finally {store.clear()}
    }
}
