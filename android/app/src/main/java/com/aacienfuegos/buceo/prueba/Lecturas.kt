package com.aacienfuegos.buceo.prueba

import android.content.ContentResolver
import android.net.Uri
import android.os.SystemClock
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import android.system.Os
import android.system.OsConstants
import java.io.FileInputStream
import java.security.DigestInputStream
import java.security.MessageDigest
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

// Todo es de solo lectura: consultas al árbol y descriptores abiertos en modo "r".

private const val BLOQUE = 4 * 1024 * 1024

data class Fichero(val uri: Uri, val nombre: String, val bytes: Long)

data class Listado(
    val ficheros: Int,
    val carpetas: Int,
    val bytes: Long,
    val segundos: Double,
    val mayor: Fichero?,
)

data class Suma(val sha256: String, val bytes: Long, val segundos: Double) {
    val mbPorSegundo: Double get() = if (segundos > 0) bytes / 1e6 / segundos else 0.0
}

/** Recorre el árbol entero (en anchura) y cuenta ficheros, carpetas y bytes. */
fun recorrer(cr: ContentResolver, arbol: Uri): Listado {
    val inicio = SystemClock.elapsedRealtimeNanos()
    val columnas = arrayOf(
        Document.COLUMN_DOCUMENT_ID,
        Document.COLUMN_DISPLAY_NAME,
        Document.COLUMN_MIME_TYPE,
        Document.COLUMN_SIZE,
    )
    val pendientes = ArrayDeque<String>()
    pendientes.addLast(DocumentsContract.getTreeDocumentId(arbol))
    var ficheros = 0
    var carpetas = 0
    var bytes = 0L
    var mayor: Fichero? = null
    while (pendientes.isNotEmpty()) {
        val padre = pendientes.removeFirst()
        val hijos = DocumentsContract.buildChildDocumentsUriUsingTree(arbol, padre)
        val cursor = cr.query(hijos, columnas, null, null, null)
            ?: throw IllegalStateException("la consulta de $padre no devolvió nada")
        cursor.use { c ->
            while (c.moveToNext()) {
                val id = c.getString(0)
                if (c.getString(2) == Document.MIME_TYPE_DIR) {
                    carpetas++
                    pendientes.addLast(id)
                } else {
                    ficheros++
                    val tam = if (c.isNull(3)) 0L else c.getLong(3)
                    bytes += tam
                    val actual = mayor
                    if (actual == null || tam > actual.bytes) {
                        val uri = DocumentsContract.buildDocumentUriUsingTree(arbol, id)
                        mayor = Fichero(uri, c.getString(1) ?: id, tam)
                    }
                }
            }
        }
    }
    val segundos = (SystemClock.elapsedRealtimeNanos() - inicio) / 1e9
    return Listado(ficheros, carpetas, bytes, segundos, mayor)
}

/**
 * SHA-256 del fichero, en lecturas de 4 MiB a través de un DigestInputStream. Con
 * [vaciarCache], antes de leer pide al núcleo que suelte las páginas del fichero de la caché
 * (posix_fadvise DONTNEED sobre el mismo descriptor de solo lectura).
 */
fun sumarFichero(cr: ContentResolver, uri: Uri, vaciarCache: Boolean, progreso: (Long) -> Unit): Suma {
    val pfd = cr.openFileDescriptor(uri, "r")
        ?: throw IllegalStateException("no se ha podido abrir el fichero")
    pfd.use {
        if (vaciarCache) {
            Os.posix_fadvise(pfd.fileDescriptor, 0, 0, OsConstants.POSIX_FADV_DONTNEED)
        }
        val inicio = SystemClock.elapsedRealtimeNanos()
        val md = MessageDigest.getInstance("SHA-256")
        // Sin cerrar el FileInputStream: el descriptor es del ParcelFileDescriptor, que lo
        // cierra al salir del use.
        val entrada = DigestInputStream(FileInputStream(pfd.fileDescriptor), md)
        val buf = ByteArray(BLOQUE)
        var total = 0L
        while (true) {
            val n = entrada.read(buf)
            if (n < 0) break
            total += n
            progreso(total)
        }
        val segundos = (SystemClock.elapsedRealtimeNanos() - inicio) / 1e9
        return Suma(hex(md.digest()), total, segundos)
    }
}

fun hex(bytes: ByteArray): String =
    bytes.joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }

fun ahora(): String = LocalDateTime.now().format(DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss"))

fun decimal(valor: Double, cifras: Int = 1): String = String.format(Locale.ROOT, "%.${cifras}f", valor)

fun descripcion(e: Throwable): String = "${e.javaClass.simpleName}: ${e.message}"

fun lineaSuma(titulo: String, suma: Suma, primera: String?): String {
    val comparacion = when (primera) {
        null -> "sin primera lectura con la que comparar"
        suma.sha256 -> "coincide con la primera"
        else -> "NO coincide con la primera"
    }
    return "$titulo: ${decimal(suma.mbPorSegundo)} MB/s (${decimal(suma.segundos)} s, " +
        "${decimal(suma.bytes / 1e6)} MB), sha256 ${suma.sha256}, $comparacion"
}
