import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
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
    compileSdk = 36

    defaultConfig {
        applicationId = "com.namma.agent"
        minSdk = 26
        targetSdk = 36
        versionCode = nammaVersionCode
        versionName = nammaVersion
        vectorDrawables { useSupportLibrary = true }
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
    // The on-device agent speaks with the desktop's own default persona: one source of truth.
    sourceSets.getByName("main").assets.srcDir(layout.buildDirectory.dir("generated/personaAssets"))
}

// Copy namma_agent/personas/core.yaml into the APK (assets/persona/core.yaml) at build time.
val copyPersona by tasks.registering(Copy::class) {
    from(rootProject.file("../../namma_agent/personas/core.yaml"))
    into(layout.buildDirectory.dir("generated/personaAssets/persona"))
}
tasks.named("preBuild") { dependsOn(copyPersona) }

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
    debugImplementation(libs.compose.ui.tooling)
    testImplementation(libs.junit)
    testImplementation(libs.robolectric)
    testImplementation(libs.androidx.test.core)
    testImplementation(platform(libs.compose.bom))
    testImplementation(libs.compose.ui.test.junit4)
    testImplementation(libs.mockwebserver)
    debugImplementation(libs.compose.ui.test.manifest)
}
