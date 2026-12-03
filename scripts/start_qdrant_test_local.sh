#!/bin/sh
# Eseguire dal progetto; tutti i dati restano sotto work/qdrant-local/server.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
SERVER="$ROOT/work/qdrant-local/server"
BINARY="$ROOT/work/qdrant-local/bin/qdrant"
if [ ! -x "$BINARY" ]; then
  echo "Binario Qdrant mancante: consultare StdForQuality_RAG/README.md" >&2
  exit 1
fi
mkdir -p "$SERVER"
cd "$SERVER"
export QDRANT__SERVICE__HOST=127.0.0.1
export QDRANT__SERVICE__HTTP_PORT=6343
export QDRANT__SERVICE__GRPC_PORT=6344
export QDRANT__TELEMETRY_DISABLED=true
exec "$BINARY"
