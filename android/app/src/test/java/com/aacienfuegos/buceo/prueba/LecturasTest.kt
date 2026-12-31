package com.aacienfuegos.buceo.prueba

import org.junit.Assert.assertTrue
import org.junit.Test

class LecturasTest {
    private val suma = Suma(sha256 = "abc123", bytes = 8_000_000, segundos = 2.0)

    private fun comprobar(primera: String?, esperado: String) {
        val linea = lineaSuma("Lectura", suma, primera)
        assertTrue(linea, linea.endsWith("sha256 abc123, $esperado"))
    }

    @Test
    fun `sin primera lectura guardada no se compara`() =
        comprobar(null, "sin primera lectura con la que comparar")

    @Test
    fun `con la primera lectura vacia no se compara`() =
        comprobar("", "sin primera lectura con la que comparar")

    @Test
    fun `la misma suma coincide`() = comprobar("abc123", "coincide con la primera")

    @Test
    fun `otra suma no coincide`() = comprobar("def456", "NO coincide con la primera")
}
