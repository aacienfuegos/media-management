# Técnico

Cómo está construido media-management, sacado del código. `src/` abrevia
`src/media_management/`. Las referencias de trabajo son [`README.md`](../README.md) (uso, demo,
desarrollo y API), [`deploy/README.md`](../deploy/README.md) (despliegue) y
[`CLAUDE.md`](../CLAUDE.md), que solo tiene el procedimiento de hotfix. Este documento no repite
ninguno de los tres: los resume y remite a ellos.

## Stack

| Pieza | Qué se usa | Fuente |
|---|---|---|
| Lenguaje | Python 3.15 | `pyproject.toml` (`requires-python`), `.python-version`, `Dockerfile:1,10` |
| Gestor de dependencias | uv, con `uv.lock` | `README.md`, "Desarrollo"; `.github/workflows/image.yml` |
| Web | FastAPI servido con uvicorn, sin `proxy_headers` | `src/cli.py:14-27` |
| Plantillas del panel | Jinja2 con autoescape | `src/panel/deps.py:18-19` |
| Página pública | HTML estático más JavaScript sin framework | `src/public/static/index.html`, `share-ui.js`, `share.js` |
| Base de datos | Dos SQLite en WAL, con aiosqlite | `src/db.py:45-62` |
| Contenedor | Una imagen con UID 10001 y las actualizaciones de seguridad de Debian aplicadas al construir; `compose.yaml` sustituye el UID por `APP_UID`/`APP_GID` | `Dockerfile:14,17,21`, `compose.yaml:9` |
| Delante del público | nginx, que sirve los bytes con `X-Accel-Redirect` | `src/public/routes.py:236-239`, `deploy/nginx/share.conf.template:67-82` |
| Tipos | mypy estricto sobre `src/` | `pyproject.toml`, `[tool.mypy]` |
| Tests | pytest, con marcas `local` (datos reales fuera del repo), `docker` y `e2e` (navegador con Playwright contra el modo demo, en `e2e/`, fuera de `testpaths`) | `pyproject.toml`, `[tool.pytest.ini_options]`; `e2e/conftest.py` |

## Procesos

Un solo paquete con cuatro puntos de entrada (`src/cli.py:7-11`, `src/cli.py:43-47`):

| Proceso | Puerto por defecto | Qué hace | Monta | Fuente |
|---|---|---|---|---|
| `panel` | 8002 | Administración, plantillas Jinja; subida de buceo y su limpieza periódica; comprobación del X9 | `panel/`, `uploads.py`, `x9.py` | `src/panel/app.py` |
| `api` | 8003 | `/api/v1`, solo lectura con token | `api/` | `src/api/app.py:16-37` |
| `public` | 8001 | Página del enlace, tickets, solicitudes | `public/` | `src/public/app.py:58-93` |
| `worker` | (no escucha) | Escaneo, manifiesto, miniaturas, papelera, ZIP | `worker.py`, `zips.py` | `src/worker.py:152-169` |

Hay además dos subcomandos de apoyo: `compare` (compara dos manifiestos clip a clip) y
`demo-seed` (siembra el modo demo) (`src/cli.py:48-53`).

### Por qué están separados

- **Cada proceso contiene solo sus rutas.** El público no importa nada del panel y la
  API no contiene el código que lee la cabecera de identidad del proxy
  (`README.md`, "Arquitectura"; `src/api/deps.py:20-21`). Los routers del panel se montan
  solo en `src/panel/app.py:106-110`; el público monta un único router
  (`src/public/app.py:92`).
- **Una clave por proceso.** El panel exige `MM_CSRF_KEY` y el público `MM_TICKET_KEY`,
  cada una de al menos 32 caracteres; comprometer el público no da nada contra el panel
  (`src/settings.py:18-21`, `src/settings.py:84-87`, `src/panel/app.py:25`,
  `src/public/app.py:60`).
- **Cada proceso decide de quién se fía.** uvicorn arranca sin `proxy_headers`: el panel
  solo acepta identidad desde `MM_TRUSTED_PROXIES` y el público solo cree la IP real que
  manda nginx desde `MM_TRUSTED_NGINX` (`src/cli.py:21-22`, `src/panel/deps.py:83-96`,
  `src/public/guard.py:12-22`).
- **El público no puede escribir en `main.db`.** La abre con `mode=ro` y el contenedor la
  monta en solo lectura (`src/public/app.py:23-28`, `compose.yaml`, servicio `public`).
- **El público no habla con Jellyfin.** Las miniaturas se copian, sin metadatos, al crear
  el enlace (`src/panel/links_routes.py:80-85`, `src/links.py:87-104`).

