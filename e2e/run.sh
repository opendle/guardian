#!/bin/sh
# Full-stack e2e: the Docker image, the dev Mac app, the extension it installs. Skill: full-stack-e2e.
# Env: E2E_PORT (18790), E2E_LLM=1 (real LLM calls, key from ../.env), E2E_SKIP_BUILD=1.
# Extra args go to `playwright test`.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PORT=${E2E_PORT:-18790}
NAME=pc-e2e-$PORT
APP="$ROOT/macos/build/DerivedData/Build/Products/Debug/Parental Control Dev.app/Contents/MacOS/Parental Control Dev"

if pgrep -x "Parental Control Dev" >/dev/null; then
  echo "Parental Control Dev already runs. Stop it first." >&2
  exit 1
fi
if lsof -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Port $PORT is in use. Set E2E_PORT." >&2
  exit 1
fi
if [ "${E2E_LLM:-}" = 1 ] && [ ! -f "$ROOT/.env" ]; then
  echo "E2E_LLM=1 needs LLM_* in $ROOT/.env." >&2
  exit 1
fi

[ -d "$ROOT/e2e/node_modules" ] || (cd "$ROOT/e2e" && pnpm install --frozen-lockfile)
if [ "${E2E_SKIP_BUILD:-}" != 1 ]; then
  make -C "$ROOT" docker
  make -C "$ROOT/extension" build
  make -C "$ROOT/macos" build-dev
fi

TMP=$(mktemp -d "${TMPDIR:-/tmp}/pc-e2e.XXXXXX")
cleanup() {
  pkill -x "Parental Control Dev" 2>/dev/null || true
  mkdir -p "$ROOT/e2e/test-results"
  cp "$TMP/mac.log" "$ROOT/e2e/test-results/mac.log" 2>/dev/null || true
  docker logs "$NAME" >"$ROOT/e2e/test-results/server.log" 2>&1 || true
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  make -C "$ROOT/macos" clean-dev-state >/dev/null 2>&1 || true
  rm -rf "$TMP"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

make -C "$ROOT/macos" clean-dev-state >/dev/null 2>&1 || true
swiftc -O -o "$TMP/ax" "$ROOT/e2e/mac/ax.swift"

mkdir "$TMP/data"
if [ "${E2E_LLM:-}" = 1 ]; then ENV_FILE="$ROOT/.env"; else ENV_FILE=/dev/null; fi
docker run -d --name "$NAME" -p "127.0.0.1:$PORT:8787" -v "$TMP/data:/data" \
  -e "PUBLIC_URL=http://localhost:$PORT" -e TZ=Europe/Paris --env-file "$ENV_FILE" parental-control:dev >/dev/null
i=0
until curl -sf "localhost:$PORT/healthz" >/dev/null; do
  i=$((i + 1))
  [ $i -lt 60 ] || { echo "server did not start" >&2; exit 1; }
  sleep 0.5
done

cd "$ROOT/e2e"
E2E_BASE="http://localhost:$PORT" E2E_CONTAINER="$NAME" E2E_MAC_APP="$APP" E2E_AX="$TMP/ax" E2E_TMP="$TMP" \
  pnpm exec playwright test "$@"
