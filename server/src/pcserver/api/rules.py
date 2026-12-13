"""Groups, matchers, policies, global settings, decision preview."""

from __future__ import annotations

from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..auth.sessions import current_adult
from ..errors import ApiError, ErrorResponse, bad_request, not_found
from ..models import Group, IgnoredItem, Kid, Matcher, Policy, PolicyKid, ScheduleEntry, UsageLimit
from ..rules import timeutil
from ..rules.check import run_check
from ..rules.matching import normalize_value
from ..rules.service import get_settings
from ..state import AppState, get_db, get_state
from ..subjects import SubjectIn, to_info
from .common import Action, Decision, Source, get_kid, kid_device_ids, publish_devices, rules_changed

router = APIRouter(
    prefix="/api",
    dependencies=[Depends(current_adult)],
    responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)

MatcherKind = Literal[
    "app", "domain", "url_prefix", "url_pattern", "youtube_channel", "browser", "process", "all"
]
Period = Literal["day", "week", "month"]


class MatcherIn(BaseModel):
    kind: MatcherKind
    value: str = Field(min_length=1, max_length=2000)
    label: str | None = Field(default=None, max_length=300)


class MatcherOut(BaseModel):
    id: str
    group_id: str
    kind: MatcherKind
    value: str
    label: str | None = None


class ScheduleIn(BaseModel):
    weekdays: int = Field(default=127, ge=1, le=127, description="Bitmask: Mon = 1 … Sun = 64")
    start: str = Field(pattern=r"^\d{2}:\d{2}$")
    end: str = Field(
        pattern=r"^\d{2}:\d{2}$", description="end <= start crosses midnight; 00:00–00:00 = all day"
    )
    action: Action

    @field_validator("start", "end")
    @classmethod
    def _hm(cls, v: str) -> str:
        timeutil.parse_hm(v)
        return v


class ScheduleOut(BaseModel):
    id: str
    weekdays: int
    start: str
    end: str
    action: Action


class LimitIn(BaseModel):
    period: Period
    challenge_after_minutes: int | None = Field(default=None, ge=0, le=44640)
    block_after_minutes: int | None = Field(default=None, ge=0, le=44640)

    @model_validator(mode="after")
    def _one(self) -> LimitIn:
        if self.challenge_after_minutes is None and self.block_after_minutes is None:
            raise ValueError("set challenge_after_minutes or block_after_minutes")
        return self


class LimitOut(BaseModel):
    id: str
    period: Period
    challenge_after_minutes: int | None = None
    block_after_minutes: int | None = None


class PolicyIn(BaseModel):
    enabled: bool = True
    all_kids: bool = True
    kid_ids: list[str] = []
    schedule: list[ScheduleIn] = Field(default=[], max_length=50)
    limits: list[LimitIn] = Field(default=[], max_length=10)


class PolicyOut(BaseModel):
    id: str
    group_id: str
    enabled: bool
    all_kids: bool
    kid_ids: list[str]
    schedule: list[ScheduleOut]
    limits: list[LimitOut]


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    color: str = Field(default="", max_length=20)
    matchers: list[MatcherIn] = []


class GroupPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    color: str | None = Field(default=None, max_length=20)


class GroupOut(BaseModel):
    id: str
    name: str
    color: str
    seed_key: str | None
    matchers: list[MatcherOut]
    policies: list[PolicyOut]


def matcher_out(m: Matcher) -> MatcherOut:
    return MatcherOut(id=m.id, group_id=m.group_id, kind=m.kind, value=m.value, label=m.label)  # type: ignore[arg-type]


def policy_out(p: Policy) -> PolicyOut:
    return PolicyOut(
        id=p.id,
        group_id=p.group_id,
        enabled=p.enabled,
        all_kids=p.all_kids,
        kid_ids=[k.kid_id for k in p.kids],
        schedule=[
            ScheduleOut(id=e.id, weekdays=e.weekdays, start=e.start, end=e.end, action=e.action)  # type: ignore[arg-type]
            for e in sorted(p.schedule, key=lambda e: (e.start, e.end))
        ],
        limits=[
            LimitOut(
                id=lim.id,
                period=lim.period,  # pyright: ignore[reportArgumentType]
                challenge_after_minutes=lim.challenge_after_minutes,
                block_after_minutes=lim.block_after_minutes,
            )
            for lim in p.limits
        ],
    )