## Límites de diseño

- **Los bytes no pasan por Python.** El público valida el ticket y responde con
  `X-Accel-Redirect` a una `location internal` de nginx, tanto para ficheros
  (`/_protected/`) como para ZIP (`/_zips/`) (`src/public/routes.py:195-239`,
  `deploy/nginx/share.conf.template:67-82`).
- **El cliente nunca manda rutas**, solo identificadores; la ruta sale de la BD y se
  resuelve con `realpath` dentro de la raíz (`src/roots.py:103-116`,
  `src/links.py:70-84`).
- **La app mueve y nunca borra la biblioteca.** Borrar es un `rename` sin sobrescritura
  (`RENAME_NOREPLACE`) a `<base>/.trash/` en el mismo sistema de ficheros
  (`src/trash.py:1-8`, `src/trash.py:30-32`); la papelera no puede solaparse con ninguna
  raíz (`src/roots.py:61-62`). La excepción son los ZIP, que el worker borra solo dentro
  de `MM_ZIPS_DIR` y solo con nombres suyos (`src/zips.py:14-15`, `src/zips.py:42`), y que
  no se generan ni se borran sin el marcador `.zips-root` (`src/zips.py:129-132`).
- **La subida de buceo solo escribe en dos carpetas fijas.** El panel escribe en
  `entrada-buceo/` y `.subidas/`, bajo la base de media, y solo lee `.entrada-proceso/`;
  son fijas porque son el contrato con el script del host que mueve lo subido a `buceo/`
  (CIE-1704), y ninguna puede solaparse con una raíz (`src/settings.py`,
  `src/roots.py`). Solo el panel tiene rutas de subida; ni la API ni el público
  (`tests/test_upload.py`). El fichero a medias se llama por un id del servidor
  (`.subidas/<id>.part`), se abre con `O_NOFOLLOW` y el nombre del cliente solo se usa,
  validado con `fullmatch`, para componer `entrada-buceo/<nombre>` y su `.sha256`. Trozos
  de 1 a 16 MiB; los JSON, de 256 KiB como mucho, contados según llegan
  (`src/panel/deps.py`, `read_body` y `json_body`). El paso a la entrada es `rename_noreplace`, nunca un
  `rename` que pise (`src/uploads.py`).
- **La comprobación del X9 solo escribe en `main.db`.** Apagada por defecto: el panel solo monta
  sus rutas con `MM_X9_CHECK=true` (`src/panel/app.py`). Sus dos llamadas
  (`src/panel/x9_routes.py`, `src/x9.py`) reciben nombres, tamaños y sumas, nunca
  contenido; validan cada nombre con el patrón de la cámara anclado antes de tocar disco o
  BD; consultan la biblioteca por el índice de nombres de `uploads._library_index`, sin
  componer rutas con lo que manda el cliente; y solo escriben filas de `x9_seen`. No leen
  nada del host (ni `/var/lib/buceo-entrada/sumas/`). Solo el panel las tiene
  (`tests/test_x9.py`). El SHA-256 de los ficheros de la SD y del X9 lo calcula el
  navegador (`src/panel/static/x9check.js`).
- **La segunda excepción al borrado: los ficheros a medias propios.** Al fallar o
  abandonarse una subida, el panel borra `.subidas/<id>.part` y `.subidas/<id>.sha256`,
  solo por id de la tabla `uploads` y con `dir_fd`, sin recorrer la carpeta
  (`src/uploads.py`, `_discard`; `tests/test_uploads_logic.py` comprueba sobre el AST que
  no hay otro borrado). La limpieza de abandonadas (sin trozos en
  `MM_UPLOAD_ABANDON_DAYS`, 7 por defecto) corre en el panel al arrancar y cada hora,
  bajo el mismo lock que los trozos; el worker no puede porque monta la biblioteca en
  solo lectura.
- **Sin centinela no se toca nada.** Si falta `.media-root` en la base de media, el worker
  no escanea y el panel no mueve ni renombra (`src/roots.py:119-130`,
  `src/panel/trash_routes.py:25-28`).
- **Cabeceras de seguridad en los tres procesos web**: CSP sin `unsafe-inline`,
  `nosniff`, `X-Frame-Options: DENY`, COOP/CORP `same-origin` y `no-store` por defecto
  (`src/web.py:5-20`). El panel usa `Referrer-Policy: same-origin` para que el CSRF pueda
  comprobar `Origin` (`src/panel/app.py:37-39`).
- **Logs en JSON a stdout**, sin el `INFO` de httpx porque la URL de una miniatura lleva un
  ID de Jellyfin (`src/logs.py:29-38`). El público no tiene access log propio
  (`src/cli.py:23-27`).
