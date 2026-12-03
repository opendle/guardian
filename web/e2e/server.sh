#!/bin/sh
# Real server for e2e: fresh data dir, demo seed, serves web/dist on $E2E_PORT.
set -eu
cd "$(dirname "$0")/../../server"
export DATA_DIR="$E2E_DATA" PC_DEV=1 PC_NO_DOTENV=1 PUBLIC_URL="http://localhost:$E2E_PORT"
export WEB_DIST="$(cd ../web && pwd)/dist" TZ="${E2E_TZ:-Europe/Paris}"
rm -rf "$DATA_DIR"
mkdir -p "$DATA_DIR"
uv run --quiet pc-admin demo-seed >/dev/null
mkdir -p "$DATA_DIR/updates/macos"
cat >"$DATA_DIR/updates/macos/appcast.xml" <<'XML'
<rss xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle"><channel><item>
<sparkle:version>56</sparkle:version><sparkle:shortVersionString>1.0.0</sparkle:shortVersionString>
<enclosure url="ParentalControl-1.0.0-56.zip" length="1"/></item></channel></rss>
XML
exec uv run --quiet uvicorn pcserver.main:factory --factory --host 127.0.0.1 --port "$E2E_PORT" --log-level warning
