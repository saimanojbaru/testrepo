import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

// The app ships the same Python package and web UI as the desktop version; they are copied
// from ../obscan at build time so there is a single source of truth.
val engineSrc = rootDir.resolve("../obscan")
val generatedPython = layout.buildDirectory.dir("generated/obscan-python").get().asFile
val generatedAssets = layout.buildDirectory.dir("generated/obscan-assets").get().asFile

android {
    namespace = "com.obscan.app"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.obscan.app"
        minSdk = 24
        targetSdk = 35
        versionCode = 21
        versionName = "0.18.0"
        ndk {
            // Chaquopy's Python 3.13 supports 64-bit devices only; x86_64 is for emulators.
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    sourceSets["main"].assets.srcDir(generatedAssets)
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
    }
}

chaquopy {
    defaultConfig {
        version = "3.13"
        pip {
            // The engine's only third-party dependency (pure Python, Apache-2.0).
            install("websocket-client==1.9.2")
        }
    }
    sourceSets {
        getByName("main") {
            srcDir(generatedPython)
        }
    }
}

val syncEnginePython by tasks.registering(Sync::class) {
    from(engineSrc) {
        into("obscan")
        // The desktop server (FastAPI) and CLI are not used on the phone.
        exclude("web/**", "**/__pycache__/**", "server.py", "__main__.py")
    }
    into(generatedPython)
}

val syncWebAssets by tasks.registering(Sync::class) {
    from(engineSrc.resolve("web")) {
        into("web")
    }
    into(generatedAssets)
}

tasks.named("preBuild") {
    dependsOn(syncEnginePython, syncWebAssets)
}
tasks.configureEach {
    if (name.contains("PythonSources") || name.contains("Assets")) {
        if (name != syncWebAssets.name) {
            mustRunAfter(syncEnginePython, syncWebAssets)
        }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.activity:activity-ktx:1.12.4")
    implementation("androidx.webkit:webkit:1.14.0")
    testImplementation("junit:junit:4.13.2")
    // Android's own org.json exists only on a phone; the JVM tests of the update check read JSON with this one.
    testImplementation("org.json:json:20160810")
}
