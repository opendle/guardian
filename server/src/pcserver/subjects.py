"""Subject parsing (device protocol > Subject) and storage."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import insert_ignore
from .models import Subject, new_id


class SubjectIn(BaseModel):
    """App or web subject. Unknown fields are ignored."""

    model_config = ConfigDict(extra="ignore")
    kind: Literal["app", "web"]
    bundle_id: str | None = Field(default=None, max_length=300)
    app_name: str | None = Field(default=None, max_length=300)
    window_title: str | None = Field(default=None, max_length=1000)
    is_browser: bool | None = None
    process: str | None = Field(default=None, max_length=100)
    process_name: str | None = Field(default=None, max_length=100)
    url: str | None = Field(default=None, max_length=2000)
    title: str | None = Field(default=None, max_length=1000)
    description: str | None = Field(default=None, max_length=2000)
    meta: dict[str, Any] | None = None


@dataclass(frozen=True)
class SubjectInfo:
    """Normalized subject used by the rules engine."""

    kind: str
    key: str
    bundle_id: str | None = None
    app_name: str | None = None
    window_title: str | None = None
    url: str | None = None
    host: str | None = None
    title: str | None = None
    description: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def channel_id(self) -> str | None:
        v = self.meta.get("channel_id")
        return v if isinstance(v, str) and v else None

    @property
    def is_browser(self) -> bool:
        return self.kind == "app" and self.meta.get("is_browser") is True

    @property
    def process(self) -> str | None:
        """Terminal command that runs in this app (device protocol > Terminal commands)."""
        v = self.meta.get("process") if self.kind == "app" else None
        return v if isinstance(v, str) and v else None

    @property
    def process_name(self) -> str | None:
        if self.process is None:
            return None
        v = self.meta.get("process_name")
        return v if isinstance(v, str) and v else self.process

    @property
    def display_name(self) -> str:
        if self.kind == "app":
            app = self.app_name or self.bundle_id or "App"
            return f"{self.process_name} in {app}" if self.process else app
        return self.title or self.host or self.url or "Web page"


BLANK_PAGES = frozenset(
    {
        "chrome://newtab/",
        "chrome://new-tab-page/",
        "chrome://new-tab-page-third-party/",
        "about:blank",
        "about:newtab",
    }
)


def is_blank_page(url: str | None) -> bool:
    """Empty browser page (new tab): counts as screen time, never shown in history."""
    return url is not None and url.lower() in BLANK_PAGES


def process_name(value: str) -> str:
    """Executable name as the device sends it: lowercase basename (`/usr/local/bin/Claude` → `claude`)."""
    return value.strip().rsplit("/", 1)[-1].strip().lower()


def host_of(url: str) -> str | None:
    try:
        h = urlsplit(url).hostname
    except ValueError:
        return None
    return h.lower() if h else None


def subject_key(kind: str, bundle_id: str | None, url: str | None, process: str | None = None) -> str:
    if kind == "web":
        return f"web:{url}"
    return f"app:{bundle_id}/{process}" if process else f"app:{bundle_id}"


def to_info(s: SubjectIn) -> SubjectInfo:
    if s.kind == "app":
        if not s.bundle_id:
            raise ValueError("bundle_id is required for app subjects")
        # Stored in meta so usage rows (info_from_row) match `browser` and `process` matchers too.
        meta = dict(s.meta or {})
        if s.is_browser:
            meta["is_browser"] = True
        process = process_name(s.process) if s.process else None
        if process:
            meta["process"] = process
            meta["process_name"] = (s.process_name or "").strip() or process
        return SubjectInfo(
            kind="app",
            key=subject_key("app", s.bundle_id, None, process),
            bundle_id=s.bundle_id,
            app_name=s.app_name,
            window_title=s.window_title,
            meta=meta,
        )
    if not s.url:
        raise ValueError("url is required for web subjects")
    return SubjectInfo(
        kind="web",
        key=subject_key("web", None, s.url),
        url=s.url,
        host=host_of(s.url),
        title=s.title,
        description=(s.description or None) and s.description[:500],
        meta=s.meta or {},
    )


def info_from_row(row: Subject) -> SubjectInfo:
    return SubjectInfo(
        kind=row.kind,
        key=row.key,
        bundle_id=row.bundle_id,
        app_name=row.app_name,
        url=row.url,
        host=row.host,
        title=row.title,
        description=row.description,
        meta=row.meta or {},
    )


def upsert_subject(db: Session, info: SubjectInfo, now: datetime) -> Subject:
    row = db.scalar(select(Subject).where(Subject.key == info.key))
    if row is None:
        # Two devices can send the same new subject at once: insert-or-ignore, then read.
        created = insert_ignore(
            db,
            Subject,
            {
                "id": new_id(),
                "key": info.key,
                "kind": info.kind,
                "bundle_id": info.bundle_id,
                "app_name": info.app_name,
                "url": info.url,
                "host": info.host,
                "title": info.title,
                "description": info.description,
                "meta": info.meta,
                "first_seen_at": now,
                "last_seen_at": now,
            },
            ["key"],
        )
        row = db.scalar(select(Subject).where(Subject.key == info.key))
        assert row is not None
        if created:
            return row
    # Keep the latest non-empty details.
    if info.app_name:
        row.app_name = info.app_name
    if info.title:
        row.title = info.title
    if info.description:
        row.description = info.description
    if info.meta:
        row.meta = {**(row.meta or {}), **info.meta}
    if now > row.last_seen_at:
        row.last_seen_at = now
    return row
