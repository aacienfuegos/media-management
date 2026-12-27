# App Android de buceo (prueba)

APK de diagnóstico `com.aacienfuegos.buceo.prueba`: una pantalla con botones y un texto. Sirve para
medir en el Poco, antes de escribir los requisitos de la app de verdad, cuatro cosas:

- si el permiso de carpeta sigue vivo al volver a enchufar los discos y al reiniciar el móvil;
- si el móvil ve la SD y el X9 a la vez;
- si una relectura inmediata sale de la caché y no del disco;
- si HyperOS corta un servicio en primer plano con la pantalla apagada.

Solo lee. No copia, no escribe, no borra ni sube nada, y no tiene red: el APK solo declara
`FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_DATA_SYNC` y `POST_NOTIFICATIONS`, y la CI falla con
cualquier otro permiso. Las carpetas se guardan solo con permiso de lectura.

## Qué hace cada botón

- **Elegir carpeta de la SD (DCIM)** y **Elegir carpeta del X9 (video)**: abren el selector de
  Android. Solo aceptan la carpeta `DCIM` de la raíz de la SD y la carpeta `video` de la raíz del
  X9. Cualquier otra (la raíz, una subcarpeta, la del otro botón o la memoria interna) se rechaza
  con un mensaje.
- **Listar**: recorre las dos carpetas enteras y da número de ficheros, GB y segundos.
- **Sumar**: busca el fichero más grande de la carpeta del X9 y calcula su SHA-256 dos veces: la
  primera y otra enseguida. Cada lectura da MB/s y si la suma coincide con la primera.
- **Releer tras volver a enchufar**: la misma suma, después de expulsar y volver a enchufar el X9,
  que deja la caché vacía. Si la segunda lectura va mucho más rápida que esta, la relectura
  inmediata salía de la caché.
- **Sumar con la pantalla apagada**: la suma dentro de un servicio en primer plano, con una
  notificación de progreso. Deja escrito el inicio, el fin, el resultado y, si Android lo para,
  el motivo o el último progreso.
- **Copiar resultado**: copia al portapapeles un solo texto con todo: modelo y versiones del
  móvil, volúmenes que ve (con el UUID de cada uno, el que reconoce la copia del M720q), estado
  de las dos carpetas y resultados.

Las lecturas van de una en una: mientras hay una en marcha, también la de la pantalla apagada, los
demás botones, salvo **Copiar resultado**, avisan y no hacen nada.

Los resultados se guardan en las preferencias de la app y siguen ahí después de reiniciar.

## Instalarla

Solo se instala el artefacto `buceo-prueba-apk` **del run que cite la tarjeta de CIE-2167**. Nunca
el último del PR ni uno de `develop`: cada run firma con una clave nueva y desechable, y la firma no
dice qué código lleva.

1. En el móvil, abre el enlace del run de la tarjeta y baja el artefacto `buceo-prueba-apk` (un zip).
2. Ábrelo con Archivos y comprueba que el `sha256` de `buceo-prueba.apk` es el de la tarjeta.
3. Instala `buceo-prueba.apk` (Android pedirá permitir la instalación desde Archivos).
4. Para instalar otra versión, desinstala antes la anterior: la clave cambia en cada run y Android
   no deja actualizar encima.

## La prueba en el Poco (unos diez minutos, estimación)

1. Abre la app con la SD y el X9 enchufados. Elige las dos carpetas.
2. Pulsa **Listar** y después **Sumar**, y espera a que terminen.
3. Expulsa los dos discos en Android, desenchúfalos y vuelve a enchufarlos. Pulsa **Releer tras
   volver a enchufar** y espera a que termine. Si da error de permiso, vuelve a elegir la carpeta
   `video` y repítelo: la primera suma se conserva.
4. Pulsa **Sumar con la pantalla apagada**, acepta las notificaciones y apaga la pantalla hasta que
   termine (la notificación lo dice al encender).
5. Reinicia el móvil y abre la app: el apartado "Carpetas" dice si los permisos siguen vivos.
6. Pulsa **Copiar resultado** y pega el texto en CIE-2167.

## Compilación

La compila solo la CI, en `.github/workflows/android-prueba.yml`, en cada PR a `develop` que toque
`android/`. El job `compilar` comprueba antes del primer `./gradlew` el wrapper de Gradle, la
distribución y su suma, los ajustes de verificación y que el código no use nada que escriba o
borre. Después compila con `--dependency-verification=strict` contra
`gradle/verification-metadata.xml`, con la suma `sha256` de cada dependencia. El job
`firmar-y-comprobar`, en otra máquina y sin ejecutar nada del repo, firma el APK con una clave
desechable, comprueba permisos, paquete y que no sea `debuggable`, e imprime su `sha256`.

No se compila en local. Si alguna vez hace falta, comprueba antes el wrapper
(`gradle/wrapper/gradle-wrapper.jar` contra las sumas que publica Gradle): abrir el proyecto en
Android Studio ya ejecuta los scripts de Gradle del repo.

Si cambia una dependencia (también la versión del plugin de Android), hay que regenerar
`gradle/verification-metadata.xml`: se borra de la rama, la CI lo genera, lo deja como artefacto
`verification-metadata` y falla; se revisa (solo `sha256`, `verify-metadata` en `true`, ningún
`<trust>` salvo los de `-sources.jar` y `-javadoc.jar`) y se sube.

## Estructura

- `settings.gradle.kts`: los repositorios, fijados aquí (Google solo para `com.android`, `androidx`
  y `com.google`).
- `app/src/main/java/.../Carpetas.kt`: qué carpeta vale para cada botón, con su test en `app/src/test/`.
- `Lecturas.kt`: recorrer el árbol y sumar un fichero, en solo lectura. El texto que compara las
  sumas tiene su test.
- `ServicioSuma.kt`: el servicio en primer plano de tipo `dataSync`.
- `MainActivity.kt`: la pantalla y el texto del resultado.
- Sin librerías: solo la biblioteca estándar de Kotlin y el plugin de Android. JUnit solo para el test.