- **Configuración por variables `MM_*`** con pydantic-settings, sin leer ficheros `.env`
  (`src/settings.py:11-12`). Los nombres de variable están en `.env.example`.

## Dependencias

De ejecución (`pyproject.toml`, `dependencies`): `fastapi`, `uvicorn`, `jinja2`,
`pydantic-settings`, `aiosqlite`, `httpx` (Jellyfin y ntfy), `argon2-cffi` (contraseñas de
enlaces) y `python-multipart` (formularios del panel). De desarrollo
(`[dependency-groups]`): `pytest`, `pip-audit`, `mypy`, `playwright` y `pytest-playwright`
(las dos últimas con `==`, para las pruebas de navegador de `e2e/`). Las versiones exactas
están en `uv.lock`. La imagen instala con `--no-dev` y no lleva ninguna de desarrollo.

## Servicios externos

| Servicio | Para qué | Quién lo usa | Fuente |
|---|---|---|---|
| Proxy de autenticación (Authentik detrás de Traefik) | Identidad del panel por cabecera | `panel` | `src/panel/deps.py:83-96` |
| Jellyfin | Miniaturas y comprobación de que responde | `panel`, `worker`, `/healthz` | `src/jellyfin.py:103-120`, `src/health.py:17` |
| Export de IDs de Jellyfin | Fichero ruta-ID que genera un timer del host; base del manifiesto | `worker`, `/healthz` | `src/jellyfin.py:45-53`, `deploy/host/jellyfin-ids-export.py` |
| ntfy | Aviso de cada solicitud de acceso | `public` | `src/notify.py:14-32` |
| nginx | Delante del público; sirve los bytes | `public` | `deploy/nginx/share.conf.template` |

Las URL de estos servicios son configuración (`MM_JELLYFIN_URL`, `MM_NTFY_URL`,
`MM_PANEL_URL`, `MM_PUBLIC_URL`; `src/settings.py:23-43`) y no están en el repo salvo como
valores de ejemplo. Cómo darlos de alta: `deploy/README.md`.

## Desarrollo

Requisitos, comandos (`uv sync`, `uv run pytest`, `uv run mypy`, `uv run pip-audit`) y cómo
arrancar cada proceso en local: `README.md`, "Desarrollo". El modo demo con Docker, que
levanta un proxy de cabeceras y un Jellyfin falsos: `README.md`, "Probar en local", y
`demo.sh`.

## CI

Cuatro workflows. Los tres primeros, con el mismo gate del lock como primer paso:

- `.github/workflows/pr.yml` (`Checks del PR`), en cada PR a `develop` y `main`: el gate
  del lock, `pip-audit --strict` sobre `uv export` antes de instalar nada, y después
  `uv sync --frozen`, `mypy` y `pytest -q` (con `-rs` desde `pyproject.toml`, para que la
  salida liste los tests saltados). Es el check obligatorio del ruleset de `develop`.
  Entre los tests, `tests/test_upload_js.py` prueba `sha256.js` con `node` y falla en la
  CI si no lo hay. Después, las pruebas de navegador: instala Chromium con el CLI de
  `playwright` del lock (`playwright install --with-deps chromium`), arranca el modo demo
  (`./demo.sh up -d --build`), espera a `/healthz`, al panel y a la página pública, y corre
  `pytest e2e -m e2e` con Chromium sin cabeza. El arranque lleva `API_RATE=600r/m` y
  `UPLOAD_MIN_FREE_GB=1` solo ahí: las pruebas hacen desde una misma IP más peticiones a
  `/api/` que los 30 r/m de siempre, y el runner no tiene los 200 GB libres que pide la
  subida. Si alguna prueba falla, sube el artefacto `e2e-fallos` (traza y captura de las
  que fallan, 14 días) y saca `./demo.sh logs`; con todo en verde no sube nada. El job
  tiene `timeout-minutes: 30`. Las pruebas cortan toda petición del navegador a un host
  que no sea `127.0.0.1` ni `localhost` y fallan si hay alguna, o si una página lanza un
  error de JavaScript (`e2e/conftest.py`).