def group_out(g: Group) -> GroupOut:
    return GroupOut(
        id=g.id,
        name=g.name,
        color=g.color,
        seed_key=g.seed_key,
        matchers=[matcher_out(m) for m in g.matchers],
        policies=[policy_out(p) for p in g.policies],
    )


def _load_group(db: Session, group_id: str) -> Group:
    g = db.scalar(
        select(Group)
        .where(Group.id == group_id)
        .options(selectinload(Group.matchers), selectinload(Group.policies))
        .execution_options(populate_existing=True)
    )
    if g is None:
        raise not_found("Unknown group.")
    return g


def _touches_processes(db: Session) -> bool:
    """A pending change adds, edits or removes a `process` matcher (device config `processes`)."""
    for o in (*db.new, *db.dirty, *db.deleted):
        if isinstance(o, Matcher):
            if o.kind == "process" or "process" in (inspect(o).attrs.kind.history.deleted or ()):
                return True
        elif isinstance(o, Group) and o in db.deleted and any(m.kind == "process" for m in o.matchers):
            return True
    return False


def _commit(st: AppState, db: Session, what: str = "This name is already used.") -> None:
    config = _touches_processes(db)
    if config:
        get_settings(db).config_version += 1
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise ApiError(409, "conflict", what) from e
    if config:
        version = get_settings(db).config_version
        publish_devices(st, kid_device_ids(db), "config_changed", {"config_version": version})
    rules_changed(st, db)


def _clean_matcher(m: MatcherIn) -> MatcherIn:
    v = normalize_value(m.kind, m.value)
    if not v:
        raise bad_request("Empty matcher value.")
    return MatcherIn(kind=m.kind, value=v, label=m.label)


# Groups


@router.get("/groups", response_model=list[GroupOut], tags=["rules"])
def list_groups(db: Session = Depends(get_db)) -> list[GroupOut]:
    gs = db.scalars(
        select(Group).options(selectinload(Group.matchers), selectinload(Group.policies)).order_by(Group.name)
    )
    return [group_out(g) for g in gs]


