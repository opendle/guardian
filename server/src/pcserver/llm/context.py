"""Build the LLM input from the DB (architecture > LLM > Input)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from ..models import Kid
from ..push.usage import REQUEST_NOTIFICATIONS, recent_notifications, service_key
from ..rules import timeutil
from ..rules.service import screen_seconds, subject_infos, subject_seconds
from ..subjects import SubjectInfo
from .client import preferences_for_review


def age_on(birthdate: date | None, today: date) -> int | None:
    if birthdate is None:
        return None
    return today.year - birthdate.year - ((today.month, today.day) < (birthdate.month, birthdate.day))


def label_of(info: SubjectInfo) -> str:
    if info.kind == "app":
        return info.display_name
    return info.host or info.url or "web"


def today_summary(
    db: Session, kid_id: str, now: datetime, tz: ZoneInfo, subject: SubjectInfo
) -> dict[str, Any]:
    start, _ = timeutil.period_bounds("day", now, tz)
    per_subject = subject_seconds(db, kid_id, start, now)
    infos = subject_infos(db, list(per_subject))
    by_label: dict[str, float] = defaultdict(float)
    videos: list[dict[str, Any]] = []
    shorts_seconds = 0.0
    this_label = label_of(subject)
    for sid, secs in per_subject.items():
        info = infos.get(sid)
        if info is None:
            continue
        by_label[label_of(info)] += secs
        meta = info.meta
        if meta.get("site") == "youtube":
            if meta.get("is_short") or meta.get("page") == "shorts":
                shorts_seconds += secs
            if meta.get("video_id"):
                videos.append(
                    {
                        "title": (info.title or "").removesuffix(" - YouTube"),
                        "channel_name": meta.get("channel_name"),
                        "minutes": round(secs / 60, 1),
                    }
                )
    top = sorted(by_label.items(), key=lambda kv: -kv[1])[:20]
    videos.sort(key=lambda v: -v["minutes"])
    out: dict[str, Any] = {
        "total_minutes": round(screen_seconds(db, kid_id, start, now) / 60),
        "top": [{"name": k, "minutes": round(v / 60, 1)} for k, v in top if v >= 30],
        "youtube_videos": videos[:30],
        "minutes_on_this_site_or_app": round(by_label.get(this_label, 0.0) / 60, 1),
    }
    if shorts_seconds:
        out["youtube_shorts_minutes"] = round(shorts_seconds / 60, 1)
    return out


def subject_payload(s: SubjectInfo) -> dict[str, Any]:
    if s.kind == "app":
        d: dict[str, Any] = {"kind": "app", "bundle_id": s.bundle_id, "app_name": s.app_name}
        if s.process:
            d["terminal_command"] = {"name": s.process, "display_name": s.process_name}
        if s.window_title:
            d["window_title"] = s.window_title
        return d
    d = {"kind": "web", "url": s.url, "title": s.title}
    if s.description:
        d["description"] = s.description
    if s.meta:
        d["meta"] = {k: v for k, v in s.meta.items() if v not in (None, "")}
    return d


def build_payload(
    db: Session,
    kid: Kid,
    subject: SubjectInfo,
    groups: list[str],
    global_instructions: str,
    now: datetime,
    tz: ZoneInfo,
    global_learned_summary: str = "",
) -> dict[str, Any]:
    local = now.astimezone(tz)
    kid_info: dict[str, Any] = {
        "name": kid.name,
        "age": age_on(kid.birthdate, local.date()),
        "instructions": kid.instructions or "",
    }
    if preferences := preferences_for_review(kid.learned_summary):
        kid_info["learned_preferences"] = preferences
    notices = recent_notifications(db, kid.id, now)
    key = service_key(subject)
    service_notices = [notice for notice in notices if notice.service_key == key]
    out: dict[str, Any] = {
        "kid": kid_info,
        "global_instructions": global_instructions or "",
        "now": {"local_time": local.strftime("%H:%M"), "weekday": local.strftime("%A")},
        "subject": subject_payload(subject),
        "matched_groups": groups,
        "today": today_summary(db, kid.id, now, tz, subject),
        "parent_alerts_last_24h": {
            "total": len(notices),
            "this_service": len(service_notices),
            "requests_for_this_service": sum(n.kind in REQUEST_NOTIFICATIONS for n in service_notices),
        },
    }
    if preferences := preferences_for_review(global_learned_summary):
        out["learned_preferences"] = preferences
    return out