- `.github/workflows/image.yml`, en cada push a `develop` y `main`:
  1. `checks`: el gate del lock, `uv sync --frozen`, `mypy`, `pytest -q` y `pip-audit`.
  2. `demo`: arranca el modo demo, exige los cuatro chequeos de `/healthz` en verde, que el
     panel responda a través del proxy de cabeceras y que el manifiesto sea igual al
     esperado (`deploy/demo/manifest.expected.json`).
  3. `build`, detrás de `checks` y `demo`: construye la imagen, la escanea con Trivy
     (bloquea con HIGH o CRITICAL que tengan arreglo) y la publica en `ghcr.io` con la
     etiqueta `staging` (`develop`) o `latest` (`main`). La etapa final (`runtime`) aplica
     las actualizaciones de seguridad de Debian y no sale de la caché
     (`no-cache-filters: runtime`), porque la base de Docker tarda días en recogerlas; la
     etapa `build` sí sale de caché. La imagen lleva la etiqueta
     `com.acienfuegos.migraciones`, el sha256 de la salida de
     `sha256sum src/media_management/schema_*.sql`: si cambia entre dos imágenes, ha cambiado
     el esquema.

  Solo en `main`, además:
  - `promover`, detrás de `checks` y `demo` y sin `checkout`: si `hotfix.yml` ya probó una imagen
    de este mismo árbol, la pone en `latest` y `build` no corre. Pide a la API el árbol del commit,
    resuelve `:hotfix-<árbol>` a un digest una sola vez y desde ahí solo usa ese digest. Exige una
    atestación de `hotfix.yml` cuyo commit tenga el árbol de `main`, repite Trivy, copia el
    manifiesto con `imagetools create --prefer-index=false` (sin esa opción lo envuelve en un
    índice y el digest cambia) y comprueba que `latest` da el mismo digest. Si no hay etiqueta, no
    verifica, es de otro árbol, la API no responde o Trivy la para, `build` construye como
    siempre y el resumen del run dice el motivo. Si lo que falla es la copia a `latest`, el run
    queda en rojo y no se construye nada.
  - `probar`, detrás de `build`: prueba por su digest la imagen que se acaba de construir, con
    `.github/actions/probar-imagen`.

  En las dos ramas, al final:
  - `atestar`: firma con `actions/attest` el digest publicado y sube la atestación a GitHub y a
    `ghcr.io`. Es el único trabajo de este workflow con `id-token: write` y no lleva `checkout` ni
    ejecuta nada del repo o de la imagen.
    - En `main`, el digest que ha quedado en `latest`, el promovido o el que ha dado el
      `docker push`. Si la imagen es construida, espera a que `probar` pase: sin probar no llega a
      tener atestación de producción.
    - En `develop`, el que ha dado el `docker push` de `staging`, sin pasar por `probar`, que solo
      corre en `main`. Si otro push cancela el run entre el `docker push` y la firma, `staging`
      queda sin firmar hasta el build siguiente.

  Para comprobar un digest de producción antes de desplegarlo:

  ```bash
  gh attestation verify oci://ghcr.io/aacienfuegos/media-management@sha256:<digest> \
    --repo aacienfuegos/media-management \
    --signer-workflow aacienfuegos/media-management/.github/workflows/image.yml \
    --source-ref refs/heads/main
  ```

  Y uno de staging:

  ```bash
  gh attestation verify oci://ghcr.io/aacienfuegos/media-management@sha256:<digest> \
    --repo aacienfuegos/media-management \
    --signer-workflow aacienfuegos/media-management/.github/workflows/image.yml \
    --source-ref refs/heads/develop
  ```

  Para producción, exige siempre `refs/heads/main`: el mismo fichero firma las dos ramas, y sin la
  referencia se aceptaría una imagen de staging.
- `.github/workflows/hotfix.yml` (`Imagen del hotfix`), en los PR a `main` desde una rama
  `hotfix/*` de este repo y por `workflow_dispatch`. No es un check obligatorio. Cuándo se usa,
  en [`CLAUDE.md`](../CLAUDE.md), "Hotfix". Tres trabajos, separados por permisos:
  1. `construir` (solo `contents: read`): el gate del lock y `pip-audit --strict` antes que nada,
     como en `pr.yml`; después, el build con las etiquetas de `image.yml`. Ni uv ni el build usan la
     caché de Actions: la comparten todos los commits del PR, y uno sin revisar podría dejar en ella
     código que acabara en la imagen que se firma. Guarda la imagen como artefacto y publica como
     salidas su sha256 y el árbol del commit construido, que en un PR es el de la mezcla de prueba.
  2. `probar` (solo `contents: read`): comprueba el sha256 del artefacto, lo carga, le pasa Trivy y
     lo prueba con `.github/actions/probar-imagen`, sin reconstruir.
  3. `publicar` (`packages`, `id-token` y `attestations`, de escritura), si los otros dos acaban
     bien: sin `checkout` y sin ejecutar nada del repo ni de la imagen, comprueba el sha256,
     empuja `:hotfix-<árbol>`, atesta el digest que da el push y lo deja en el resumen con el
     árbol y el commit. Ni producción ni staging bajan esa etiqueta.

  Lanzado a mano sin nada en `digest`, hace el circuito entero sobre la rama elegida. Con un
  `digest`, pasa el gate, porque la prueba instala el lock, y prueba esa imagen de `ghcr.io`: ni
  construye, ni pasa Trivy, ni publica.
