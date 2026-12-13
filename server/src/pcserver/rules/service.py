"""DB → rules engine glue: rule loading, usage, grants."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, literal, select
from sqlalchemy.orm import Session, selectinload

from ..db import UTCDateTime
from ..models import Grant, Group, Matcher, Policy, Segment, Settings, Subject
from ..subjects import SubjectInfo, info_from_row
from .engine import (
    LOOPBACK_HOSTS,
    GrantSpec,
    GroupSpec,
    LimitSpec,
    MatcherSpec,
    PolicySpec,
    RuleSet,
    ScheduleSpec,
)


def get_settings(db: Session) -> Settings:
    s = db.get(Settings, 1)
    if s is None:
        s = Settings(id=1)
        db.add(s)
        db.flush()
    return s


def tz_of(db: Session) -> ZoneInfo:
    try:
        return ZoneInfo(get_settings(db).timezone)
    except Exception:
        return ZoneInfo("UTC")


def watched_processes(db: Session) -> list[tuple[str, str]]:
    """Device config `processes`: (name, label) of all `process` matchers, by name."""
    out: dict[str, str] = {}
    for m in db.scalars(select(Matcher).where(Matcher.kind == "process").order_by(Matcher.value)):
        if not out.get(m.value):
            out[m.value] = (m.label or "").strip()
    return [(n, lab or n) for n, lab in out.items()]


def _exempt_self(public_url: str) -> tuple[frozenset[str], frozenset[str]]:
    if not public_url:
        return frozenset(), frozenset()
    p = urlsplit(public_url)
    origins = frozenset({f"{p.scheme}://{p.netloc}".lower()}) if p.scheme and p.netloc else frozenset()
    host = (p.hostname or "").lower()
    hosts = frozenset({host}) if host and host not in LOOPBACK_HOSTS else frozenset()
    return origins, hosts


def load_rules(db: Session, *, public_url: str = "") -> RuleSet:
    st = get_settings(db)
    groups = db.scalars(
        select(Group)
        .options(
            selectinload(Group.matchers),
            selectinload(Group.policies).selectinload(Policy.schedule),
            selectinload(Group.policies).selectinload(Policy.limits),
            selectinload(Group.policies).selectinload(Policy.kids),
        )
        .order_by(Group.name)
    ).all()
    specs = tuple(
        GroupSpec(
            id=g.id,
            name=g.name,
            matchers=tuple(MatcherSpec(m.kind, m.value) for m in g.matchers),
            policies=tuple(
                PolicySpec(
                    id=p.id,
                    all_kids=p.all_kids,
                    kid_ids=frozenset(k.kid_id for k in p.kids),
                    enabled=p.enabled,
                    schedule=tuple(
                        ScheduleSpec(e.id, e.weekdays, e.start, e.end, e.action) for e in p.schedule
                    ),
                    limits=tuple(
                        LimitSpec(lim.id, lim.period, lim.challenge_after_minutes, lim.block_after_minutes)
                        for lim in p.limits
                    ),
                )
                for p in g.policies
            ),
            seed_key=g.seed_key,
        )
        for g in groups
    )
    exempt_origins, exempt_hosts = _exempt_self(public_url)
    return RuleSet(
        specs,
        st.default_app_action,
        st.default_web_action,
        st.timezone or "UTC",
        exempt_origins=exempt_origins,
        exempt_hosts=exempt_hosts,
        cache_seconds=st.cache_minutes * 60,
    )


def active_grants(db: Session, kid_id: str, now: datetime) -> list[GrantSpec]:
    rows = db.scalars(
        select(Grant).where(Grant.kid_id == kid_id, Grant.ends_at > now, Grant.starts_at <= now)
    ).all()
    return [GrantSpec(g.id, g.scope_kind, g.scope_value, g.label, g.starts_at, g.ends_at) for g in rows]


# An open segment is still running: count it up to `end`, at most this far past its last flush.
# Usage limits then hit on time, not one flush (segment_flush_seconds) late.
OPEN_GRACE_SECONDS = 30


def subject_seconds(
    db: Session, kid_id: str, start: datetime, end: datetime, *, background: bool = True
) -> dict[str, float]:
    """On-screen seconds per subject id in [start, end), clipped, summed over all devices.

    `background=False` leaves out background media segments (they overlap on-screen time).
    """
    a = literal(start, UTCDateTime())
    b = literal(end, UTCDateTime())
    seg_end = case(
        (Segment.open, func.julianday(Segment.ended_at) + OPEN_GRACE_SECONDS / 86400.0),
        else_=func.julianday(Segment.ended_at),
    )
    secs = func.sum(
        (func.min(seg_end, func.julianday(b)) - func.julianday(func.max(Segment.started_at, a))) * 86400.0
    )
    q = (
        select(Segment.subject_id, secs)
        .where(Segment.kid_id == kid_id, Segment.ended_at > start, Segment.started_at < end)
        .group_by(Segment.subject_id)
    )
    if not background:
        q = q.where(Segment.background.is_(False))
    rows = db.execute(q).all()
    # Round to ms: julianday arithmetic has float noise (1800 s can read 1799.9999).
    return {sid: max(0.0, round(float(s or 0), 3)) for sid, s in rows}


def screen_seconds(db: Session, kid_id: str, start: datetime, end: datetime) -> float:
    """Total on-screen seconds (no background media)."""
    return sum(subject_seconds(db, kid_id, start, end, background=False).values())


def subject_infos(db: Session, ids: list[str]) -> dict[str, SubjectInfo]:
    out: dict[str, SubjectInfo] = {}
    for i in range(0, len(ids), 500):
        for row in db.scalars(select(Subject).where(Subject.id.in_(ids[i : i + 500]))):
            out[row.id] = info_from_row(row)
    return out


class UsageCalculator:
    """Usage per group and period for one kid, memoized for one evaluation."""

    def __init__(self, db: Session, kid_id: str) -> None:
        self.db = db
        self.kid_id = kid_id
        self._per_subject: dict[tuple[datetime, datetime, bool], dict[str, float]] = {}
        self._infos: dict[str, SubjectInfo] = {}
        self._group_match: dict[tuple[str, str], bool] = {}

    def __call__(self, group: GroupSpec, _period: str, start: datetime, now: datetime) -> float:
        # Global "Everything" limits count total on-screen time without double-counting background media.
        include_bg = not group.is_global
        key = (start, now, include_bg)
        if key not in self._per_subject:
            self._per_subject[key] = subject_seconds(self.db, self.kid_id, start, now, background=include_bg)
            missing = [s for s in self._per_subject[key] if s not in self._infos]
            self._infos.update(subject_infos(self.db, missing))
        total = 0.0
        for sid, secs in self._per_subject[key].items():
            mk = (group.id, sid)
            if mk not in self._group_match:
                info = self._infos.get(sid)
                self._group_match[mk] = info is not None and group.matches(info)
            if self._group_match[mk]:
                total += secs
        return total


def group_seconds(
    db: Session, rules: RuleSet, kid_id: str, start: datetime, end: datetime
) -> tuple[dict[str, float], dict[str, float], dict[str, SubjectInfo]]:
    """(seconds per group id, seconds per subject id, subject infos) for stats."""
    per_subject = subject_seconds(db, kid_id, start, end)
    infos = subject_infos(db, list(per_subject))
    per_group: dict[str, float] = defaultdict(float)
    for sid, secs in per_subject.items():
        info = infos.get(sid)
        if info is None:
            continue
        for g in rules.matching_groups(info):
            per_group[g.id] += secs
    return dict(per_group), per_subject, infos


def utcnow_naive(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(tzinfo=None)
