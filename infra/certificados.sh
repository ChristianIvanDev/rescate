#!/usr/bin/env bash
# Una autoridad propia y un certificado por máquina. pgBackRest solo acepta conexiones firmadas por ella.
set -euo pipefail
umask 077
carpeta=$1; shift
mkdir -p "$carpeta"; cd "$carpeta"
[ -f ca.crt ] || openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650 \
  -subj /CN=rescate-ca -keyout ca.key -out ca.crt 2>/dev/null
for maquina in "$@"; do
  [ -f "$maquina.crt" ] && continue
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj "/CN=$maquina" \
    -keyout "$maquina.key" -out "$maquina.csr" 2>/dev/null
  openssl x509 -req -in "$maquina.csr" -CA ca.crt -CAkey ca.key -CAcreateserial -days 825 \
    -extfile <(echo "subjectAltName=DNS:$maquina") -out "$maquina.crt" 2>/dev/null
  rm "$maquina.csr"
  echo "nuevo: $maquina"
done
