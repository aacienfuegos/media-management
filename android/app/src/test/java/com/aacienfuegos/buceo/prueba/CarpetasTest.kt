package com.aacienfuegos.buceo.prueba

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CarpetasTest {
    private fun rechazada(documentId: String, disco: Disco) {
        val v = validarCarpeta(documentId, disco)
        assertTrue("$documentId para ${disco.etiqueta} tendría que rechazarse y da $v", v is Validacion.Rechazada)
    }

    @Test
    fun aceptaDcimEnLaSd() {
        assertEquals(Validacion.Aceptada, validarCarpeta("ABCD-1234:DCIM", Disco.SD))
    }

    @Test
    fun aceptaVideoEnElX9() {
        assertEquals(Validacion.Aceptada, validarCarpeta("ABCD-1234:video", Disco.X9))
    }

    @Test
    fun rechazaLaRaiz() {
        rechazada("ABCD-1234:", Disco.SD)
        rechazada("ABCD-1234:", Disco.X9)
    }

    @Test
    fun rechazaVideoDentroDeDocumentos() {
        rechazada("ABCD-1234:Documentos/video", Disco.X9)
    }

    @Test
    fun rechazaUnaSubcarpetaDeDcim() {
        rechazada("ABCD-1234:DCIM/100MEDIA", Disco.SD)
    }

    @Test
    fun rechazaLaMemoriaInterna() {
        rechazada("primary:DCIM", Disco.SD)
        rechazada("primary:video", Disco.X9)
    }

    @Test
    fun rechazaLaCarpetaDelOtroBoton() {
        rechazada("ABCD-1234:video", Disco.SD)
        rechazada("ABCD-1234:DCIM", Disco.X9)
    }

    @Test
    fun rechazaSinVolumenOConMayusculasDistintas() {
        rechazada("DCIM", Disco.SD)
        rechazada(":DCIM", Disco.SD)
        rechazada("ABCD-1234:dcim", Disco.SD)
        rechazada("ABCD-1234:Video", Disco.X9)
        rechazada("ABCD-1234:DCIM/", Disco.SD)
    }

    @Test
    fun soloAceptaElProveedorDelSistema() {
        assertEquals(Validacion.Aceptada, validarProveedor("com.android.externalstorage.documents"))
        assertTrue(validarProveedor("com.otra.app.documents") is Validacion.Rechazada)
        assertTrue(validarProveedor(null) is Validacion.Rechazada)
    }
}
