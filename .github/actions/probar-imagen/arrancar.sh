#!/usr/bin/env bash
# Arranca el modo demo con una imagen ya construida y comprueba que es la que corre.
# Uso, desde la raíz del repo: .github/actions/probar-imagen/arrancar.sh <imagen>
set -euo pipefail

imagen=${1:?falta la imagen}

docker image inspect "$imagen" > /dev/null 2>&1 || docker pull "$imagen"
docker tag "$imagen" media-management:demo
# --no-build manda sobre el pull_policy: build de compose.demo.local.yaml.
./demo.sh up -d --no-build

esperada=$(docker image inspect --format '{{.Id}}' "$imagen")
for servicio in demo-seed worker panel api public; do
  contenedor=$(./demo.sh ps -a -q "$servicio")
  corre=$(docker inspect --format '{{.Image}}' "$contenedor")
  if [ "$corre" != "$esperada" ]; then
    echo "::error::$servicio corre $corre y no la imagen que se prueba, $esperada"
    exit 1
  fi
  echo "$servicio: $corre"
done

salud=$(mktemp)
for _ in $(seq 60); do
  curl -fsS http://127.0.0.1:8003/healthz > "$salud" && break
  sleep 2
done
cat "$salud"
jq -e '.ok and .media.ok and .jellyfin_ids_export.ok and .jellyfin.ok and .worker.ok' "$salud"
curl -fsS -o /dev/null http://127.0.0.1:8002/
curl -fsS -o /dev/null http://localhost:8080/
