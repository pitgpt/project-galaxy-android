import java.net.URI
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.util.Base64

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.google.devtools.ksp")
    id("org.jetbrains.kotlin.plugin.serialization")
}

val p0aIsolatedTest = providers.gradleProperty("galaxyP0aIsolatedTest").orNull == "true"
val gitSha = System.getenv("GITHUB_SHA")?.take(7) ?: "local"
val galaxyApiBaseUrl = providers.gradleProperty("galaxyApiBaseUrl").orElse(providers.environmentVariable("GALAXY_API_BASE_URL")).getOrElse("https://api.galaxy.invalid")
val supabaseUrl = providers.gradleProperty("supabaseUrl").orElse(providers.environmentVariable("SUPABASE_URL")).getOrElse("")
val supabasePublishableKey = providers.gradleProperty("supabasePublishableKey").orElse(providers.environmentVariable("SUPABASE_PUBLISHABLE_KEY")).getOrElse("")
fun buildConfigString(value: String) = "\"${value.replace("\\", "\\\\").replace("\"", "\\\"")}\""

val corePreview = providers.gradleProperty("galaxyCorePreview").getOrElse("false") == "true"
val localCorePreview = providers.gradleProperty("galaxyCoreLocalAuthPreview").getOrElse("false") == "true"
require(!localCorePreview || corePreview) { "Local Core authentication is an isolated Preview only." }
require(!(corePreview && p0aIsolatedTest)) { "Core Preview and the SQLCipher migration APK require separate builds." }
val galaxyScheme = if (localCorePreview) "galaxy-local-core-preview" else if (corePreview) "galaxy-core-preview" else "galaxy"
val galaxyLabel = if (localCorePreview) "Galaxy Local Core Preview" else if (corePreview) "Galaxy Core Preview" else "Galaxy"
val galaxyAllowBackup = if (corePreview) "false" else "true"

if (corePreview) {
    fun isHttpsOrigin(value: String): Boolean {
        val uri = runCatching { URI(value) }.getOrNull() ?: return false
        return uri.scheme == "https" && uri.host != null && uri.userInfo == null &&
            uri.rawQuery == null && uri.rawFragment == null && uri.rawPath in setOf("", "/")
    }
    require(isHttpsOrigin(galaxyApiBaseUrl) && galaxyApiBaseUrl.trimEnd('/') != "https://api.galaxy.invalid") {
        "Core Preview requires a trusted HTTPS Core origin."
    }
    if (!localCorePreview) {
    require(isHttpsOrigin(supabaseUrl) && supabaseUrl.endsWith(".supabase.co")) {
        "Core Preview requires the HTTPS origin of the test Supabase project."
    }
    require(Regex("sb_publishable_[A-Za-z0-9_-]+").matches(supabasePublishableKey)) {
        "Core Preview requires a Supabase publishable key, not a server key."
    }
    }
}

