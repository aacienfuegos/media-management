package com.aacienfuegos.buceo.prueba

/** Los dos botones de carpeta: la SD de la cámara y el disco X9. */
enum class Disco(val etiqueta: String, val carpeta: String) {
    SD("SD", "DCIM"),
    X9("X9", "video"),
}

sealed interface Validacion {
    data object Aceptada : Validacion

    data class Rechazada(val motivo: String) : Validacion
}

/** Proveedor de los volúmenes del móvil (memoria interna, SD y discos USB). */
const val PROVEEDOR_ALMACENAMIENTO = "com.android.externalstorage.documents"

private val VOLUMEN = Regex("[A-Za-z0-9-]+")

/** El árbol tiene que venir del proveedor de almacenamiento del sistema, no de otra app. */
fun validarProveedor(authority: String?): Validacion =
    if (authority == PROVEEDOR_ALMACENAMIENTO) {
        Validacion.Aceptada
    } else {
        Validacion.Rechazada("La carpeta no es de un disco del móvil (proveedor \"$authority\").")
    }

/**
 * Decide si el árbol elegido vale para el botón [disco] a partir de su documentId
 * (DocumentsContract.getTreeDocumentId). Solo vale exactamente "<volumen>:DCIM" para la SD y
 * "<volumen>:video" para el X9, en un volumen externo (nunca "primary").
 */
fun validarCarpeta(documentId: String, disco: Disco): Validacion {
    val dosPuntos = documentId.indexOf(':')
    if (dosPuntos < 0) {
        return Validacion.Rechazada("El identificador \"$documentId\" no tiene volumen.")
    }
    val volumen = documentId.substring(0, dosPuntos)
    val ruta = documentId.substring(dosPuntos + 1)
    if (!VOLUMEN.matches(volumen)) {
        return Validacion.Rechazada("El volumen \"$volumen\" no es un disco externo.")
    }
    if (volumen.equals("primary", ignoreCase = true)) {
        return Validacion.Rechazada(
            "Es la memoria interna del móvil: elige la carpeta ${disco.carpeta} del disco ${disco.etiqueta}.",
        )
    }
    if (ruta == disco.carpeta) {
        return Validacion.Aceptada
    }
    val otro = Disco.entries.firstOrNull { it != disco && it.carpeta == ruta }
    val motivo = when {
        ruta.isEmpty() -> "Es la raíz del disco: elige la carpeta ${disco.carpeta}."
        otro != null -> "Es la carpeta del botón ${otro.etiqueta}: para ${disco.etiqueta}, elige ${disco.carpeta}."
        else -> "La carpeta \"$ruta\" no vale: para ${disco.etiqueta}, elige ${disco.carpeta} en la raíz del disco."
    }
    return Validacion.Rechazada(motivo)
}
