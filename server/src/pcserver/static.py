"""Web app (SPA fallback), Sparkle updates and the Mac install script."""

from __future__ import annotations

import logging
import shlex
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urljoin

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from starlette.exceptions import HTTPException

SPARKLE = "{http://www.andymatuschak.org/xml-namespaces/sparkle}"
UPSTREAM_TTL = 300.0
log = logging.getLogger(__name__)

# Served at /install.sh. curl sets no quarantine flag, so this works before notarization too.
INSTALL_SH = """#!/bin/bash
# Installs the Guardian Mac app from __BASE__.
set -euo pipefail
BASE=__BASE_Q__
APP="/Applications/Guardian.app"
OLD="/Applications/Parental Control.app"
EXE="Parental Control"
DOMAIN=io.github.tubededentifrice.ParentalControl
LABEL=io.github.tubededentifrice.ParentalControl.agent
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

echo "Downloading Guardian…"
curl -fL --progress-bar "$BASE/updates/macos/latest.zip" -o "$TMP/app.zip"
ditto -x -k "$TMP/app.zip" "$TMP"
NEW=$(find "$TMP" -maxdepth 1 -name "*.app" | head -1)
codesign --verify --deep --strict "$NEW"

SUDO=""
for p in /Applications "$APP" "$OLD"; do
  [ ! -e "$p" ] || [ -w "$p" ] || SUDO=sudo
done
[ -z "$SUDO" ] || echo "Your password is necessary to write to /Applications."

# Stop the running app first: launchd restarts it from the new copy below.
if pgrep -x "$EXE" >/dev/null; then
  echo "Stopping the running app…"
  pkill -TERM -x "$EXE" || true
  for _ in $(seq 50); do pgrep -x "$EXE" >/dev/null || break; sleep 0.1; done
  pkill -KILL -x "$EXE" 2>/dev/null || true
fi
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true

echo "Installing…"
$SUDO rm -rf "$APP" "$OLD"
$SUDO ditto "$NEW" "$APP"
[ -z "$SUDO" ] || $SUDO chown -R "$(id -un)" "$APP"  # Sparkle updates run as this user
xattr -dr com.apple.quarantine "$APP" 2>/dev/null || true
defaults write "$DOMAIN" last_server_url -string "$BASE" 2>/dev/null || true

echo "Starting Guardian…"
open "$APP"
echo "Done."
"""


def latest_zip(appcast: Path | bytes) -> str | None:
    """Enclosure URL of the highest build in a Sparkle appcast (file or content), as written there."""
    try:
        root = ET.fromstring(appcast) if isinstance(appcast, bytes) else ET.parse(appcast).getroot()
    except (OSError, ET.ParseError):
        return None
    best: tuple[int, str] | None = None
    for item in root.iter("item"):
        enc = item.find("enclosure")
        url = enc.get("url") if enc is not None else None
        if enc is None or not url:
            continue
        raw = item.findtext(f"{SPARKLE}version") or enc.get(f"{SPARKLE}version") or "0"
        build = int(raw) if raw.isdigit() else 0
        if best is None or build > best[0]:
            best = (build, url)
    return best[1] if best else None


async def fetch_upstream(url: str) -> bytes:
    """The official appcast. Tests replace this function."""
    async with httpx.AsyncClient(follow_redirects=True, timeout=10) as client:
        r = await client.get(url, headers={"User-Agent": "Guardian server"})
        r.raise_for_status()
        return r.content


class UpstreamAppcast:
    """Cached copy of the official appcast. On a fetch error, the last good copy stays in use."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.body: bytes | None = None
        self.at = 0.0

    async def get(self, *, force: bool = False) -> bytes | None:
        if not self.url:
            return None
        if not force and self.body is not None and time.monotonic() - self.at < UPSTREAM_TTL:
            return self.body
        try:
            body = await fetch_upstream(self.url)
            ET.fromstring(body)
            self.body, self.at = body, time.monotonic()
        except (httpx.HTTPError, ET.ParseError) as e:
            log.warning("Mac app feed %s: %s", self.url, e)
        return self.body


PLACEHOLDER = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Guardian</title></head>
<body style="font:16px system-ui;margin:3rem;color:#333">Guardian server is running.</body></html>"""


def _safe(base: Path, rel: str) -> Path | None:
    try:
        p = (base / rel).resolve()
    except (OSError, ValueError):
        return None
    if base.resolve() not in p.parents and p != base.resolve():
        return None
    return p if p.is_file() else None


def install_static(
    app: FastAPI, web_dist: Path | None, updates_dir: Path, public_url: str, mac_appcast_url: str = ""
) -> None:
    script = INSTALL_SH.replace("__BASE_Q__", shlex.quote(public_url)).replace("__BASE__", public_url)
    local_appcast = updates_dir / "macos" / "appcast.xml"
    upstream = UpstreamAppcast(mac_appcast_url)
    no_cache = {"Cache-Control": "no-cache"}

    @app.get("/install.sh", include_in_schema=False)
    def install_sh() -> Response:
        return PlainTextResponse(
            script, media_type="text/x-shellscript", headers={"Cache-Control": "no-cache"}
        )

    # A local appcast (own builds) wins. Else the official feed, proxied: the web app reads it same-origin.
    @app.get("/updates/macos/appcast.xml", include_in_schema=False)
    async def appcast(refresh: bool = False) -> Response:
        if local_appcast.is_file():
            return FileResponse(local_appcast, media_type="application/xml", headers=no_cache)
        body = await upstream.get(force=refresh)
        if body is None:
            raise HTTPException(404, "No release.")
        return Response(body, media_type="application/xml", headers=no_cache)

    @app.get("/updates/macos/latest.zip", include_in_schema=False)
    async def latest() -> Response:
        if local_appcast.is_file():
            url, base = latest_zip(local_appcast), "/updates/macos/appcast.xml"
        else:
            body = await upstream.get()
            url, base = (latest_zip(body) if body else None), upstream.url
        if url is None:
            raise HTTPException(404, "No release.")
        return RedirectResponse(urljoin(base, url), 302, headers=no_cache)

    @app.get("/updates/{path:path}", include_in_schema=False)
    def updates(path: str) -> Response:
        p = _safe(updates_dir, path)
        if p is None:
            raise HTTPException(404, "Not found.")
        media = "application/xml" if p.suffix == ".xml" else None
        return FileResponse(p, media_type=media, headers={"Cache-Control": "no-cache"})

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str, request: Request) -> Response:
        if path.startswith(("api/", "updates/")) or path == "api":
            raise HTTPException(404, "Not found.")
        if web_dist is None or not (web_dist / "index.html").is_file():
            return HTMLResponse(PLACEHOLDER)
        if path:
            p = _safe(web_dist, path)
            if p is not None:
                immutable = path.startswith("assets/")
                cache = "public, max-age=31536000, immutable" if immutable else "no-cache"
                return FileResponse(p, headers={"Cache-Control": cache})
            if "." in path.rsplit("/", 1)[-1] and not path.endswith(".html"):
                raise HTTPException(404, "Not found.")
        return FileResponse(web_dist / "index.html", headers={"Cache-Control": "no-cache"})