// Only an explicitly requested local-auth Preview can have a private CA.
val privateCaOption = providers.gradleProperty("galaxyCorePrivateCaFile").orNull
require(privateCaOption == null || localCorePreview) { "Private Core CA is allowed only for Local Core Preview." }
val privateCaDer = privateCaOption?.let { supplied ->
    val certificateFile = file(supplied)
    require(certificateFile.isFile && certificateFile.length() in 1..65536) {
        "Supply a public X.509 CA certificate file (PEM/DER), never a private key."
    }
    val raw = certificateFile.readBytes()
    val ascii = raw.toString(Charsets.US_ASCII).trim()
    val pem = ascii.startsWith("-----BEGIN")
    if(pem) require(Regex("-----BEGIN CERTIFICATE-----[\\r\\nA-Za-z0-9+/=]+-----END CERTIFICATE-----").matches(ascii)) {
        "Only one public PEM CA certificate is permitted."
    }
    val certificate = runCatching {
        CertificateFactory.getInstance("X.509").generateCertificate(raw.inputStream()) as X509Certificate
    }.getOrElse { throw GradleException("The private Core CA file is not a valid X.509 certificate.") }
    require(pem || certificate.encoded.contentEquals(raw)) { "Only one DER certificate is permitted." }
    require(certificate.basicConstraints >= 0) { "A CA certificate is required." }
    certificate.checkValidity()
    certificate.encoded
}
val privateCaHost = if(privateCaDer != null) URI(galaxyApiBaseUrl).host.lowercase() else ""
require(privateCaDer == null || (Regex("[a-z0-9.\\-]{1,253}").matches(privateCaHost) && !privateCaHost.endsWith(".invalid"))) {
    "A private Core CA requires an explicit DNS or IPv4 HTTPS host, not a fixture address."
}
val coreNetworkRes = layout.buildDirectory.dir("generated/galaxyCoreSecurity/res")
val generateCoreNetworkSecurity = tasks.register("generateCoreNetworkSecurity") {
    inputs.property("host", privateCaHost)
    inputs.property("publicCertificateDer", privateCaDer?.let{Base64.getEncoder().encodeToString(it)} ?: "")
    outputs.dir(coreNetworkRes)
    doLast {
        val root = coreNetworkRes.get().asFile
        val xmlFolder = root.resolve("xml").apply { mkdirs() }
        val rawFolder = root.resolve("raw")
        val caResource = rawFolder.resolve("galaxy_core_private_ca.der")
        // A previous optional build must not leave the private CA in a regular APK.
        if (privateCaDer == null) {
            check(!caResource.exists() || caResource.delete()) { "Could not remove stale Local Preview CA resource." }
            check(!caResource.exists()) { "Stale CA resource remains." }
            xmlFolder.resolve("galaxy_core_network_security.xml").writeText("<network-security-config/>")
        } else {
            rawFolder.mkdirs()
            caResource.writeBytes(privateCaDer)
            xmlFolder.resolve("galaxy_core_network_security.xml").writeText("""<network-security-config>
                <base-config cleartextTrafficPermitted="false"><trust-anchors><certificates src="system"/></trust-anchors></base-config>
                <domain-config cleartextTrafficPermitted="false">
                    <domain includeSubdomains="false">$privateCaHost</domain>
                    <trust-anchors><certificates src="@raw/galaxy_core_private_ca"/></trust-anchors>
                </domain-config>
            </network-security-config>""")
        }
    }
}

android {
    namespace = "com.pitgpt.galaxy"
    compileSdk = 36
    sourceSets.getByName("main").res.srcDir(coreNetworkRes)
    defaultConfig {
        applicationId = "com.pitgpt.galaxy"
        if (corePreview) {
            applicationIdSuffix = if(localCorePreview) ".localcorepreview" else ".corepreview"
        }
        manifestPlaceholders["galaxyScheme"] = galaxyScheme
        manifestPlaceholders["galaxyAllowBackup"] = galaxyAllowBackup
        manifestPlaceholders["galaxyLabel"] = galaxyLabel
        buildConfigField("String", "GALAXY_AUTH_SCHEME", buildConfigString(galaxyScheme))
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        minSdk = 26
        targetSdk = 35
        versionCode = 4
        versionName = "0.4.0"
        buildConfigField("String", "GIT_SHA", buildConfigString(gitSha))
        buildConfigField("String", "GALAXY_API_BASE_URL", buildConfigString(galaxyApiBaseUrl))
        buildConfigField("boolean", "GALAXY_LOCAL_CORE_AUTH_PREVIEW", localCorePreview.toString())
        buildConfigField("String", "SUPABASE_URL", buildConfigString(if(localCorePreview) "" else supabaseUrl))
        buildConfigField("String", "SUPABASE_PUBLISHABLE_KEY", buildConfigString(if(localCorePreview) "" else supabasePublishableKey))
    }
    buildTypes {
        getByName("debug") {
            if (p0aIsolatedTest) applicationIdSuffix = ".p0a"
        }
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    testOptions {
        unitTests.isIncludeAndroidResources = true
    }
}

tasks.named("preBuild").configure { dependsOn(generateCoreNetworkSecurity) }

dependencies {
    implementation(platform("io.github.jan-tennert.supabase:bom:3.2.6"))
    implementation("io.github.jan-tennert.supabase:auth-kt")
    implementation("io.ktor:ktor-client-android:3.3.0")
    implementation("io.github.webrtc-sdk:android:150.7871.04")
    implementation(platform("androidx.compose:compose-bom:2025.02.00"))
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    debugImplementation("androidx.compose.ui:ui-tooling")

    val roomVersion = "2.7.0"
    implementation("androidx.room:room-runtime:$roomVersion")
    implementation("androidx.room:room-ktx:$roomVersion")
    implementation("net.zetetic:sqlcipher-android:4.20.0")
    ksp("androidx.room:room-compiler:$roomVersion")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-core:1.10.1")
    testImplementation("org.robolectric:robolectric:4.14.1")
}
