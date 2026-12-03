"""Web app (SPA fallback), Sparkle updates and the Mac install script."""

from __future__ import annotations

import shlex
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urljoin

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from starlette.exceptions import HTTPException

SPARKLE = "{http://www.andymatuschak.org/xml-namespaces/sparkle}"
EXTENSION_ID = "bmelmhjknkcpdfhhpjhdmdpbjmjogcag"
CHROME_UPDATE_PATH = "/updates/chrome/update.xml"

# Served at /install.sh. curl sets no quarantine flag, so this works before notarization too.
INSTALL_SH = """#!/bin/bash
# Installs the Guardian Mac app from __BASE__.
set -euo pipefail
BASE=__BASE_Q__
APP="/Applications/Guardian.app"
OLD="/Applications/Parental Control.app"
EXE="Parental Control"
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

echo "Starting Guardian…"
open "$APP"
echo "Done."
"""


def latest_zip(appcast: Path) -> str | None:
    """Enclosure URL of the highest build in a Sparkle appcast, as written there."""
    try:
        root = ET.parse(appcast).getroot()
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


def latest_crx(updates_dir: Path) -> tuple[str, str] | None:
    """(version, file name) of the newest `Guardian-<version>.crx` in `updates/chrome/`."""
    best: tuple[tuple[int, ...], str, str] | None = None
    for p in (updates_dir / "chrome").glob("*.crx"):
        version = p.stem.removeprefix("Guardian-").removeprefix("ParentalControl-")
        parts = version.split(".")
        if not all(x.isdigit() for x in parts):
            continue
        key = tuple(int(x) for x in parts)
        if best is None or key > best[0]:
            best = (key, version, p.name)
    return (best[1], best[2]) if best else None


def chrome_update_xml(public_url: str, updates_dir: Path) -> str:
    """Chrome extension update manifest (gupdate) for the force-install policy."""
    latest = latest_crx(updates_dir)
    check = (
        f"<updatecheck codebase='{public_url}/updates/chrome/{latest[1]}' version='{latest[0]}'/>"
        if latest
        else "<updatecheck status='noupdate'/>"
    )
    return (
        "<?xml version='1.0' encoding='UTF-8'?>\n"
        "<gupdate xmlns='http://www.google.com/update2/response' protocol='2.0'>"
        f"<app appid='{EXTENSION_ID}'>{check}</app></gupdate>\n"
    )


def install_static(app: FastAPI, web_dist: Path | None, updates_dir: Path, public_url: str) -> None:
    script = INSTALL_SH.replace("__BASE_Q__", shlex.quote(public_url)).replace("__BASE__", public_url)

    @app.get("/install.sh", include_in_schema=False)
    def install_sh() -> Response:
        return PlainTextResponse(
            script, media_type="text/x-shellscript", headers={"Cache-Control": "no-cache"}
        )

    @app.get(CHROME_UPDATE_PATH, include_in_schema=False)
    def chrome_update() -> Response:
        xml = chrome_update_xml(public_url, updates_dir)
        return Response(xml, media_type="application/xml", headers={"Cache-Control": "no-cache"})

    @app.get("/updates/macos/latest.zip", include_in_schema=False)
    def latest() -> Response:
        url = latest_zip(updates_dir / "macos" / "appcast.xml")
        if url is None:
            raise HTTPException(404, "No release.")
        return RedirectResponse(
            urljoin("/updates/macos/appcast.xml", url), 302, headers={"Cache-Control": "no-cache"}
        )

    @app.get("/updates/{path:path}", include_in_schema=False)
    def updates(path: str) -> Response:
        p = _safe(updates_dir, path)
        if p is None:
            raise HTTPException(404, "Not found.")
        media = {".xml": "application/xml", ".crx": "application/x-chrome-extension"}.get(p.suffix)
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
