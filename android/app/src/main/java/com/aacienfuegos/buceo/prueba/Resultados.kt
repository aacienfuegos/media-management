package com.aacienfuegos.buceo.prueba

import android.content.Context
import android.content.SharedPreferences

/** Los resultados, en las preferencias de la app, para que sigan ahí tras reiniciar el móvil. */
class Resultados(contexto: Context) {
    private val prefs: SharedPreferences =
        contexto.applicationContext.getSharedPreferences("resultados", Context.MODE_PRIVATE)

    fun leer(clave: String): String? = prefs.getString(clave, null)

    fun guardar(clave: String, valor: String) {
        prefs.edit().putString(clave, valor).apply()
    }

    /** Escribe en el disco antes de volver: para cuando el proceso puede morir enseguida. */
    fun guardarYa(clave: String, valor: String) {
        prefs.edit().putString(clave, valor).commit()
    }

    fun escuchar(oyente: SharedPreferences.OnSharedPreferenceChangeListener) {
        prefs.registerOnSharedPreferenceChangeListener(oyente)
    }

    fun dejarDeEscuchar(oyente: SharedPreferences.OnSharedPreferenceChangeListener) {
        prefs.unregisterOnSharedPreferenceChangeListener(oyente)
    }

    companion object {
        fun claveUri(disco: Disco) = "uri_${disco.name}"

        const val MAYOR_URI = "mayor_uri"
        const val MAYOR_NOMBRE = "mayor_nombre"
        const val PRIMERA = "primera_sha256"
        const val LISTADO = "listado"
        const val SUMAS = "sumas"
        const val SERVICIO = "servicio"
        const val SERVICIO_PROGRESO = "servicio_progreso"
        const val PROGRESO = "progreso"
        const val MENSAJES = "mensajes"
    }
}