@router.post(
    "/groups",
    response_model=GroupOut,
    status_code=201,
    tags=["rules"],
    responses={409: {"model": ErrorResponse}},
)
def create_group(body: GroupIn, st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> GroupOut:
    g = Group(name=body.name.strip(), color=body.color, created_at=st.clock.now())
    db.add(g)
    seen = set()
    for m in map(_clean_matcher, body.matchers):
        if (m.kind, m.value) in seen:
            continue
        seen.add((m.kind, m.value))
        g.matchers.append(Matcher(kind=m.kind, value=m.value, label=m.label))
    _commit(st, db)
    return group_out(_load_group(db, g.id))


@router.get("/groups/{group_id}", response_model=GroupOut, tags=["rules"])
def read_group(group_id: str, db: Session = Depends(get_db)) -> GroupOut:
    return group_out(_load_group(db, group_id))


@router.patch(
    "/groups/{group_id}", response_model=GroupOut, tags=["rules"], responses={409: {"model": ErrorResponse}}
)
def update_group(
    group_id: str, body: GroupPatch, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> GroupOut:
    g = _load_group(db, group_id)
    if body.name is not None:
        g.name = body.name.strip()
    if body.color is not None:
        g.color = body.color
    _commit(st, db)
    return group_out(_load_group(db, group_id))


def _require_unused_group(st: AppState, db: Session, group_id: str) -> None:
    for kid in db.scalars(select(Kid).where(Kid.focus_until > st.clock.now())):
        if group_id in kid.focus_group_ids:
            raise bad_request(f"Remove this group from the active block for {kid.name} first.")


@router.delete("/groups/{group_id}", status_code=204, response_class=Response, tags=["rules"])
def delete_group(group_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> Response:
    _require_unused_group(st, db, group_id)
    db.delete(_load_group(db, group_id))
    _commit(st, db)
    return Response(status_code=204)


# Matchers


@router.post(
    "/groups/{group_id}/matchers",
    response_model=MatcherOut,
    status_code=201,
    tags=["rules"],
    responses={409: {"model": ErrorResponse}},
)
def add_matcher(
    group_id: str, body: MatcherIn, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> MatcherOut:
    _load_group(db, group_id)
    m = _clean_matcher(body)
    if m.kind == "all":
        _require_unused_group(st, db, group_id)
    db.execute(delete(IgnoredItem).where(IgnoredItem.kind == m.kind, IgnoredItem.value == m.value))
    row = Matcher(group_id=group_id, kind=m.kind, value=m.value, label=m.label)
    db.add(row)
    _commit(st, db, "This matcher is already in the group.")
    return matcher_out(row)


@router.patch(
    "/matchers/{matcher_id}",
    response_model=MatcherOut,
    tags=["rules"],
    responses={409: {"model": ErrorResponse}},
)
def update_matcher(
    matcher_id: str, body: MatcherIn, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> MatcherOut:
    row = db.get(Matcher, matcher_id)
    if row is None:
        raise not_found()
    m = _clean_matcher(body)
    if m.kind == "all":
        _require_unused_group(st, db, row.group_id)
    row.kind, row.value, row.label = m.kind, m.value, m.label
    _commit(st, db, "This matcher is already in the group.")
    return matcher_out(row)


@router.delete("/matchers/{matcher_id}", status_code=204, response_class=Response, tags=["rules"])
def delete_matcher(
    matcher_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> Response:
    row = db.get(Matcher, matcher_id)
    if row is None:
        raise not_found()
    db.delete(row)
    _commit(st, db)
    return Response(status_code=204)


# Policies


def _apply_policy(db: Session, p: Policy, body: PolicyIn) -> None:
    if not body.all_kids:
        known = set(db.scalars(select(Kid.id).where(Kid.id.in_(body.kid_ids))))
        if missing := set(body.kid_ids) - known:
            raise bad_request(f"Unknown kid: {sorted(missing)[0]}")
    p.enabled = body.enabled
    p.all_kids = body.all_kids
    p.kids = [PolicyKid(kid_id=k) for k in dict.fromkeys(body.kid_ids)] if not body.all_kids else []
    p.schedule = [
        ScheduleEntry(weekdays=e.weekdays, start=e.start, end=e.end, action=e.action) for e in body.schedule
    ]
    p.limits = [
        UsageLimit(
            period=lim.period,
            challenge_after_minutes=lim.challenge_after_minutes,
            block_after_minutes=lim.block_after_minutes,
        )
        for lim in body.limits
    ]


def _load_policy(db: Session, policy_id: str) -> Policy:
    p = db.get(Policy, policy_id)
    if p is None:
        raise not_found("Unknown policy.")
    return p


@router.post("/groups/{group_id}/policies", response_model=PolicyOut, status_code=201, tags=["rules"])
def create_policy(
    group_id: str, body: PolicyIn, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> PolicyOut:
    _load_group(db, group_id)
    p = Policy(group_id=group_id, created_at=st.clock.now())
    db.add(p)
    _apply_policy(db, p, body)
    _commit(st, db)
    return policy_out(p)


@router.put("/policies/{policy_id}", response_model=PolicyOut, tags=["rules"])
def replace_policy(
    policy_id: str, body: PolicyIn, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> PolicyOut:
    """Replace the whole policy (schedule entries and limits included)."""
    p = _load_policy(db, policy_id)
    _apply_policy(db, p, body)
    _commit(st, db)
    db.refresh(p)
    return policy_out(p)


class PolicyEnabled(BaseModel):
    enabled: bool


@router.patch("/policies/{policy_id}", response_model=PolicyOut, tags=["rules"])
def toggle_policy(
    policy_id: str, body: PolicyEnabled, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> PolicyOut:
    p = _load_policy(db, policy_id)
    p.enabled = body.enabled
    _commit(st, db)
    return policy_out(p)


@router.delete("/policies/{policy_id}", status_code=204, response_class=Response, tags=["rules"])
def delete_policy(
    policy_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> Response:
    db.delete(_load_policy(db, policy_id))
    _commit(st, db)
    return Response(status_code=204)


# Settings


class SettingsOut(BaseModel):
    timezone: str
    global_instructions: str
    learned_summary: str
    default_app_action: Action
    default_web_action: Action
    offline_default_action: Decision
    llm_wait_seconds: int
    cache_minutes: int
    silent_after_minutes: int
    extension_missing_seconds: int
    idle_seconds: int
    notify_challenge_continue: bool
    notify_device_alerts: bool
    llm_configured: bool
    llm_model: str
    vapid_public_key: str


class SettingsPatch(BaseModel):
    timezone: str | None = None
    global_instructions: str | None = Field(default=None, max_length=8000)
    learned_summary: str | None = Field(default=None, max_length=8000)
    default_app_action: Action | None = None
    default_web_action: Action | None = None
    offline_default_action: Decision | None = None
    llm_wait_seconds: int | None = Field(default=None, ge=1, le=11)
    cache_minutes: int | None = Field(default=None, ge=5, le=1440)
    silent_after_minutes: int | None = Field(default=None, ge=2, le=1440)
    extension_missing_seconds: int | None = Field(default=None, ge=5, le=600)
    idle_seconds: int | None = Field(default=None, ge=30, le=3600)
    notify_challenge_continue: bool | None = None
    notify_device_alerts: bool | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        if v is not None:
            try:
                ZoneInfo(v)
            except Exception as e:
                raise ValueError("unknown time zone") from e
        return v


def settings_out(st: AppState, db: Session) -> SettingsOut:
    s = get_settings(db)
    return SettingsOut(
        timezone=s.timezone,
        global_instructions=s.global_instructions,
        learned_summary=s.learned_summary or "",
        default_app_action=s.default_app_action,  # type: ignore[arg-type]
        default_web_action=s.default_web_action,  # type: ignore[arg-type]
        offline_default_action=s.offline_default_action,  # type: ignore[arg-type]
        llm_wait_seconds=s.llm_wait_seconds,
        cache_minutes=s.cache_minutes,
        silent_after_minutes=s.silent_after_minutes,
        extension_missing_seconds=s.extension_missing_seconds,
        idle_seconds=s.idle_seconds,
        notify_challenge_continue=s.notify_challenge_continue,
        notify_device_alerts=s.notify_device_alerts,
        llm_configured=st.llm.configured,
        llm_model=st.config.llm_model if st.llm.configured else "",
        vapid_public_key=st.push.public_key,
    )


DEVICE_CONFIG_FIELDS = {
    "cache_minutes",
    "offline_default_action",
    "idle_seconds",
    "extension_missing_seconds",
}
RULE_FIELDS = {
    "cache_minutes",
    "timezone",
    "default_app_action",
    "default_web_action",
    "global_instructions",
    "learned_summary",
}


@router.get("/settings", response_model=SettingsOut, tags=["settings"])
def read_settings(st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> SettingsOut:
    return settings_out(st, db)


@router.patch("/settings", response_model=SettingsOut, tags=["settings"])
def update_settings(
    body: SettingsPatch, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> SettingsOut:
    s = get_settings(db)
    changed = set()
    for f, v in body.model_dump(exclude_unset=True).items():
        if v is not None and getattr(s, f) != v:
            setattr(s, f, v)
            changed.add(f)
    if changed & DEVICE_CONFIG_FIELDS:
        s.config_version += 1
    db.commit()
    if changed & DEVICE_CONFIG_FIELDS:
        publish_devices(st, kid_device_ids(db), "config_changed", {"config_version": s.config_version})
    if changed & RULE_FIELDS:
        rules_changed(st, db)
    return settings_out(st, db)


# Preview


class PreviewIn(BaseModel):
    subject: SubjectIn


class PreviewOut(BaseModel):
    title: str = Field(description="Checked subject: page or video title, or app name")
    channel: str | None = Field(description="YouTube channel name, if any")
    decision: Decision
    source: Source
    reason: str | None
    parent_note: str | None
    ttl_seconds: int
    llm_pending: bool
    trace: dict[str, object]


@router.post("/kids/{kid_id}/preview", response_model=PreviewOut, tags=["rules"])
async def preview(kid_id: str, body: PreviewIn, request: Request) -> PreviewOut:
    """Decision for a subject now, without logging. May call the LLM.

    A web subject without `meta` (a pasted URL) gets the page details first, as the extension sends them.
    """
    st: AppState = request.app.state.pc
    from starlette.concurrency import run_in_threadpool

    from ..db import session_scope

    def exists() -> None:
        with session_scope(st.sessions) as db:
            get_kid(db, kid_id)

    await run_in_threadpool(exists)
    from .. import enrich

    subject = await enrich.enrich(body.subject, enrich.fetch_text)
    try:
        info = to_info(subject)
    except ValueError as e:
        raise bad_request(str(e)) from e
    r = await run_check(st, kid_id, None, info, log=False)
    channel = info.meta.get("channel_name")
    return PreviewOut(
        title=info.display_name,
        channel=channel if isinstance(channel, str) else None,
        decision=r.decision,  # type: ignore[arg-type]
        source=r.source,  # type: ignore[arg-type]
        reason=r.reason,
        parent_note=r.parent_note,
        ttl_seconds=r.ttl_seconds,
        llm_pending=r.llm_pending,
        trace=r.trace,
    )
