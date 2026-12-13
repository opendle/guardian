"""Timeline, stats, unknown subjects, decision details."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, defer, joinedload

from ..auth.sessions import current_adult
from ..clock import fmt_ts, parse_ts
from ..db import insert_ignore
from ..errors import ErrorResponse, bad_request, not_found
from ..models import (
    AccessRequest,
    Alert,
    ChallengeResponse,
    Check,
    Device,
    Grant,
    IgnoredItem,
    Kid,
    Segment,
    Subject,
)
from ..rules import timeutil
from ..rules.service import group_seconds, screen_seconds, subject_seconds, tz_of
from ..state import AppState, get_db, get_state
from ..subjects import info_from_row, is_blank_page
from .common import Ctx, Decision, GrantOut, Source, SubjectOut, get_kid, grant_out, ts

router = APIRouter(
    prefix="/api",
    dependencies=[Depends(current_adult)],
    responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)

MERGE_GAP = timedelta(seconds=120)
MIN_ACTIVITY_SECONDS = 5
DECISION_COLLAPSE = timedelta(minutes=30)


# Interval parsing


def interval(
    db: Session, now: datetime, day: date | None, start: str | None, end: str | None
) -> tuple[datetime, datetime]:
    tz = tz_of(db)
    if start or end:
        try:
            a = parse_ts(start) if start else timeutil.period_bounds("day", now, tz)[0]
            b = parse_ts(end) if end else now
        except ValueError as e:
            raise bad_request("from/to must be RFC 3339 times") from e
    else:
        d = day or now.astimezone(tz).date()
        a, b = timeutil.wall(d, 0, tz), timeutil.wall(d + timedelta(days=1), 0, tz)
    if b <= a:
        raise bad_request("to must be after from")
    if b - a > timedelta(days=400):
        raise bad_request("Interval too long (max 400 days).")
    return a, b


# Timeline


class DecisionRef(BaseModel):
    check_id: str
    at: str
    decision: Decision
    source: Source
    reason: str | None
    parent_note: str | None


class ActivityEntry(BaseModel):
    type: Literal["activity"] = "activity"
    id: str
    at: str = Field(description="= started_at")
    started_at: str
    ended_at: str
    seconds: int = Field(description="On-screen seconds")
    open: bool
    background: bool = Field(default=False, description="Media playing while not on screen")
    device_id: str
    subject: SubjectOut
    decision: DecisionRef | None = None


class DecisionEntry(BaseModel):
    type: Literal["decision"] = "decision"
    id: str
    at: str
    last_at: str
    count: int
    device_id: str | None
    subject: SubjectOut
    decision: Decision
    source: Source
    reason: str | None
    parent_note: str | None


class ChallengeEntry(BaseModel):
    check_id: str | None = None
    parent_note: str | None = None
    type: Literal["challenge"] = "challenge"
    id: str
    at: str
    last_at: str
    count: int = Field(description="Same subject and choice within 30 min, collapsed")
    device_id: str
    subject: SubjectOut
    choice: Literal["continue", "go_back"]
    reason: str | None


class RequestEntry(BaseModel):
    check_id: str | None = None
    type: Literal["request"] = "request"
    id: str
    at: str
    device_id: str
    subject: SubjectOut
    message: str | None
    status: Literal["pending", "approved", "denied", "expired"]
    resolved_at: str | None
    resolution_reason: str | None = None
    permanent_action: Literal["allow", "block"] | None = None
    grant: GrantOut | None


class DeviceEntry(BaseModel):
    type: Literal["device"] = "device"
    id: str
    at: str
    device_id: str
    device_name: str
    kind: Literal["quit", "silent", "killed", "extension_missing", "unpaired"]
    closed_at: str | None


TimelineEntry = Annotated[
    ActivityEntry | DecisionEntry | ChallengeEntry | RequestEntry | DeviceEntry, Field(discriminator="type")
]


class TimelineOut(BaseModel):
    kid_id: str
    from_: str = Field(alias="from")
    to: str
    entries: list[TimelineEntry]

    model_config = {"populate_by_name": True}


@dataclass
class _Run:
    first: Segment
    subject_id: str
    start: datetime
    end: datetime
    seconds: float
    open: bool
    window_title: str | None


def merge_segments(segs: list[Segment], a: datetime, b: datetime) -> list[_Run]:
    """Merge consecutive segments of one subject and window (gap ≤ 120 s) into runs. Clips to [a, b)."""
    runs: list[_Run] = []
    for s in sorted(segs, key=lambda s: s.started_at):
        start, end = max(s.started_at, a), min(s.ended_at, b)
        if end < start:
            continue
        secs = (end - start).total_seconds()
        last = runs[-1] if runs else None
        if (
            last
            and last.first.device_id == s.device_id
            and last.subject_id == s.subject_id
            and last.first.background == s.background
            and last.window_title == s.window_title
            and start - last.end <= MERGE_GAP
        ):
            last.end = max(last.end, end)
            last.seconds += secs
            last.open = last.open or s.open
        else:
            runs.append(_Run(s, s.subject_id, start, end, secs, s.open, s.window_title))
    return runs


def build_timeline(
    st: AppState,
    db: Session,
    kid_id: str,
    a: datetime,
    b: datetime,
    kinds: set[str] | None = None,
    limit: int = 2000,
) -> list[Any]:
    ctx = Ctx(st, db)
    entries: list[Any] = []
    want = kinds or {"activity", "decision", "challenge", "request", "device"}

    checks = db.scalars(
        select(Check)
        .options(joinedload(Check.subject), defer(Check.trace))
        .where(Check.kid_id == kid_id, Check.created_at >= a - timedelta(days=1), Check.created_at < b)
        .order_by(Check.created_at)
    ).all()
    by_subject: dict[str, list[Check]] = defaultdict(list)
    for c in checks:
        by_subject[c.subject_id].append(c)

    def dref(c: Check) -> DecisionRef:
        return DecisionRef(
            check_id=c.id,
            at=fmt_ts(c.created_at),
            decision=c.decision,  # type: ignore[arg-type]
            source=c.source,  # type: ignore[arg-type]
            reason=c.reason,
            parent_note=c.parent_note,
        )

    if "activity" in want:
        segs = db.scalars(
            select(Segment)
            .options(joinedload(Segment.subject))
            .where(Segment.kid_id == kid_id, Segment.ended_at > a, Segment.started_at < b)
        ).all()
        shown = [s for s in segs if not is_blank_page(s.subject.url)]
        for run in merge_segments(shown, a, b):
            if run.seconds < MIN_ACTIVITY_SECONDS and not run.open:
                continue
            last_check = None
            for c in by_subject.get(run.subject_id, ()):
                if (
                    c.device_id == run.first.device_id
                    and c.created_at <= run.end
                    and c.created_at + timedelta(seconds=c.ttl_seconds) >= run.start
                ):
                    last_check = c
            entries.append(
                ActivityEntry(
                    id=run.first.id,
                    at=fmt_ts(run.start),
                    started_at=fmt_ts(run.start),
                    ended_at=fmt_ts(run.end),
                    seconds=round(run.seconds),
                    open=run.open,
                    background=run.first.background,
                    device_id=run.first.device_id,
                    subject=ctx.subject(run.first.subject).model_copy(
                        update={"window_title": run.window_title}
                    ),
                    decision=dref(last_check) if last_check else None,
                )
            )

    answered: set[str] = set()
    if "challenge" in want:
        by_id = {c.id: c for c in checks}
        last_cr: dict[tuple[str, str, str, str | None], ChallengeEntry] = {}
        for cr in db.scalars(
            select(ChallengeResponse)
            .options(joinedload(ChallengeResponse.subject))
            .where(ChallengeResponse.kid_id == kid_id, ChallengeResponse.at >= a, ChallengeResponse.at < b)
            .order_by(ChallengeResponse.at)
        ):
            check = by_id.get(cr.check_id or "")
            if check and (
                check.device_id != cr.device_id
                or check.subject_id != cr.subject_id
                or check.decision != "challenge"
            ):
                check = None
            if check:
                answered.add(check.id)
            k = (cr.subject_id, cr.device_id, cr.choice, check.reason if check else None)
            prev_cr = last_cr.get(k)
            if prev_cr and cr.at - parse_ts(prev_cr.last_at) <= DECISION_COLLAPSE:
                prev_cr.count += 1
                prev_cr.last_at = fmt_ts(cr.at)
                continue
            ce = ChallengeEntry(
                id=cr.id,
                at=fmt_ts(cr.at),
                last_at=fmt_ts(cr.at),
                count=1,
                device_id=cr.device_id,
                subject=ctx.subject(cr.subject),
                choice=cr.choice,  # type: ignore[arg-type]
                reason=check.reason if check else None,
                parent_note=check.parent_note if check else None,
                check_id=check.id if check else None,
            )
            last_cr[k] = ce
            entries.append(ce)

    if "request" in want:
        for r in db.scalars(
            select(AccessRequest)
            .options(joinedload(AccessRequest.subject))
            .where(
                AccessRequest.kid_id == kid_id, AccessRequest.created_at >= a, AccessRequest.created_at < b
            )
        ):
            if r.check_id:
                answered.add(r.check_id)
            g = db.get(Grant, r.grant_id) if r.grant_id else None
            perm = r.permanent_action if r.permanent_action in ("allow", "block") else None
            entries.append(
                RequestEntry(
                    check_id=r.check_id,
                    id=r.id,
                    at=fmt_ts(r.created_at),
                    device_id=r.device_id,
                    subject=ctx.subject(r.subject),
                    message=r.message,
                    status=r.status,  # type: ignore[arg-type]
                    resolved_at=ts(r.resolved_at),
                    resolution_reason=r.resolution_reason,
                    permanent_action=perm,  # type: ignore[arg-type]
                    grant=grant_out(g) if g else None,
                )
            )

    if "decision" in want:
        # A recheck can issue a new ID while the same prompt stays on screen.
        last: dict[tuple[str, str | None], DecisionEntry] = {}
        for c in checks:
            if c.created_at < a:
                continue
            dk = (c.subject_id, c.device_id)
            prev = last.get(dk)
            same = (
                prev is not None
                and prev.decision == c.decision
                and prev.source == c.source
                and prev.reason == c.reason
                and prev.parent_note == c.parent_note
                and c.created_at - parse_ts(prev.last_at) <= DECISION_COLLAPSE
            )
            if c.decision == "allow" or c.id in answered:
                if same and prev:
                    entries.remove(prev)
                last.pop(dk, None)
                continue
            if same and prev:
                prev.count += 1
                prev.last_at = fmt_ts(c.created_at)
                continue
            e = DecisionEntry(
                id=c.id,
                at=fmt_ts(c.created_at),
                last_at=fmt_ts(c.created_at),
                count=1,
                device_id=c.device_id,
                subject=ctx.subject(c.subject),
                decision=c.decision,  # type: ignore[arg-type]
                source=c.source,  # type: ignore[arg-type]
                reason=c.reason,
                parent_note=c.parent_note,
            )
            last[dk] = e
            entries.append(e)

    if "device" in want:
        rows = db.execute(
            select(Alert, Device)
            .join(Device, Device.id == Alert.device_id)
            .where(Device.kid_id == kid_id, Alert.opened_at >= a, Alert.opened_at < b)
        ).all()
        for al, dev in rows:
            if (al.data or {}).get("asleep"):
                continue  # a late sleep event showed this silence was sleep
            entries.append(
                DeviceEntry(
                    id=al.id,
                    at=fmt_ts(al.opened_at),
                    device_id=dev.id,
                    device_name=dev.name,
                    kind=al.kind,  # type: ignore[arg-type]
                    closed_at=ts(al.closed_at),
                )
            )

    entries.sort(key=lambda e: e.at, reverse=True)
    return entries[:limit]


@router.get(
    "/kids/{kid_id}/timeline", response_model=TimelineOut, response_model_by_alias=True, tags=["activity"]
)
def timeline(
    kid_id: str,
    day: date | None = Query(
        default=None, alias="date", description="Local day (settings time zone). Default: today."
    ),
    from_: str | None = Query(default=None, alias="from", description="RFC 3339; overrides date"),
    to: str | None = Query(default=None, description="RFC 3339; overrides date"),
    types: str | None = Query(
        default=None, description="Comma list: activity,decision,challenge,request,device"
    ),
    limit: int = Query(default=2000, ge=1, le=5000),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> TimelineOut:
    """Entries newest first. Activity = merged segments with on-screen seconds."""
    get_kid(db, kid_id)
    a, b = interval(db, st.clock.now(), day, from_, to)
    kinds = {t.strip() for t in types.split(",")} if types else None
    return TimelineOut(
        kid_id=kid_id,
        **{"from": fmt_ts(a)},
        to=fmt_ts(b),
        entries=build_timeline(st, db, kid_id, a, b, kinds, limit),
    )


# Stats


class GroupStat(BaseModel):
    id: str
    name: str
    color: str
    seconds: int


class AppStat(BaseModel):
    bundle_id: str
    name: str
    seconds: int


class SiteStat(BaseModel):
    host: str
    seconds: int


class ChannelStat(BaseModel):
    channel_id: str
    channel_name: str
    seconds: int


class SubjectStat(BaseModel):
    subject: SubjectOut
    seconds: int


class DayStat(BaseModel):
    date: date
    seconds: int


class StatsOut(BaseModel):
    kid_id: str
    from_: str = Field(alias="from")
    to: str
    total_seconds: int
    by_group: list[GroupStat]
    by_app: list[AppStat]
    by_site: list[SiteStat]
    by_youtube_channel: list[ChannelStat]
    top_subjects: list[SubjectStat]
    by_day: list[DayStat]

    model_config = {"populate_by_name": True}


@router.get("/kids/{kid_id}/stats", response_model=StatsOut, response_model_by_alias=True, tags=["activity"])
def stats(
    kid_id: str,
    day: date | None = Query(default=None, alias="date"),
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = None,
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> StatsOut:
    """On-screen time over an interval. Default: today. A subject in many groups counts in each group."""
    get_kid(db, kid_id)
    now = st.clock.now()
    a, b = interval(db, now, day, from_, to)
    ctx = Ctx(st, db)
    per_group, per_subject, infos = group_seconds(db, ctx.rules, kid_id, a, min(b, now) if a < now else b)
    names = {g.id: g.name for g in ctx.rules.groups}
    apps: dict[str, list[Any]] = {}
    sites: dict[str, float] = defaultdict(float)
    channels: dict[str, list[Any]] = {}
    for sid, secs in per_subject.items():
        info = infos.get(sid)
        if info is None:
            continue
        if info.kind == "app" and info.bundle_id:
            app_key = f"{info.bundle_id}/{info.process}" if info.process else info.bundle_id
            e = apps.setdefault(app_key, [info.display_name, 0.0])
            e[1] += secs
        elif info.host:
            sites[info.host.removeprefix("www.")] += secs
        if info.channel_id:
            c = channels.setdefault(
                info.channel_id, [str(info.meta.get("channel_name") or info.channel_id), 0.0]
            )
            c[1] += secs
    listed = [s for s in per_subject if not (s in infos and is_blank_page(infos[s].url))]
    top_ids = sorted(listed, key=lambda s: -per_subject[s])[:20]
    subjects = {s.id: s for s in db.scalars(select(Subject).where(Subject.id.in_(top_ids)))}
    tz = tz_of(db)
    days: list[DayStat] = []
    d0, d1 = a.astimezone(tz).date(), (b - timedelta(microseconds=1)).astimezone(tz).date()
    if (d1 - d0).days <= 62:
        d = d0
        while d <= d1:
            da, db_ = (
                max(a, timeutil.wall(d, 0, tz)),
                min(b, timeutil.wall(d + timedelta(days=1), 0, tz), now),
            )
            secs = screen_seconds(db, kid_id, da, db_) if db_ > da else 0
            days.append(DayStat(date=d, seconds=round(secs)))
            d += timedelta(days=1)
    return StatsOut(
        kid_id=kid_id,
        **{"from": fmt_ts(a)},
        to=fmt_ts(b),
        total_seconds=round(screen_seconds(db, kid_id, a, min(b, now) if a < now else b)),
        by_group=sorted(
            (
                GroupStat(id=g, name=names.get(g, "?"), color=ctx.colors.get(g, ""), seconds=round(s))
                for g, s in per_group.items()
            ),
            key=lambda x: -x.seconds,
        ),
        by_app=sorted(
            (AppStat(bundle_id=k, name=v[0], seconds=round(v[1])) for k, v in apps.items()),
            key=lambda x: -x.seconds,
        )[:50],
        by_site=sorted(
            (SiteStat(host=k, seconds=round(v)) for k, v in sites.items()), key=lambda x: -x.seconds
        )[:50],
        by_youtube_channel=sorted(
            (ChannelStat(channel_id=k, channel_name=v[0], seconds=round(v[1])) for k, v in channels.items()),
            key=lambda x: -x.seconds,
        )[:50],
        top_subjects=[
            SubjectStat(subject=ctx.subject(subjects[s]), seconds=round(per_subject[s]))
            for s in top_ids
            if s in subjects
        ],
        by_day=days,
    )


# Unknown subjects


class MatcherSuggestion(BaseModel):
    kind: Literal["app", "domain", "youtube_channel", "process"]
    value: str
    label: str


class UnknownItem(BaseModel):
    matcher: MatcherSuggestion
    seconds: int
    visits: int = Field(
        description="Visits in the interval: consecutive on-screen segments of one subject count once"
    )
    kid_ids: list[str]
    last_seen_at: str
    example_url: str | None = None
    example: str | None = Field(description="A title or URL seen for this item")


def visit_counts(db: Session, kid_id: str, a: datetime, b: datetime) -> dict[str, int]:
    """Visits per subject id, with the timeline merge rule (same subject, gap ≤ 120 s: one visit)."""
    rows = db.execute(
        select(Segment.subject_id, Segment.started_at, Segment.ended_at)
        .where(
            Segment.kid_id == kid_id,
            Segment.background.is_(False),
            Segment.ended_at > a,
            Segment.started_at < b,
        )
        .order_by(Segment.started_at)
    ).all()
    out: dict[str, int] = defaultdict(int)
    prev: tuple[str, datetime] | None = None
    for sid, start, end in rows:
        if prev is None or prev[0] != sid or start - prev[1] > MERGE_GAP:
            out[sid] += 1
        prev = (sid, max(end, prev[1]) if prev and prev[0] == sid else end)
    return out


@router.get("/unknown", response_model=list[UnknownItem], tags=["rules"])
def unknown(
    days: int = Query(default=7, ge=1, le=400),
    kid_id: str | None = None,
    ignored: bool = Query(
        default=False, description="true: only ignored items; false: ignored items left out"
    ),
    limit: int = Query(default=50, ge=1, le=500),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> list[UnknownItem]:
    """Recent apps, sites and YouTube channels in no group, most used first. Add one with POST /api/groups/{id}/matchers."""
    now = st.clock.now()
    a = now - timedelta(days=days)
    ctx = Ctx(st, db)
    kids = [kid_id] if kid_id else list(db.scalars(select(Kid.id)))
    channel_values = {m.value for g in ctx.rules.groups for m in g.matchers if m.kind == "youtube_channel"}
    hidden = {(i.kind, i.value) for i in db.scalars(select(IgnoredItem))}
    items: dict[tuple[str, str], dict[str, Any]] = {}
    for k in kids:
        per_subject = subject_seconds(db, k, a, now)
        visits = visit_counts(db, k, a, now)
        rows = {s.id: s for s in db.scalars(select(Subject).where(Subject.id.in_(list(per_subject))))}
        for sid, secs in per_subject.items():
            row = rows.get(sid)
            if row is None:
                continue
            info = info_from_row(row)
            sugg: list[MatcherSuggestion] = []
            if not ctx.rules.matching_groups(info):
                if info.process:
                    sugg.append(
                        MatcherSuggestion(kind="process", value=info.process, label=info.process_name or "")
                    )
                elif info.kind == "app" and info.bundle_id:
                    sugg.append(MatcherSuggestion(kind="app", value=info.bundle_id, label=info.display_name))
                elif info.host and info.url and info.url.startswith(("http://", "https://")):
                    host = info.host.removeprefix("www.")
                    sugg.append(MatcherSuggestion(kind="domain", value=host, label=host))
            if info.channel_id and info.channel_id not in channel_values:
                sugg.append(
                    MatcherSuggestion(
                        kind="youtube_channel",
                        value=info.channel_id,
                        label=str(info.meta.get("channel_name") or info.channel_id),
                    )
                )
            for m in sugg:
                if ((m.kind, m.value) in hidden) != ignored:
                    continue
                it = items.setdefault(
                    (m.kind, m.value),
                    {
                        "matcher": m,
                        "seconds": 0.0,
                        "visits": 0,
                        "kids": set(),
                        "last": row.last_seen_at,
                        "example": None,
                        "best": 0.0,
                    },
                )
                it["seconds"] += secs
                it["visits"] += visits.get(sid, 0)
                it["kids"].add(k)
                it["last"] = max(it["last"], row.last_seen_at)
                if m.kind != "app" and secs > it["best"]:
                    it["best"] = secs
                    it["example_url"] = row.url
                    it["example"] = (row.title or row.url or "").removesuffix(" - YouTube") or None
    out = [
        UnknownItem(
            matcher=v["matcher"],
            seconds=round(v["seconds"]),
            visits=v["visits"],
            kid_ids=sorted(v["kids"]),
            last_seen_at=fmt_ts(v["last"]),
            example=v["example"],
            example_url=v.get("example_url"),
        )
        for v in items.values()
        if v["seconds"] >= 1
    ]
    out.sort(key=lambda x: -x.seconds)
    return out[:limit]


class IgnoreIn(BaseModel):
    matchers: list[MatcherSuggestion] = Field(min_length=1, max_length=500)


@router.post("/unknown/ignore", status_code=204, tags=["rules"])
def ignore(body: IgnoreIn, st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> None:
    """Hide items from GET /api/unknown. They show with `ignored=true`."""
    now = st.clock.now()
    for m in body.matchers:
        insert_ignore(
            db,
            IgnoredItem,
            {"kind": m.kind, "value": m.value, "label": m.label, "ignored_at": now},
            ["kind", "value"],
        )
    db.commit()


@router.post("/unknown/unignore", status_code=204, tags=["rules"])
def unignore(body: IgnoreIn, db: Session = Depends(get_db)) -> None:
    for m in body.matchers:
        db.execute(delete(IgnoredItem).where(IgnoredItem.kind == m.kind, IgnoredItem.value == m.value))
    db.commit()


# Check details


class CheckOut(BaseModel):
    id: str
    at: str
    kid_id: str
    device_id: str | None
    subject: SubjectOut
    decision: Decision
    source: Source
    reason: str | None
    parent_note: str | None
    ttl_seconds: int
    llm_pending: bool
    latency_ms: int
    trace: dict[str, Any] = Field(description="groups, grant, actions, usage_minutes, ttl_limits, llm")


@router.get("/checks/{check_id}", response_model=CheckOut, tags=["activity"])
def read_check(check_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> CheckOut:
    c = db.get(Check, check_id)
    if c is None:
        raise not_found()
    return CheckOut(
        id=c.id,
        at=fmt_ts(c.created_at),
        kid_id=c.kid_id,
        device_id=c.device_id,
        subject=Ctx(st, db).subject(c.subject),
        decision=c.decision,  # type: ignore[arg-type]
        source=c.source,  # type: ignore[arg-type]
        reason=c.reason,
        parent_note=c.parent_note,
        ttl_seconds=c.ttl_seconds,
        llm_pending=c.llm_pending,
        latency_ms=c.latency_ms,
        trace=c.trace,
    )
