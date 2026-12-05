"""Matcher kinds (architecture > Rules engine > Concepts)."""

from __future__ import annotations

import re
from functools import lru_cache
from urllib.parse import urlsplit

from ..subjects import SubjectInfo, process_name

MATCHER_KINDS = ("app", "domain", "url_prefix", "url_pattern", "youtube_channel", "browser", "process", "all")
CHROME = "com.google.chrome"


@lru_cache(maxsize=4096)
def _glob(pattern: str) -> re.Pattern[str]:
    return re.compile(".*".join(re.escape(p) for p in pattern.split("*")), re.DOTALL)


def matches(kind: str, value: str, s: SubjectInfo) -> bool:
    if kind == "all":
        return True
    if kind == "app":
        if s.kind != "app" or not s.bundle_id:
            return False
        b, v = s.bundle_id.lower(), value.lower()
        if v.endswith(".*"):
            return b.startswith(v[:-1])
        return b == v
    if kind == "browser":
        return s.is_browser and (s.bundle_id or "").lower() != CHROME
    if kind == "process":
        return s.process is not None and s.process == value.lower()
    if s.kind != "web":
        return False
    if kind == "domain":
        if not s.host:
            return False
        v = value.lower()
        return s.host == v or s.host.endswith("." + v)
    if kind == "url_prefix":
        return bool(s.url) and s.url.startswith(value)  # type: ignore[union-attr]
    if kind == "url_pattern":
        return bool(s.url) and _glob(value).fullmatch(s.url or "") is not None
    if kind == "youtube_channel":
        return s.channel_id is not None and s.channel_id == value
    return False


def normalize_value(kind: str, value: str) -> str:
    """Clean parent input: a pasted URL becomes a host for `domain`, etc."""
    v = value.strip()
    if kind == "domain":
        v = v.lower()
        if "://" in v:
            v = urlsplit(v).hostname or v
        v = v.split("/")[0].split(":")[0].strip(".")
        if v.startswith("*."):
            v = v[2:]
    elif kind == "app":
        v = v.strip()
    elif kind in ("browser", "all"):
        v = "*"
    elif kind == "process":
        v = process_name(v)
    return v
