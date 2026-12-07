"""Usage notification history and service limits."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import UsageNotification
from ..subjects import SubjectInfo

USAGE_NOTIFICATION_WINDOW = timedelta(hours=24)

NotificationKind = Literal["llm_notice", "llm_request", "challenge_continue", "access_request"]
REQUEST_NOTIFICATIONS = frozenset({"llm_request", "access_request"})

SERVICE_ALIASES = {
    "app:com.openai.chat": "web:chatgpt.com",
    "app:com.anthropic.claudefordesktop": "web:claude.ai",
    "web:chat.openai.com": "web:chatgpt.com",
    "web:m.youtube.com": "web:youtube.com",
    "web:youtu.be": "web:youtube.com",
    "web:youtube-nocookie.com": "web:youtube.com",
}


def service_key(subject: SubjectInfo) -> str:
    if subject.kind == "web" and subject.host:
        key = "web:" + subject.host.rstrip(".").removeprefix("www.")
    else:
        key = subject.key.lower() if subject.kind == "app" else subject.key
    return SERVICE_ALIASES.get(key, key)


def recent_notifications(db: Session, kid_id: str, now: datetime) -> list[UsageNotification]:
    return list(
        db.scalars(
            select(UsageNotification).where(
                UsageNotification.kid_id == kid_id,
                UsageNotification.created_at > now - USAGE_NOTIFICATION_WINDOW,
            )
        )
    )


def record_usage_notification(
    db: Session, kid_id: str, subject: SubjectInfo, kind: NotificationKind, now: datetime
) -> bool:
    # Call after the activity write so SQLite serializes the cooldown check and insert.
    key = service_key(subject)
    if kind != "access_request":
        for notice in recent_notifications(db, kid_id, now):
            if notice.service_key == key and (kind != "llm_request" or notice.kind in REQUEST_NOTIFICATIONS):
                return False
    db.add(UsageNotification(kid_id=kid_id, service_key=key, kind=kind, created_at=now))
    return True
