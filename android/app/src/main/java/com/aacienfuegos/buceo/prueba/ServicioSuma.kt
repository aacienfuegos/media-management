package com.aacienfuegos.buceo.prueba

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.provider.DocumentsContract.Document

/**
 * La misma suma que el botón "Sumar" (primera lectura), dentro de un servicio en primer plano
 * de tipo dataSync, para ver si Android la deja terminar con la pantalla apagada. Deja escrito
 * en las preferencias el inicio, el progreso, el fin y el motivo si Android lo para.
 */
class ServicioSuma : Service() {
    @Volatile
    private var terminado = false
    private var hilo: Thread? = null
    private var inicio = ""
    private lateinit var resultados: Resultados

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (hilo != null) return START_NOT_STICKY
        resultados = Resultados(this)
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CANAL, "Suma con la pantalla apagada", NotificationManager.IMPORTANCE_LOW),
        )
        startForeground(ID, notificacion("Preparando la suma", -1), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        enMarcha = true
        inicio = ahora()
        resultados.guardarYa(Resultados.SERVICIO, "En marcha desde $inicio")
        resultados.guardarYa(Resultados.SERVICIO_PROGRESO, "")
        hilo = Thread { trabajar() }.also { it.start() }
        return START_NOT_STICKY
    }

    private fun trabajar() {
        var texto: String
        try {
            val arbol = resultados.leer(Resultados.claveUri(Disco.X9))
                ?: throw IllegalStateException("no hay carpeta del X9 elegida")
            val fichero = mayorDelX9(Uri.parse(arbol))
            var ultimo = 0L
            val suma = sumarFichero(contentResolver, fichero.uri) { total ->
                // Si Android ha parado el servicio, el hilo deja de leer: el X9 queda libre.
                if (terminado) throw IllegalStateException("servicio parado")
                val t = SystemClock.elapsedRealtime()
                if (t - ultimo >= 2000) {
                    ultimo = t
                    val pct = if (fichero.bytes > 0) (total * 100 / fichero.bytes).toInt() else -1
                    avisar("${decimal(total / 1e6, 0)} de ${decimal(fichero.bytes / 1e6, 0)} MB", pct)
                    resultados.guardar(
                        Resultados.SERVICIO_PROGRESO,
                        "Último progreso: ${ahora()}, ${decimal(total / 1e6, 0)} de ${decimal(fichero.bytes / 1e6, 0)} MB",
                    )
                }
            }
            val primera = resultados.leer(Resultados.PRIMERA)
            texto = "Terminada. Inicio $inicio, fin ${ahora()}.\n" +
                "Fichero: ${fichero.nombre}\n" + lineaSuma("Lectura en el servicio", suma, primera)
        } catch (e: Exception) {
            texto = "Falló. Inicio $inicio, fin ${ahora()}. Motivo: ${descripcion(e)}"
        }
        if (terminado) return
        terminado = true
        resultados.guardarYa(Resultados.SERVICIO, texto)
        Handler(Looper.getMainLooper()).post {
            stopForeground(STOP_FOREGROUND_REMOVE)
            avisarFin(texto.lineSequence().first())
            stopSelf()
        }
    }

    private fun mayorDelX9(arbol: Uri): Fichero {
        // El fichero de la última vez que se pulsó "Sumar", para comparar con su primera lectura.
        val guardado = resultados.leer(Resultados.MAYOR_URI)?.takeIf { it.isNotEmpty() }
        if (guardado != null) {
            val uri = Uri.parse(guardado)
            return Fichero(uri, resultados.leer(Resultados.MAYOR_NOMBRE) ?: guardado, tamano(uri))
        }
        return recorrer(contentResolver, arbol).mayor
            ?: throw IllegalStateException("no hay ficheros en la carpeta del X9")
    }

    private fun tamano(uri: Uri): Long =
        contentResolver.query(uri, arrayOf(Document.COLUMN_SIZE), null, null, null)
            ?.use { if (it.moveToFirst() && !it.isNull(0)) it.getLong(0) else 0L } ?: 0L

    /** Android avisa de que se acabó el tiempo del servicio dataSync (Android 14). */
    @Deprecated("Sustituido por onTimeout(Int, Int) en Android 15")
    override fun onTimeout(startId: Int) {
        parado("Android paró el servicio por tiempo (onTimeout)")
    }

    /** Android avisa de que se acabó el tiempo del servicio dataSync (Android 15 y después). */
    override fun onTimeout(startId: Int, fgsType: Int) {
        parado("Android paró el servicio por tiempo (onTimeout, tipo $fgsType)")
    }

    override fun onDestroy() {
        parado("El servicio se destruyó antes de terminar (onDestroy)")
        enMarcha = false
        super.onDestroy()
    }

    private fun parado(motivo: String) {
        if (terminado || hilo == null) return
        terminado = true
        val progreso = resultados.leer(Resultados.SERVICIO_PROGRESO).orEmpty()
        resultados.guardarYa(
            Resultados.SERVICIO,
            "Parada. Inicio $inicio, fin ${ahora()}. Motivo: $motivo. $progreso".trim(),
        )
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun puedeNotificar() =
        checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    private fun avisar(texto: String, pct: Int) {
        if (!puedeNotificar() || terminado) return
        getSystemService(NotificationManager::class.java).notify(ID, notificacion(texto, pct))
    }

    private fun avisarFin(texto: String) {
        if (!puedeNotificar()) return
        val n = Notification.Builder(this, CANAL)
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle("Buceo prueba: suma")
            .setContentText(texto)
            .setContentIntent(abrirApp())
            .setAutoCancel(true)
            .build()
        getSystemService(NotificationManager::class.java).notify(ID_FIN, n)
    }

    private fun notificacion(texto: String, pct: Int): Notification =
        Notification.Builder(this, CANAL)
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle("Buceo prueba: sumando")
            .setContentText(texto)
            .setProgress(100, pct.coerceAtLeast(0), pct < 0)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
            .setContentIntent(abrirApp())
            .build()

    private fun abrirApp(): PendingIntent =
        PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE,
        )

    companion object {
        private const val CANAL = "suma"
        private const val ID = 1
        private const val ID_FIN = 2

        /** En el mismo proceso: si el proceso murió, vuelve a ser false al abrir la app. */
        @Volatile
        var enMarcha = false
    }
}
