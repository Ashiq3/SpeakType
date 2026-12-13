plugins {
    id("com.android.application")
}

android {
    buildFeatures {
        buildConfig = true
    }
    namespace = "com.ashiqe.voicetopc"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.ashiqe.voicebeam"
        minSdk = 26
        targetSdk = 36
        versionCode = 31
        versionName = "1.7.6"
    }

    // One fixed key for every build. Android only replaces an installed app when the signing
    // key matches, so a per-run key forced an uninstall (and a lost pairing) after each build.
    signingConfigs {
        getByName("debug") {
            storeFile = file("keystore/speaktype-debug.jks")
            storePassword = "voicetopc"
            keyAlias = "voicetopc"
            keyPassword = "voicetopc"
        }
        // Release signing via env (KEYSTORE_FILE etc). Falls back to the shared debug key so CI
        // stays green until a real release keystore is provisioned as GitHub Secrets.
        create("release") {
            val storeFilePath = System.getenv("KEYSTORE_FILE")
            val candidate = if (!storeFilePath.isNullOrBlank()) file(storeFilePath) else null
            if (candidate != null && candidate.exists()) {
                storeFile = candidate
                storePassword = System.getenv("KEYSTORE_PASSWORD")
                keyAlias = System.getenv("KEY_ALIAS")
                keyPassword = System.getenv("KEY_PASSWORD")
            } else if (candidate != null) {
                // KEYSTORE_FILE was set but points at a missing file (e.g. a path resolved
                // relative to the wrong directory): fail loudly instead of silently
                // signing the release build with the shared debug key.
                throw GradleException(
                    "KEYSTORE_FILE is set to '$storeFilePath' but that file does not exist; " +
                        "refusing to fall back to the shared debug key for a release build."
                )
            } else {
                storeFile = file("keystore/speaktype-debug.jks")
                storePassword = "voicetopc"
                keyAlias = "voicetopc"
                keyPassword = "voicetopc"
            }
        }
    }

    buildTypes {
        getByName("debug") {
            signingConfig = signingConfigs.getByName("debug")
        }
        getByName("release") {
            signingConfig = signingConfigs.getByName("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation("androidx.appcompat:appcompat:1.8.0")
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")
    testImplementation("junit:junit:4.13.2")
}

