package com.aacienfuegos.buceo.prueba

import android.Manifest
import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.SharedPreferences
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.os.storage.StorageManager
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import android.view.WindowInsets
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.concurrent.Executors

/**
 * Una pantalla con botones y un texto: elige las dos carpetas (solo lectura), lista, suma y
 * deja todo en un texto que se copia al portapapeles.
 */
class MainActivity : Activity() {
    private lateinit var resultados: Resultados
    private lateinit var texto: TextView

    @Volatile
    private var permisos = "(sin comprobar)"

    private val oyente = SharedPreferences.OnSharedPreferenceChangeListener { _, _ -> pintar() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        resultados = Resultados(this)
        val margen = (16 * resources.displayMetrics.density).toInt()
        val raiz = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(margen, margen, margen, margen)
        }
        fun boton(titulo: String, accion: () -> Unit) {
            raiz.addView(
                Button(this).apply {
                    text = titulo
                    isAllCaps = false
                    setOnClickListener { accion() }
                },
            )
        }
        boton("Elegir carpeta de la SD (DCIM)") { elegir(Disco.SD) }
        boton("Elegir carpeta del X9 (video)") { elegir(Disco.X9) }
        boton("Listar") { listar() }
        boton("Sumar") { sumar() }
        boton("Releer tras volver a enchufar") { releer() }
        boton("Sumar con la pantalla apagada") { sumarConPantallaApagada() }
        boton("Copiar resultado") { copiar() }
        texto = TextView(this).apply {
            typeface = Typeface.MONOSPACE
            textSize = 12f
            setTextIsSelectable(true)
            setPadding(0, margen, 0, 0)
        }
        raiz.addView(texto)
        val scroll = ScrollView(this).apply { addView(raiz) }
        // Desde Android 15 la app dibuja bajo las barras del sistema: se deja su hueco.
        scroll.setOnApplyWindowInsetsListener { v, insets ->
            val b = insets.getInsets(WindowInsets.Type.systemBars())
            v.setPadding(b.left, b.top, b.right, b.bottom)
            insets
        }
        setContentView(scroll)
    }

    override fun onResume() {
        super.onResume()
        resultados.escuchar(oyente)
        pintar()
        comprobarPermisos()
    }

    override fun onPause() {
        resultados.dejarDeEscuchar(oyente)
        super.onPause()
    }

    // --- Carpetas --------------------------------------------------------------------------

    private fun elegir(disco: Disco) {
        // Una lectura a medias guardaría su suma como la primera de la carpeta nueva.
        if (hayLecturaEnMarcha()) return
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION)
        startActivityForResult(intent, PEDIR_CARPETA + disco.ordinal)
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        val disco = Disco.entries.getOrNull(requestCode - PEDIR_CARPETA) ?: return
        val uri = data?.data
        if (resultCode != RESULT_OK || uri == null) {
            mensaje("${disco.etiqueta}: selección cancelada")
            return
        }
        val documentId = try {
            DocumentsContract.getTreeDocumentId(uri)
        } catch (e: IllegalArgumentException) {
            mensaje("${disco.etiqueta}: carpeta rechazada, no es un árbol (${descripcion(e)})")
            return
        }
        val validacion = validarProveedor(uri.authority).let {
            if (it is Validacion.Rechazada) it else validarCarpeta(documentId, disco)
        }
        when (validacion) {
            is Validacion.Rechazada -> {
                mensaje("${disco.etiqueta}: carpeta rechazada ($documentId). ${validacion.motivo}")
                Toast.makeText(this, validacion.motivo, Toast.LENGTH_LONG).show()
            }
            Validacion.Aceptada -> {
                // Solo lectura: es el único permiso que se guarda.
                try {
                    contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
                } catch (e: SecurityException) {
                    mensaje("${disco.etiqueta}: no se ha podido guardar el permiso (${descripcion(e)})")
                    return
                }
                val anterior = resultados.leer(Resultados.claveUri(disco))
                resultados.guardar(Resultados.claveUri(disco), uri.toString())
                // Al volver a elegir la misma carpeta se conserva con qué comparar la relectura.
                if (disco == Disco.X9 && uri.toString() != anterior) {
                    resultados.guardar(Resultados.MAYOR_URI, "")
                    resultados.guardar(Resultados.MAYOR_NOMBRE, "")
                    resultados.guardar(Resultados.PRIMERA, "")
                }
                mensaje("${disco.etiqueta}: carpeta aceptada ($documentId)")
                comprobarPermisos()
            }
        }
    }

    private fun comprobarPermisos(despues: (() -> Unit)? = null) {
        estado.execute {
            permisos = Disco.entries.joinToString("\n") { d -> estadoCarpeta(d) }
            runOnUiThread {
                pintar()
                despues?.invoke()
            }
        }
    }

    /** URI guardada, documentId y si el permiso sigue vivo (guardado y el árbol responde). */
    private fun estadoCarpeta(disco: Disco): String {
        val cabecera = "  ${disco.etiqueta} (${disco.carpeta})"
        val guardada = resultados.leer(Resultados.claveUri(disco)) ?: return "$cabecera: sin elegir"
        val uri = Uri.parse(guardada)
        val documentId = try {
            DocumentsContract.getTreeDocumentId(uri)
        } catch (e: IllegalArgumentException) {
            descripcion(e)
        }
        val enLista = contentResolver.persistedUriPermissions.any { it.uri == uri && it.isReadPermission }
        val consulta = try {
            val raizArbol = DocumentsContract.buildDocumentUriUsingTree(uri, DocumentsContract.getTreeDocumentId(uri))
            contentResolver.query(raizArbol, arrayOf(Document.COLUMN_DOCUMENT_ID), null, null, null)
                ?.use { if (it.moveToFirst()) "responde" else "responde sin filas" }
                ?: "no responde (sin cursor)"
        } catch (e: Exception) {
            "no responde (${descripcion(e)})"
        }
        val vivo = enLista && consulta == "responde"
        return "$cabecera\n" +
            "    URI: $guardada\n" +
            "    documentId: $documentId\n" +
            "    en persistedUriPermissions: ${siNo(enLista)}; consulta al árbol: $consulta\n" +
            "    permiso vivo: ${siNo(vivo)}"
    }

    // --- Listar y sumar --------------------------------------------------------------------

    private fun listar() = enSegundoPlano("Listando") {
        val lineas = Disco.entries.map { d ->
            val guardada = resultados.leer(Resultados.claveUri(d))
                ?: return@map "  ${d.etiqueta}: sin carpeta elegida"
            try {
                val l = recorrer(contentResolver, Uri.parse(guardada))
                "  ${d.etiqueta}: ${l.ficheros} ficheros en ${l.carpetas} carpetas, " +
                    "${decimal(l.bytes / 1e9, 2)} GB, ${decimal(l.segundos)} s" +
                    (l.mayor?.let { "; el más grande: ${it.nombre} (${decimal(it.bytes / 1e6, 0)} MB)" } ?: "")
            } catch (e: Exception) {
                "  ${d.etiqueta}: error (${descripcion(e)})"
            }
        }
        resultados.guardar(Resultados.LISTADO, "  ${ahora()}\n" + lineas.joinToString("\n"))
    }

    private fun sumar() = enSegundoPlano("Sumando") {
        val arbol = resultados.leer(Resultados.claveUri(Disco.X9))
            ?: throw IllegalStateException("elige antes la carpeta del X9")
        val mayor = recorrer(contentResolver, Uri.parse(arbol)).mayor
            ?: throw IllegalStateException("no hay ficheros en la carpeta del X9")
        resultados.guardar(Resultados.MAYOR_URI, mayor.uri.toString())
        resultados.guardar(Resultados.MAYOR_NOMBRE, mayor.nombre)
        resultados.guardar(Resultados.PRIMERA, "")
        val lineas = mutableListOf(
            "  ${ahora()}",
            "  Fichero: ${mayor.nombre} (${decimal(mayor.bytes / 1e6, 0)} MB), lecturas de 4 MiB",
        )
        fun lectura(titulo: String, esPrimera: Boolean) {
            val linea = try {
                val suma = sumarFichero(contentResolver, mayor.uri, progreso(titulo, mayor.bytes))
                if (esPrimera) resultados.guardarYa(Resultados.PRIMERA, suma.sha256)
                lineaSuma(titulo, suma, resultados.leer(Resultados.PRIMERA))
            } catch (e: Exception) {
                "$titulo: error (${descripcion(e)})"
            }
            lineas += "  $linea"
            resultados.guardar(Resultados.SUMAS, lineas.joinToString("\n"))
        }
        lectura("1. primera lectura", esPrimera = true)
        lectura("2. segunda lectura, enseguida", esPrimera = false)
    }

    private fun releer() = enSegundoPlano("Releyendo") {
        val guardada = resultados.leer(Resultados.MAYOR_URI)?.takeIf { it.isNotEmpty() }
            ?: throw IllegalStateException("pulsa antes \"Sumar\"")
        val uri = Uri.parse(guardada)
        val previas = resultados.leer(Resultados.SUMAS).orEmpty()
        val titulo = "3. tras volver a enchufar (${ahora()})"
        val linea = try {
            lineaSuma(titulo, sumarFichero(contentResolver, uri, progreso(titulo, 0)), resultados.leer(Resultados.PRIMERA))
        } catch (e: Exception) {
            "$titulo: error (${descripcion(e)})"
        }
        resultados.guardar(Resultados.SUMAS, "$previas\n  $linea".trimStart('\n'))
    }

    private fun progreso(titulo: String, bytes: Long): (Long) -> Unit {
        var ultimo = 0L
        return { total ->
            val t = SystemClock.elapsedRealtime()
            if (t - ultimo >= 1000) {
                ultimo = t
                val de = if (bytes > 0) " de ${decimal(bytes / 1e6, 0)}" else ""
                resultados.guardar(Resultados.PROGRESO, "$titulo: ${decimal(total / 1e6, 0)}$de MB")
            }
        }
    }

    /** Los botones y el servicio leen el mismo disco: a la vez, sus MB/s no valdrían. */
    private fun hayLecturaEnMarcha(): Boolean {
        if (!ocupado && !ServicioSuma.enMarcha) return false
        Toast.makeText(this, "Hay una lectura en marcha: espera a que termine", Toast.LENGTH_SHORT).show()
        return true
    }

    private fun enSegundoPlano(que: String, tarea: () -> Unit) {
        if (hayLecturaEnMarcha()) return
        ocupado = true
        resultados.guardar(Resultados.PROGRESO, "$que...")
        trabajo.execute {
            try {
                tarea()
            } catch (e: Exception) {
                mensaje("$que: error (${descripcion(e)})")
            } finally {
                ocupado = false
                resultados.guardar(Resultados.PROGRESO, "")
                runOnUiThread { comprobarPermisos() }
            }
        }
    }

    // --- Servicio --------------------------------------------------------------------------

    private fun sumarConPantallaApagada() {
        if (resultados.leer(Resultados.claveUri(Disco.X9)) == null) {
            Toast.makeText(this, "Elige antes la carpeta del X9", Toast.LENGTH_SHORT).show()
            return
        }
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), PEDIR_NOTIFICACIONES)
            return
        }
        arrancarServicio()
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        // Sin permiso de notificaciones el servicio funciona igual; solo no se ve el progreso.
        if (requestCode == PEDIR_NOTIFICACIONES) arrancarServicio()
    }

    private fun arrancarServicio() {
        if (hayLecturaEnMarcha()) return
        startForegroundService(Intent(this, ServicioSuma::class.java))
        // Ya, sin esperar a onStartCommand: hasta entonces otro botón podría empezar a leer.
        ServicioSuma.enMarcha = true
        Toast.makeText(this, "Suma en marcha: apaga la pantalla", Toast.LENGTH_LONG).show()
    }

    // --- Texto -----------------------------------------------------------------------------

    private fun copiar() {
        comprobarPermisos {
            val cm = getSystemService(ClipboardManager::class.java)
            cm.setPrimaryClip(ClipData.newPlainText("Buceo prueba", informe()))
            Toast.makeText(this, "Resultado copiado", Toast.LENGTH_SHORT).show()
        }
    }

    private fun mensaje(texto: String) {
        val previos = resultados.leer(Resultados.MENSAJES).orEmpty().lines().filter { it.isNotBlank() }
        val nuevos = (previos + "  ${ahora()} $texto").takeLast(10)
        resultados.guardar(Resultados.MENSAJES, nuevos.joinToString("\n"))
    }

    private fun pintar() {
        if (!::texto.isInitialized) return
        texto.text = informe()
        // Si el móvil se duerme a mitad de una lectura, los MB/s salen bajos.
        texto.keepScreenOn = ocupado
    }

    private fun informe(): String {
        val sm = getSystemService(StorageManager::class.java)
        val volumenes = sm.storageVolumes.joinToString("\n") { v ->
            "  - ${v.getDescription(this)} | extraíble: ${siNo(v.isRemovable)} | " +
                "principal: ${siNo(v.isPrimary)} | estado: ${v.state} | uuid: ${v.uuid ?: "(ninguno)"}"
        }
        val arranque = Instant.ofEpochMilli(System.currentTimeMillis() - SystemClock.elapsedRealtime())
        val fechaArranque = LocalDateTime.ofInstant(arranque, ZoneId.systemDefault())
            .format(DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm"))
        var servicio = resultados.leer(Resultados.SERVICIO) ?: "(sin hacer)"
        if (servicio.startsWith("En marcha") && !ServicioSuma.enMarcha) {
            servicio += " (ya no está en marcha: el proceso murió sin avisar)"
        }
        val progresoServicio = resultados.leer(Resultados.SERVICIO_PROGRESO).orEmpty()
        val enCurso = resultados.leer(Resultados.PROGRESO).orEmpty()
        return buildString {
            appendLine("Buceo prueba ${version()} (${packageName})")
            appendLine("Generado: ${ahora()}")
            if (enCurso.isNotEmpty()) appendLine("En curso: $enCurso")
            appendLine()
            appendLine("Móvil")
            appendLine("  Modelo: ${Build.MODEL}")
            appendLine("  Android: ${Build.VERSION.RELEASE} (SDK ${Build.VERSION.SDK_INT})")
            appendLine("  ROM: ${Build.DISPLAY}")
            appendLine("  Último arranque: $fechaArranque")
            appendLine()
            appendLine("Volúmenes (StorageManager)")
            appendLine(volumenes)
            appendLine()
            appendLine("Carpetas")
            appendLine(permisos)
            appendLine()
            appendLine("Listar")
            appendLine(resultados.leer(Resultados.LISTADO) ?: "  (sin hacer)")
            appendLine()
            appendLine("Sumar")
            appendLine(resultados.leer(Resultados.SUMAS) ?: "  (sin hacer)")
            appendLine()
            appendLine("Sumar con la pantalla apagada")
            appendLine("  $servicio".replace("\n", "\n  "))
            if (progresoServicio.isNotEmpty()) appendLine("  $progresoServicio")
            appendLine()
            appendLine("Mensajes")
            append(resultados.leer(Resultados.MENSAJES) ?: "  (ninguno)")
        }
    }

    private fun version(): String =
        packageManager.getPackageInfo(packageName, PackageManager.PackageInfoFlags.of(0)).versionName ?: "?"

    companion object {
        private const val PEDIR_CARPETA = 10
        private const val PEDIR_NOTIFICACIONES = 20

        // Del proceso y no de la actividad, para que girar el móvil no deje lanzar una segunda
        // lectura a la vez. Las lecturas largas, de una en una; el estado de los permisos,
        // aparte para no esperarlas.
        private val trabajo = Executors.newSingleThreadExecutor()
        private val estado = Executors.newSingleThreadExecutor()

        @Volatile
        private var ocupado = false
    }
}

fun siNo(valor: Boolean) = if (valor) "sí" else "no"
