#!/usr/bin/env bash
# Lo que tiene de propio cada hotfix, comprobado sobre la imagen ya construida.
# Uso: scripts/hotfix-comprobar.sh <imagen> <url del panel en modo demo>
#
# Cada hotfix cambia este script para que falle si la imagen no lleva la versión corregida
# o si queda abierta alguna entrada al código vulnerable. Mientras no hay ninguno en curso,
# solo enseña la versión de Python.
set -euo pipefail

imagen=${1:?falta la imagen}
url=${2:?falta la URL del panel}

version=$(docker run --rm --network none --entrypoint python3 "$imagen" \
  -c 'import platform; print(platform.python_version())')
echo "Python $version en $imagen, con el modo demo en $url"
