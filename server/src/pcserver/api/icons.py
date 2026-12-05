"""Proxied and locally cached website favicons and uploaded macOS app icons."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import logging
import os
import re
import socket
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import APIRouter, Depends, Query, Request, Response

from ..auth.sessions import detached_adult
from ..device.routes import detached_device
from ..enrich import UA
from ..errors import ErrorResponse, bad_request, not_found
from ..models import Adult, Device
from ..state import AppState, get_state

log = logging.getLogger(__name__)

router = APIRouter(tags=["icons"])

HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
BUNDLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

MAX_HTML_BYTES = 65_536
MAX_ICON_BYTES = 262_144
MAX_APP_ICON_BYTES = 131_072
POSITIVE_TTL_S = 30 * 86400
NEGATIVE_TTL_S = 86400
FETCH_TIMEOUT = 2.5
INLINE_WAIT_S = 1.8

_inflight: dict[str, asyncio.Task[tuple[bytes, str] | None]] = {}


def _is_public_host(host: str) -> bool:
    if not HOST_RE.match(host) or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return False
        if not ip.is_global:
            return False
    return True


async def fetch_url(url: str, max_bytes: int) -> tuple[bytes, str] | None:
    """Fetch a public HTTP(S) URL up to `max_bytes`. Returns `(body, content_type)` or None."""
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return None
    host = u.hostname.lower().rstrip(".")
    if not await asyncio.to_thread(_is_public_host, host):
        return None
    try:
        async with (
            httpx.AsyncClient(
                timeout=FETCH_TIMEOUT,
                follow_redirects=True,
                max_redirects=4,
                headers={
                    "User-Agent": UA,
                    "Accept": "image/avif,image/webp,image/png,image/svg+xml,image/*,*/*;q=0.5",
                },
            ) as c,
            c.stream("GET", url) as r,
        ):
            if r.status_code >= 400:
                return None
            final_host = (r.url.host or "").lower().rstrip(".")
            if final_host != host and not await asyncio.to_thread(_is_public_host, final_host):
                return None
            buf = bytearray()
            async for chunk in r.aiter_bytes():
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    return None
            ct = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
            return bytes(buf), ct
    except (httpx.HTTPError, ValueError):
        return None


def _detect_image_type(data: bytes, content_type: str) -> str | None:
    if len(data) < 16:
        return None
    if data.startswith(PNG_MAGIC):
        return "image/png"
    if data.startswith((b"\x00\x00\x01\x00", b"\x00\x00\x02\x00")):
        return "image/x-icon"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    head = data[:512].lstrip()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head[:512]):
        return "image/svg+xml"
    if content_type.startswith("image/") and not head.lower().startswith((b"<!doctype", b"<html")):
        return content_type
    return None


def extract_icon_urls(page_html: str, base_url: str) -> list[str]:
    """Extract `<link rel="...icon...">` URLs, preferring crisp PNG/SVG icons."""
    found: list[tuple[int, str]] = []
    seen: set[str] = set()
    for m in re.finditer(r"<link\b[^>]*>", page_html, re.I):
        tag = m.group(0)
        rel_m = re.search(r"""\brel\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", tag, re.I)
        if not rel_m:
            continue
        rel = (rel_m.group(1) or rel_m.group(2) or rel_m.group(3) or "").lower().split()
        if not any(
            r in ("icon", "shortcut", "apple-touch-icon", "apple-touch-icon-precomposed") for r in rel
        ):
            continue
        if "mask-icon" in rel:
            continue
        href_m = re.search(r"""\bhref\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", tag, re.I)
        if not href_m:
            continue
        href = html.unescape((href_m.group(1) or href_m.group(2) or href_m.group(3) or "").strip())
        if not href or href.startswith("data:"):
            continue
        full = urljoin(base_url, href)
        if full in seen or not full.startswith(("http://", "https://")):
            continue
        seen.add(full)
        prio = 1 if ("apple-touch-icon" in rel or ".png" in full.lower() or ".svg" in full.lower()) else 2
        if "icon" in rel and (".svg" in full.lower() or "svg" in tag.lower()):
            prio = 0
        found.append((prio, full))
    found.sort(key=lambda x: x[0])
    return [u for _, u in found[:6]]


def _candidate_hosts(host: str) -> list[str]:
    hosts = [host]
    parts = host.split(".")
    if len(parts) >= 3:
        # e.g. ide.crunchlabs.com -> crunchlabs.com
        parent = ".".join(parts[-2:])
        if parent not in hosts:
            hosts.append(parent)
    return hosts


async def _fetch_web_icon(host: str) -> tuple[bytes, str] | None:
    for h in _candidate_hosts(host):
        # Fast path: /favicon.ico (single round trip for most sites).
        ico = f"https://{h}/favicon.ico"
        res = await fetch_url(ico, MAX_ICON_BYTES)
        if res is not None:
            ct = _detect_image_type(res[0], res[1])
            if ct is not None:
                return res[0], ct
        # Fallback: parse <link rel="...icon..."> from the home page HTML.
        base = f"https://{h}/"
        page = await fetch_url(base, MAX_HTML_BYTES)
        if page is None:
            continue
        text = page[0].decode("utf-8", errors="ignore")
        for url in extract_icon_urls(text, base):
            if url == ico:
                continue
            res = await fetch_url(url, MAX_ICON_BYTES)
            if res is None:
                continue
            ct = _detect_image_type(res[0], res[1])
            if ct is not None:
                return res[0], ct
    return None


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def _icon_response(data: bytes, content_type: str) -> Response:
    headers = {
        "Cache-Control": "private, max-age=86400",
        "X-Content-Type-Options": "nosniff",
    }
    if content_type == "image/svg+xml":
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"
    return Response(data, media_type=content_type, headers=headers)


@router.get(
    "/api/icons/web",
    response_class=Response,
    responses={
        200: {"content": {"image/png": {}}},
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
    },
)
async def get_web_icon(
    host: str = Query(min_length=1, max_length=253),
    _adult: Adult = Depends(detached_adult),
    st: AppState = Depends(get_state),
) -> Response:
    h = host.strip().lower().rstrip(".")
    if not HOST_RE.match(h):
        raise bad_request("Invalid host.")
    cache_dir = st.config.data_dir / "icons" / "web"
    meta_path = cache_dir / f"{h}.json"
    bin_path = cache_dir / f"{h}.bin"

    def read_cache() -> tuple[bytes, str] | bool | None:
        if not meta_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            return None
        age = time.time() - float(meta.get("at", 0))
        if meta.get("missing"):
            return False if age < NEGATIVE_TTL_S else None
        if age < POSITIVE_TTL_S and bin_path.is_file():
            try:
                return bin_path.read_bytes(), str(meta.get("content_type") or "image/x-icon")
            except OSError:
                return None
        return None

    cached = read_cache()
    if isinstance(cached, tuple):
        return _icon_response(*cached)
    if cached is False:
        raise not_found("Icon not found.")

    async def populate() -> tuple[bytes, str] | None:
        try:
            fetched = await _fetch_web_icon(h)
            now = time.time()
            if fetched is None:
                _write_atomic(meta_path, json.dumps({"missing": True, "at": now}).encode())
                return None
            data, ct = fetched
            _write_atomic(bin_path, data)
            _write_atomic(meta_path, json.dumps({"missing": False, "content_type": ct, "at": now}).encode())
            return data, ct
        finally:
            _inflight.pop(h, None)

    task = _inflight.get(h)
    if task is None or task.done():
        task = st.spawn(populate())
        _inflight[h] = task

    try:
        fetched = await asyncio.wait_for(asyncio.shield(task), timeout=INLINE_WAIT_S)
    except TimeoutError:
        # Let the background task finish caching without blocking the browser's HTTP/1.1 connection pool.
        return Response(status_code=404, headers={"Cache-Control": "no-store"})
    if fetched is None:
        raise not_found("Icon not found.")
    return _icon_response(*fetched)


def _valid_bundle_id(bundle_id: str) -> str:
    b = bundle_id.strip()
    if not BUNDLE_RE.match(b) or ".." in b:
        raise bad_request("Invalid bundle ID.")
    return b


@router.get(
    "/api/icons/app/{bundle_id}",
    response_class=Response,
    responses={
        200: {"content": {"image/png": {}}},
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
    },
)
def get_app_icon(
    bundle_id: str,
    _adult: Adult = Depends(detached_adult),
    st: AppState = Depends(get_state),
) -> Response:
    b = _valid_bundle_id(bundle_id)
    path = st.config.data_dir / "icons" / "app" / f"{b}.png"
    if not path.is_file():
        raise not_found("Icon not found.")
    return _icon_response(path.read_bytes(), "image/png")


@router.put(
    "/api/device/v1/icons/{bundle_id}",
    status_code=204,
    response_class=Response,
    tags=["device"],
    responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}},
)
async def put_app_icon(
    bundle_id: str,
    request: Request,
    _device: Device = Depends(detached_device),
    st: AppState = Depends(get_state),
) -> Response:
    b = _valid_bundle_id(bundle_id)
    data = await request.body()
    if not data or len(data) > MAX_APP_ICON_BYTES or not data.startswith(PNG_MAGIC):
        raise bad_request("Icon must be a PNG up to 128 KB.")
    path = st.config.data_dir / "icons" / "app" / f"{b}.png"
    _write_atomic(path, data)
    return Response(status_code=204)
