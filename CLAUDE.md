# media-management

## Hotfix

Para lo que Seguridad marca como urgente y no puede esperar a la release. Si `develop` es igual
a `main`, no hace falta: el arreglo va a `develop` y se suelta como una release normal.

**Rama.** `hotfix/<nombre>-<N>` desde `origin/main` (N, el issue de GitHub) y PR a `main`, en
borrador mientras se revisa. Antes del merge, la rama tiene que estar sobre la cabeza de `main`:
así el árbol del merge es el que se ha probado, y la CI promueve esa imagen en vez de construir
otra.

**Qué entra:**
- El arreglo mínimo: la imagen base, la dependencia afectada a la versión corregida, el parche
  de código o quitar la parte vulnerable.
- `scripts/hotfix-comprobar.sh`, cambiado para que falle si la imagen no lleva la versión
  corregida o si queda abierta alguna entrada al código vulnerable.
- Lo que haga falta para que pasen los gates de `main` (fuentes del lockfile, `pip-audit` y
  Trivy) y la línea de `docs/` que cambie.

**Qué no entra:** otras actualizaciones, avisos no urgentes, features, refactors ni cambios de
esquema. Si el arreglo pide uno, el plan lo dice y Andrés lo acepta antes de empezar.

**Qué hace la CI:**
- En el PR, además de `Checks del PR`, `hotfix.yml` construye la imagen, la prueba con el modo
  demo y las pruebas de navegador, la publica como `:hotfix-<árbol>` y la atesta. El digest
  probado queda en el resumen del run.
- Al mergear, `image.yml` promueve ese mismo digest a `latest`. Si no puede, construye otra
  imagen, la prueba en el mismo run y dice el motivo en el resumen. No se despliega nada sin ese
  run en verde.

El detalle, en [`docs/tecnico.md`](docs/tecnico.md), "CI".

**Vuelta a `develop`**, el mismo día del merge: rama `sync/main-a-develop-<N>` desde
`origin/develop`, `git merge origin/main` sin rebase, y PR a `develop` que se mergea con merge
commit, nunca con squash. Con squash, `main` no queda como antecesor de `develop` y la release
siguiente nace en conflicto.
