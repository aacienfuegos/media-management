# media-management

Panel para gestionar una biblioteca de media personal y compartir ficheros con
enlaces de descarga, pensado para un homelab.

- **Catálogo** de las raíces declaradas en configuración, con metadatos (fecha de
  captura, duración, resolución), miniaturas de Jellyfin y estado de indexado.
- **Manifiesto** JSON versionado para otras apps (contrato v1) y una **API** de lectura
  (`/api/v1`) con tokens.
- **Enlaces de descarga** sobre ficheros que ya existen: caducidad obligatoria, modo
  abierto, con contraseña o por solicitud con aprobación persona a persona, y registro
  de quién descarga qué y desde dónde.
- **Papelera** que solo mueve ficheros (el vaciado lo hace el host) y renombrado donde
  la raíz lo permite.
- **Subida de buceo** desde el navegador del móvil: clips de la cámara por trozos,
  reanudable, con el SHA-256 comprobado al terminar. Lo subido queda en una carpeta de
  entrada que el host comprueba y pasa a `buceo/`.

La interfaz y la documentación están en español.

## Arquitectura

```
internet ─► Traefik ─► nginx ─► público (FastAPI)      enlaces, tickets, solicitudes
LAN      ─► Traefik + forward-auth ─► panel (FastAPI + Jinja)
LAN      ─► Traefik ─► API (FastAPI)                   /api/v1, solo tokens
                          worker                        escaneo, manifiesto, miniaturas
```

Un paquete, cuatro puntos de entrada, sin routers compartidos. Cada proceso contiene
solo sus rutas: el público no tiene código de administración y la API no contiene el
código que lee la identidad del proxy de autenticación.

Dos SQLite en WAL, separadas por quién escribe: `main.db` (catálogo, enlaces,
concesiones, tokens, auditoría) la escriben panel, API y worker; el público la abre en
solo lectura (por URI y por montaje) y solo escribe en `public.db`.

## Decisiones de seguridad

- **El token del enlace va en el fragmento** (`https://share.example.org/#<token>`): el
  navegador no lo envía nunca, así que no acaba en access logs, en el `Referer` ni en
  los bots de previsualización. La página lo manda en el cuerpo de un POST.
- **Abrir el enlace no consume nada.** Cada fichero se pide con un ticket firmado,
  ligado al enlace, al fichero y a la credencial, que dura 4 horas (o menos, si el
  enlace caduca antes) para poder reanudar. Cada petición, también cada `Range`,
  vuelve a comprobar que el enlace y la concesión siguen vivos.
- **Los bytes no pasan por Python**: nginx los sirve por `X-Accel-Redirect` desde una
  `location internal`. También el ZIP de un enlace: lo genera el worker en segundo
  plano (sin compresión, zip64 donde hace falta) en un directorio propio, y se sirve y
  se reanuda como cualquier fichero. Se rehace cuando cambia el contenido del enlace y
  se borra cuando el enlace deja de estar vivo.
- **El cliente nunca manda rutas**, solo identificadores; la ruta sale de la BD y se
  valida con `realpath` contra la raíz.
- **La app mueve, nunca desenlaza.** Borrar es un `rename` sin sobrescritura a una
  papelera fuera de las raíces; el host la vacía. En las raíces marcadas como
  `requires_second_copy`, no se borra nada que no conste en una segunda copia. Las
  únicas excepciones son los ZIP de los enlaces, datos derivados que el worker borra solo
  dentro de su directorio, y los ficheros a medias propios de la subida en `.subidas/`,
  que el panel borra por id al fallar o abandonarse.
- **La subida escribe solo en la entrada.** El panel recibe los trozos en
  `.subidas/<id>.part` (id del servidor) y, con el tamaño y el SHA-256 releídos, pasa el
  fichero a `entrada-buceo/<nombre>` y su `.sha256` al lado sin pisar nada. Solo acepta
  nombres de la cámara (`DJI_<14 dígitos>_<4 dígitos>_D.MP4|JPG`), rechaza lo que ya está
  en la biblioteca o en la entrada, y deja siempre libre `MM_UPLOAD_MIN_FREE_GB`. Las
  peticiones de la subida exigen `Sec-Fetch-Site`, `Origin` y el token CSRF en cabecera.
- **El endpoint de streaming de Jellyfin no pide autenticación**: hacia internet no sale
  nunca un ID ni una URL de Jellyfin. Las miniaturas se copian al crear el enlace, sin
  metadatos.
- Contraseñas con Argon2id, retardo creciente por enlace y bloqueo por IP (nunca por
  enlace). La IP real solo se acepta del proxy que hay delante.
- El texto que escriben los visitantes se trata como hostil: autoescape, CSP estricta
  sin `unsafe-inline` en todas las páginas, texto plano y longitud acotada.

## Probar en local

Solo hace falta Docker:

```sh
./demo.sh            # construye la imagen y arranca con datos de prueba
```

- Panel en <http://localhost:8002> como usuario `demo`. Un proxy local hace de
  Authentik; la app sigue aceptando la identidad solo si viene de él.
- Página pública de los enlaces en <http://localhost:8080>, API en
  <http://localhost:8003> (`/healthz` en verde).
