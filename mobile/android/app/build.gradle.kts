import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.ksp)
}

// One version for every Namma Agent build: read namma_agent/version.py.
val nammaVersion: String = run {
    val f = rootProject.file("../../namma_agent/version.py")
    val m = if (f.exists()) Regex("__version__\\s*=\\s*\"([^\"]+)\"").find(f.readText()) else null
    (project.findProperty("nammaVersion") as String?) ?: m?.groupValues?.get(1) ?: "0.0.0"
}
val nammaVersionCode: Int = nammaVersion.split(".", "-").take(3)
    .map { it.toIntOrNull() ?: 0 }.let { p -> (p.getOrElse(0) { 0 } * 10000) + (p.getOrElse(1) { 0 } * 100) + p.getOrElse(2) { 0 } }
    .coerceAtLeast(1)

android {
    namespace = "com.namma.agent"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.namma.agent"
        minSdk = 26
        targetSdk = 36
        versionCode = nammaVersionCode
        versionName = nammaVersion
        vectorDrawables { useSupportLibrary = true }
    }

    // Phase 21.4 (D-1): two builds from one source. `full` (GitHub / winget sideload, the
    // default) adds hands mode (accessibility), Shizuku and SMS reading; `play` leaves
    // out what Play policy restricts. Same app id and signing keys: install one or the other.
    flavorDimensions += "dist"
    productFlavors {
        create("full") {
            dimension = "dist"
            isDefault = true
            buildConfigField("boolean", "FULL", "true")
        }
        create("play") {
            dimension = "dist"
            buildConfigField("boolean", "FULL", "false")
        }
    }

    signingConfigs {
        // A release keystore is optional: without keystore.properties the
        // release build is signed with the debug key so it still installs.
        val props = rootProject.file("keystore.properties")
        if (props.exists()) {
            val p = Properties().apply { props.inputStream().use { load(it) } }
            create("release") {
                storeFile = rootProject.file(p.getProperty("storeFile"))
                storePassword = p.getProperty("storePassword")
                keyAlias = p.getProperty("keyAlias")
                keyPassword = p.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.findByName("release") ?: signingConfigs.getByName("debug")
        }
        debug {
            applicationIdSuffix = ".debug"
            versionNameSuffix = "-debug"
        }
        // Release speed (R8, not debuggable) for the test app: same package and key as
        // the debug build, so judging smoothness on a phone never touches the installed
        // release. `./gradlew :app:installFullFast`
        create("fast") {
            initWith(getByName("release"))
            applicationIdSuffix = ".debug"
            versionNameSuffix = "-fast"
            signingConfig = signingConfigs.getByName("debug")
            matchingFallbacks += listOf("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    testOptions {
        unitTests.isIncludeAndroidResources = true
    }
    packaging {
        resources.excludes += setOf("/META-INF/{AL2.0,LGPL2.1}", "/META-INF/versions/9/previous-compilation-data.bin")
    }
}

// The on-device agent speaks with the desktop's own default persona: one source of truth.
// Copy namma_agent/personas/core.yaml into the APK (assets/persona/core.yaml) at build time.
abstract class CopyPersona : DefaultTask() {
    @get:InputFile abstract val source: RegularFileProperty
    @get:OutputDirectory abstract val outputDir: DirectoryProperty
    @TaskAction fun copy() {
        val dir = outputDir.get().asFile.resolve("persona").apply { mkdirs() }
        source.get().asFile.copyTo(dir.resolve("core.yaml"), overwrite = true)
    }
}
val copyPersona = tasks.register<CopyPersona>("copyPersona") {
    source.set(rootProject.file("../../namma_agent/personas/core.yaml"))
}
androidComponents {
    onVariants { v -> v.sources.assets?.addGeneratedSourceDirectory(copyPersona, CopyPersona::outputDir) }
}

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
        optIn.addAll(
            "androidx.compose.material3.ExperimentalMaterial3Api",
            "androidx.compose.foundation.layout.ExperimentalLayoutApi",
            "androidx.compose.ui.text.ExperimentalTextApi",
        )
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.browser)   // Phase 25.5: connector sign-in in a Custom Tab (D-11)
    implementation(libs.androidx.webkit)    // Phase 23.4: card checkout's in-page helper in every frame
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime)
    implementation(libs.androidx.lifecycle.viewmodel)
    implementation(libs.androidx.lifecycle.process)
    implementation(libs.androidx.navigation.compose)
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.ui.graphics)
    implementation(libs.compose.ui.tooling.preview)
    implementation(libs.compose.material3)
    implementation(libs.compose.material.icons)
    implementation(libs.compose.animation)
    implementation(libs.okhttp)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.datastore)
    implementation(libs.androidx.work)
    implementation(libs.coil.compose)
    implementation(libs.androidx.splash)
    implementation(libs.zxing.embedded)
    // Phase 25.1 (D-9): Gmail, Drive and Tasks tokens for the Android OAuth client, no redirect URI.
    implementation(libs.play.services.auth)
    // Phase 21.1: Health Connect (steps, sleep) and Play services location (geofences, movement).
    implementation(libs.health.connect)
    implementation(libs.play.services.location)
    // Phase 22.2: the wake word's feature models on TFLite from Google Play services (unbundled, D-23).
    implementation(libs.play.services.tflite.java)
    // Phase 21.9: screenshot → reminder reads text on the phone (owner-approved download). The Play services
    // version: Google Play services fetches the engine on the phone (bundled added 11 MB per ABI, D-22).
    implementation(libs.mlkit.text.latin)
    implementation(libs.mlkit.text.devanagari)
    // Phase 21.3: Namma's own functions for Gemini and other agents (AppFunctions).
    implementation(libs.appfunctions)
    ksp(libs.appfunctions.compiler)
    // Phase 21.6: Shizuku (shell-level access the owner grants), sideload build only.
    "fullImplementation"(libs.shizuku.api)
    "fullImplementation"(libs.shizuku.provider)
    debugImplementation(libs.compose.ui.tooling)
    testImplementation(libs.junit)
    testImplementation(libs.robolectric)
    testImplementation(libs.androidx.test.core)
    testImplementation(platform(libs.compose.bom))
    testImplementation(libs.compose.ui.test.junit4)
    testImplementation(libs.mockwebserver)
    debugImplementation(libs.compose.ui.test.manifest)
}
