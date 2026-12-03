"""Page details for a pasted URL (parent "Check" box): the extension sends these for real visits.

YouTube: title, channel ID, name and handle, length, from the watch page. Other pages: title,
description, OpenGraph fields. Best effort: on any error the subject stays as it is.
"""

from __future__ import annotations

import html
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from .subjects import SubjectIn

log = logging.getLogger(__name__)

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
# Skips the EU consent page of YouTube.
COOKIES = {"SOCS": "CAI", "CONSENT": "YES+"}
MAX_BYTES = 2_000_000
TIMEOUT = 10.0

Fetch = Callable[[str], Awaitable[str]]


async def fetch_text(url: str) -> str:
    async with (
        httpx.AsyncClient(
            timeout=TIMEOUT,
            follow_redirects=True,
            max_redirects=5,
            headers={"User-Agent": UA, "Accept-Language": "en"},
            cookies=COOKIES,
        ) as c,
        c.stream("GET", url) as r,
    ):
        r.raise_for_status()
        buf = b""
        async for chunk in r.aiter_bytes():
            buf += chunk
            if len(buf) >= MAX_BYTES:
                break
        return buf.decode(r.encoding or "utf-8", errors="replace")


def _meta(page: str, key: str) -> str | None:
    """Content of `<meta name|property="key" content="…">`, attributes in any order."""
    for m in re.finditer(r"<meta\b[^>]*>", page, re.I):
        tag = m.group(0)
        if re.search(rf"""(?:name|property|itemprop)\s*=\s*["']{re.escape(key)}["']""", tag, re.I):
            c = re.search(r"""content\s*=\s*("([^"]*)"|'([^']*)')""", tag, re.I)
            if c:
                v = html.unescape(c.group(2) if c.group(2) is not None else c.group(3) or "").strip()
                return v or None
    return None


def _title(page: str) -> str | None:
    m = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
    v = html.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""
    return v or None


def _json_str(page: str, key: str) -> str | None:
    m = re.search(rf'"{key}":"((?:[^"\\]|\\.)*)"', page)
    if not m:
        return None
    try:
        return json.loads(f'"{m.group(1)}"') or None
    except ValueError:
        return None


def youtube_video_id(url: str) -> tuple[str, bool] | None:
    """(video ID, is short) for a canonical YouTube watch or shorts URL."""
    u = urlsplit(url)
    if u.hostname != "www.youtube.com":
        return None
    if u.path == "/watch":
        v = parse_qs(u.query).get("v", [""])[0]
        return (v, False) if v else None
    if u.path.startswith("/shorts/"):
        v = u.path.split("/")[2] if len(u.path.split("/")) > 2 else ""
        return (v, True) if v else None
    return None


def parse_youtube(page: str, video_id: str, short: bool) -> dict[str, Any]:
    meta: dict[str, Any] = {"site": "youtube", "page": "shorts" if short else "watch", "video_id": video_id}
    if short:
        meta["is_short"] = True
    channel_id = _json_str(page, "channelId")
    if channel_id and channel_id.startswith("UC"):
        meta["channel_id"] = channel_id
    name = _json_str(page, "ownerChannelName") or _json_str(page, "author")
    if name:
        meta["channel_name"] = name
    handle = re.search(r'"ownerProfileUrl":"[^"]*/(@[^"/]+)"', page)
    if handle:
        meta["channel_handle"] = handle.group(1)
    length = _json_str(page, "lengthSeconds")
    if length and length.isdigit():
        meta["duration_seconds"] = int(length)
    if re.search(r'"isLiveContent":true', page):
        meta["is_live"] = True
    return meta


async def enrich(s: SubjectIn, fetch: Fetch = fetch_text) -> SubjectIn:
    """Adds title, description and meta to a web subject that has none (a pasted URL)."""
    if s.kind != "web" or not s.url or not s.url.startswith(("http://", "https://")) or s.meta:
        return s
    try:
        page = await fetch(s.url)
    except (httpx.HTTPError, ValueError) as e:
        log.info("enrich %s: %s", s.url, e)
        return s
    yt = youtube_video_id(s.url)
    if yt:
        meta: dict[str, Any] = parse_youtube(page, *yt)
        title = _meta(page, "og:title") or _meta(page, "title") or _title(page)
    else:
        meta: dict[str, Any] = {"site": None}
        for k, field in (("og:type", "og_type"), ("og:site_name", "og_site_name")):
            v = _meta(page, k)
            if v:
                meta[field] = v
        lang = re.search(r"<html\b[^>]*\blang\s*=\s*[\"']([\w-]+)", page, re.I)
        if lang:
            meta["lang"] = lang.group(1)
        title = _meta(page, "og:title") or _title(page)
    desc = _meta(page, "description") or _meta(page, "og:description")
    return s.model_copy(
        update={
            "title": (title or s.title or "")[:1000] or None,
            "description": desc[:500] if desc else s.description,
            "meta": meta,
        }
    )