- Una biblioteca sintética (`src/media_management/demo/fixtures`, 1,3 MB): vídeo 4K y
  HD, fotos con EXIF, un clip sin fecha (fuera del manifiesto), nombres fuera del
  patrón de cámara, un duplicado `(1)`, un clip que Jellyfin aún no ha indexado, la
  raíz `send` renombrable y `originales-120fps` con miniaturas prestadas de `buceo`.
- Un Jellyfin falso que sirve una miniatura por clip, y sin ntfy.

Los datos viven en `./demo-data` y sobreviven a los reinicios: lo que pruebes
(enlaces, papelera, renombrados) sigue ahí. `./demo.sh reset` los borra y el siguiente
arranque los vuelve a sembrar; `./demo.sh down`, `./demo.sh logs -f` y cualquier otro
comando de `docker compose` pasan tal cual. Las claves del demo se generan en
`.env.demo.keys` (ignorado por git).

Si cambias los fixtures (`uv run python deploy/demo/make_fixtures.py`, con ffmpeg y
exiv2), actualiza `deploy/demo/manifest.expected.json` con el manifiesto que genere el
demo: la CI lo compara clip a clip.

## Desarrollo

Requisitos: Python 3.15 y [uv](https://docs.astral.sh/uv/); `ffmpeg` para los vídeos
sintéticos de los tests; Docker para la prueba de integración con nginx (se salta sin
él).

```sh
uv sync
uv run pytest            # suite completa con datos sintéticos
uv run mypy              # tipos (estricto)
uv run pip-audit         # vulnerabilidades en dependencias
```

Las pruebas marcadas `local` usan datos reales que no están en el repo
(`fixtures/local/`, ignorado por git) y se saltan si no existen.

Para arrancar un proceso: `uv run media-management serve panel|api|public` o
`uv run media-management worker`, con la configuración en variables `MM_*` (ver
`.env.example` y `src/media_management/settings.py`). Las raíces se declaran en un
TOML (`deploy/roots.example.toml`).

La subida de buceo usa dos variables del panel: `MM_UPLOAD_MIN_FREE_GB` (GB que tienen
que quedar libres en la base de media, 200 por defecto) y `MM_UPLOAD_ABANDON_DAYS` (días
sin trozos nuevos tras los que se borra una subida a medias, 7 por defecto). En
`compose.yaml` se interpolan desde `UPLOAD_MIN_FREE_GB` y `UPLOAD_ABANDON_DAYS`.
`tests/test_upload_js.py` necesita `node` para probar el SHA-256 del navegador: en local
se salta sin él y en la CI falla.

La página "Comprobar X9" está apagada por defecto y se enciende con `MM_X9_CHECK=true` en
el panel; `compose.yaml` no pasa esa variable.

### Pruebas de navegador

`e2e/` tiene pruebas con Playwright contra el modo demo: el panel, los tres tipos de
enlace, revocar, la papelera, el renombrado, la subida de buceo y el ancho de móvil.
`uv run pytest` no las recoge; se lanzan con el demo levantado:

```sh
./demo.sh up -d
uv run playwright install chromium     # una vez; en Linux, --with-deps si faltan librerías
uv run pytest e2e -m e2e --browser chromium --tracing retain-on-failure \
    --screenshot only-on-failure --video off --output test-results
```

Prueban contra `http://127.0.0.1:8002` y escriben en `demo-data/media` (variables
`E2E_PANEL_URL` y `E2E_MEDIA_DIR`), y se niegan a arrancar si el panel no está en
`127.0.0.1` o `localhost` o si la media no tiene el `.demo-root` del demo. Cada prueba
copia sus propios ficheros a `demo-data/media/send/` y crea sus enlaces, y la de la subida
crea `demo-data/media/entrada-buceo/` y `demo-data/media/.subidas/`, que la siembra del
demo no trae. No borran nada: `./demo.sh reset` lo limpia todo. La subida necesita que
queden libres los GB de `UPLOAD_MIN_FREE_GB` (200 por defecto). La CI arranca el demo con
`UPLOAD_MIN_FREE_GB=1 API_RATE=600r/m ./demo.sh up -d --build`, y en local se puede hacer
igual; sin esas dos variables siguen los valores de `compose.yaml`. Las trazas de las que
fallan quedan en `test-results/` (`uv run playwright show-trace <zip>`).

## Despliegue

Imagen en `ghcr.io` construida por la Action en cada push a `develop` (`staging`) y
`main` (`latest`). Cómo darlo de alta, qué necesita del host y el traspaso del
manifiesto: [`deploy/README.md`](deploy/README.md).

## API

OpenAPI en `/api/v1/openapi.json`. Autenticación: `Authorization: Bearer <token>`, con
tokens de solo lectura creados desde el panel.

| Método | Ruta | |
|---|---|---|
| GET | `/api/v1/roots` | raíces con sus propiedades y totales |
| GET | `/api/v1/roots/{root}/files?page=&page_size=&kind=` | ficheros presentes, paginado |
| GET | `/api/v1/files/{id}` | detalle de un fichero |
| GET | `/api/v1/manifest` | el manifiesto, byte a byte igual que el fichero; `ETag` + `If-None-Match` → `304` |
| GET | `/healthz` | estado real: raíces montadas, export de IDs fresco, Jellyfin, worker |
