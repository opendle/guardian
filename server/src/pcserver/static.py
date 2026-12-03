"""Web app (SPA fallback) and Sparkle updates."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from starlette.exceptions import HTTPException

PLACEHOLDER = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Parental Control</title></head>
<body style="font:16px system-ui;margin:3rem;color:#333">Parental Control server is running.</body></html>"""


def _safe(base: Path, rel: str) -> Path | None:
    try:
        p = (base / rel).resolve()
    except (OSError, ValueError):
        return None
    if base.resolve() not in p.parents and p != base.resolve():
        return None
    return p if p.is_file() else None


def install_static(app: FastAPI, web_dist: Path | None, updates_dir: Path) -> None:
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