- `.github/workflows/android-prueba.yml` (`App Android (prueba)`), en cada PR y cada push a
  `develop` que toquen `android/` o el propio fichero. No es obligatorio en el ruleset. Dos jobs:
  1. `compilar`, el único que ejecuta código del repo, sobre la cabeza del PR (no el merge con
     `develop`). Antes del primer `./gradlew`: `wrapper-validation`, la distribución de Gradle
     (`distributionUrl` de `services.gradle.org` y `distributionSha256Sum`, con lista blanca de
     líneas en `gradle-wrapper.properties`), que ningún `gradle.properties` toque
     `dependency.verification`, la lista de sumideros de escritura y borrado sobre
     `android/app/src` y los `.kt`/`.java` versionados (falla también con cualquier enlace
     simbólico), y `verification-metadata.xml` (solo `sha256`, `verify-metadata` en `true`, sin
     claves de confianza ni `<trust>` salvo `-sources.jar` y `-javadoc.jar`). Si falta ese
     fichero, lo genera, lo sube como artefacto `verification-metadata` (7 días) y falla. Con él,
     `./gradlew --dependency-verification=strict testReleaseUnitTest assembleRelease` y sube el
     APK sin firmar (`apk-sin-firmar`, un día).
  2. `firmar-y-comprobar`, en otra máquina, sin `checkout` ni nada del repo: firma con una clave
     desechable (`build-tools` de versión fija, por ruta absoluta), comprueba con `aapt2` que el
     APK solo pide `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_DATA_SYNC` y `POST_NOTIFICATIONS`,
     que el paquete es `com.aacienfuegos.buceo.prueba` y que no es `debuggable`, imprime el
     `sha256` en el log y en el resumen del run, y deja el artefacto `buceo-prueba-apk` (30 días).

  Sin secretos, sin `environment` y sin caché de Gradle, con acciones fijadas por SHA. La App de
  los agentes no puede empujar nada en `.github/workflows/`: el fichero lo sube Andrés, después de
  que el `ciso` revise el mismo blob en una rama `parche/`.

El gate del lock (paso "Fuentes del lockfile") exige que cada paquete de `uv.lock` venga del
índice de PyPI y que cada fichero (sdist y ruedas) sea uno de los que PyPI publica para el
nombre y la versión de su entrada, con ese hash. Lo consulta en
`https://pypi.org/pypi/<nombre>/<versión>/json`. Cada fichero solo puede llevar `url`,
`hash`, `size` y `upload-time`. Hace falta porque pip-audit audita el nombre y la versión de
la entrada, mientras que uv instala el fichero de la URL sin comparar su nombre con el de la
entrada. Si PyPI no responde, el paso falla y hay que relanzarlo. Va inline en los tres
workflows, con el bloque idéntico, para que un PR no pueda cambiarlo sin pasar por el dueño
de `.github/` (`.github/CODEOWNERS`). Va también en `image.yml` porque a `develop` y `main`
puede llegar un árbol que no pasó el check del PR (el check de `develop` no es estricto y
`main` no lo exige), y así `build` no publica sin él.

La acción `.github/actions/probar-imagen` es la prueba de una imagen ya construida: la etiqueta
como `media-management:demo`, arranca el modo demo con `./demo.sh up -d --no-build`, comprueba
que los cinco contenedores de la app corren esa imagen, espera los cuatro chequeos de `/healthz`
en verde, lanza `scripts/hotfix-comprobar.sh` y corre las pruebas de navegador de `pr.yml`.
Tampoco usa la caché de uv, por lo mismo que `construir`: su resultado decide si se firma.
`scripts/hotfix-comprobar.sh` es lo que cambia cada hotfix para exigir la versión corregida
dentro de la imagen; sin ninguno en curso, solo enseña la versión de Python.

## App Android (prueba)

`android/` es un proyecto Gradle de un módulo con el APK de diagnóstico de la app de buceo (solo
lectura, sin red, sin librerías). Qué mide, cómo se instala y cómo se compila, en
`android/README.md`. No entra en la imagen del panel (`.dockerignore`) y solo lo compila
`android-prueba.yml`.

## Despliegue

Fuera de este documento: [`deploy/README.md`](../deploy/README.md). En el repo solo hay
plantillas con valores de documentación (`deploy/README.md:3-6`).
