// Kotlin va integrado en el plugin de Android desde AGP 9: no hace falta el plugin de Kotlin.
// Sin librerías en el APK, solo la biblioteca estándar de Kotlin: cada dependencia es una
// entrada más que verificar. JUnit es solo para el test JVM y no entra en el APK.
plugins {
    id("com.android.application")
}

android {
    namespace = "com.aacienfuegos.buceo.prueba"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.aacienfuegos.buceo.prueba"
        minSdk = 34
        targetSdk = 37
        versionCode = 1
        versionName = "0.1"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }
}

dependencies {
    testImplementation("junit:junit:4.13.2")
}
