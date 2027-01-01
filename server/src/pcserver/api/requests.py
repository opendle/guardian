"""Access requests (approve / deny) and grants."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..auth.sessions import current_adult
from ..clock import fmt_ts
from ..db import insert_ignore
from ..device.alerts import close_alert
from ..device.routes import expire_if_due
from ..device.routes import grant_out as device_grant_out
from ..errors import ApiError, ErrorResponse, bad_request, not_found
from ..models import (
    AccessRequest,
    Adult,
    Check,
    Device,
    DeviceEvent,
    Grant,
    Group,
    Kid,
    Matcher,
    Policy,
    ScheduleEntry,
    Subject,
    new_id,
)
from ..push.notify import subject_label
from ..rules.matching import normalize_value
from ..rules.service import get_settings
from ..state import AppState, get_db, get_state
from ..subjects import info_from_row
from .common import (
    UNLOCK_BUNDLE_ID,
    UNPAIR_BUNDLE_ID,
    Ctx,
    GrantOut,
    GrantScopeOut,
    ScopeKind,
    SubjectOut,
    commit_controls,
    default_scope,
    end_unlocks,
    get_kid,
    grant_out,
    kid_device_ids,
    publish_device,
    publish_devices,
    rules_changed,
    scope_options,
    ts,
)

router = APIRouter(
    prefix="/api",
    responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)

Status = Literal["pending", "approved", "denied", "expired"]
PermanentAction = Literal["allow", "block"]

PERMANENT_GROUPS: dict[PermanentAction, tuple[str, str, str, str]] = {
    "allow": ("always_allow", "Skip AI checks", "#34c759", "allow"),
    "block": ("always_block", "Always blocked", "#ff3b30", "block"),
}


class RequestOut(BaseModel):
    check_id: str | None = None
    reason: str | None = None
    parent_note: str | None = None
    id: str
    kid_id: str
    kid_name: str
    device_id: str
    device_name: str
    subject: SubjectOut
    message: str | None
    status: Status
    created_at: str
    expires_at: str
    resolved_at: str | None
    resolved_by: str | None = Field(description="Adult name")
    resolution_reason: str | None = None
    permanent_action: PermanentAction | None = None
    grant: GrantOut | None
    scope_options: list[GrantScopeOut] = Field(description="Possible grant scopes, narrowest first")
    default_scope: GrantScopeOut


def request_check(db: Session, r: AccessRequest) -> Check | None:
    c = db.get(Check, r.check_id) if r.check_id else None
    return (
        c
        if c and c.kid_id == r.kid_id and c.device_id == r.device_id and c.subject_id == r.subject_id
        else None
    )


def check_source(db: Session, r: AccessRequest) -> str | None:
    c = request_check(db, r)
    return c.source if c else None


def request_out(ctx: Ctx, r: AccessRequest) -> RequestOut:
    db = ctx.db
    kid = db.get(Kid, r.kid_id)
    dev = db.get(Device, r.device_id)
    adult = db.get(Adult, r.resolved_by_adult_id) if r.resolved_by_adult_id else None
    g = db.get(Grant, r.grant_id) if r.grant_id else None
    opts = scope_options(ctx, r.subject)
    perm = r.permanent_action if r.permanent_action in ("allow", "block") else None
    check = request_check(db, r)
    return RequestOut(
        check_id=check.id if check else None,
        reason=check.reason if check else None,
        parent_note=check.parent_note if check else None,
        id=r.id,
        kid_id=r.kid_id,
        kid_name=kid.name if kid else "",
        device_id=r.device_id,
        device_name=dev.name if dev else "",
        subject=ctx.subject(r.subject),
        message=r.message,
        status=r.status,  # type: ignore[arg-type]
        created_at=fmt_ts(r.created_at),
        expires_at=fmt_ts(r.expires_at),
        resolved_at=ts(r.resolved_at),
        resolved_by=adult.name if adult else None,
        resolution_reason=r.resolution_reason,
        permanent_action=perm,  # type: ignore[arg-type]
        grant=grant_out(g) if g else None,
        scope_options=opts,
        default_scope=default_scope(opts, r.subject, check.source if check else None),
    )


def _kid_name(db: Session, kid_id: str) -> str:
    kid = db.get(Kid, kid_id)
    return kid.name if kid is not None else "unknown"


def list_requests_db(
    st: AppState, db: Session, status: str | None, kid_id: str | None, limit: int
) -> list[RequestOut]:
    now = st.clock.now()
    pend = db.scalars(
        select(AccessRequest).where(AccessRequest.status == "pending", AccessRequest.expires_at <= now)
    ).all()
    expired_kids: list[str] = []
    for r in pend:
        if expire_if_due(r, now):
            expired_kids.append(_kid_name(db, r.kid_id))
    if pend:
        db.commit()
        for kid_name in expired_kids:
            st.metrics.record_access_request(kid_name, "expired")
    q = (
        select(AccessRequest)
        .options(joinedload(AccessRequest.subject))
        .order_by(AccessRequest.created_at.desc())
        .limit(limit)
    )
    if status:
        q = q.where(AccessRequest.status == status)
    if kid_id:
        q = q.where(AccessRequest.kid_id == kid_id)
    ctx = Ctx(st, db)
    return [request_out(ctx, r) for r in db.scalars(q)]


@router.get(
    "/requests", response_model=list[RequestOut], tags=["requests"], dependencies=[Depends(current_adult)]
)
def list_requests(
    status: Status | None = None,
    kid_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> list[RequestOut]:
    return list_requests_db(st, db, status, kid_id, limit)


def _request(db: Session, request_id: str) -> AccessRequest:
    r = db.get(AccessRequest, request_id)
    if r is None:
        raise not_found("Unknown request.")
    return r


@router.get(
    "/requests/{request_id}",
    response_model=RequestOut,
    tags=["requests"],
    dependencies=[Depends(current_adult)],
)
def read_request(
    request_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> RequestOut:
    r = _request(db, request_id)
    if expire_if_due(r, st.clock.now()):
        kid_name = _kid_name(db, r.kid_id)
        db.commit()
        st.metrics.record_access_request(kid_name, "expired")
    return request_out(Ctx(st, db), r)


class ScopeIn(BaseModel):
    kind: ScopeKind
    value: str = Field(min_length=1, max_length=2000)


class ApproveIn(BaseModel):
    minutes: int | None = Field(default=None, ge=1, le=1440)
    always: bool = False
    scope: ScopeIn | None = Field(default=None, description="Default: `default_scope` of the request")
    reason: str | None = Field(default=None, max_length=500, description="Optional parent reason")
    remember_all_kids: bool = True
    remember_kid_ids: list[str] | None = Field(
        default=None,
        description="Kids whose AI memory should learn from this decision when `remember_all_kids` is false; empty list skips learning",
    )


class DenyIn(BaseModel):
    always: bool = False
    scope: ScopeIn | None = Field(default=None, description="Scope to always block when `always` is true")
    reason: str | None = Field(default=None, max_length=500, description="Optional parent reason")
    remember_all_kids: bool = True
    remember_kid_ids: list[str] | None = Field(
        default=None,
        description="Kids whose AI memory should learn from this decision when `remember_all_kids` is false; empty list skips learning",
    )


def _clean_reason(raw: str | None) -> str | None:
    if raw is None:
        return None
    s = raw.strip()
    return s or None


def _memory_targets(
    db: Session, kid_id: str, remember_all_kids: bool, remember_kid_ids: list[str] | None
) -> tuple[bool, list[str]]:
    if remember_all_kids:
        return True, []
    ids = [kid_id] if remember_kid_ids is None else list(dict.fromkeys(remember_kid_ids))
    if ids:
        known = set(db.scalars(select(Kid.id).where(Kid.id.in_(ids))))
        if missing := set(ids) - known:
            raise bad_request(f"Unknown kid: {sorted(missing)[0]}")
    return False, ids


def _matcher_label(raw: str | None) -> str | None:
    if raw is None:
        return None
    s = raw.strip()
    return s[:300] or None


def _matcher_from_scope(scope: GrantScopeOut, subject: Subject) -> tuple[str, str, str | None]:
    if scope.kind == "app":
        return ("app", normalize_value("app", scope.value), _matcher_label(scope.label))
    if scope.kind == "domain":
        return ("domain", normalize_value("domain", scope.value), None)
    if scope.kind == "youtube_channel":
        return ("youtube_channel", scope.value, _matcher_label(scope.label))
    if scope.kind == "subject":
        info = info_from_row(subject)
        if info.kind == "app" and info.process:
            return ("process", normalize_value("process", info.process), _matcher_label(info.process_name))
        if info.kind == "app" and info.bundle_id:
            return ("app", normalize_value("app", info.bundle_id), _matcher_label(info.app_name))
        if info.kind == "web" and info.url:
            kind = "url_pattern" if "*" not in info.url else "url_prefix"
            return (kind, normalize_value(kind, info.url), _matcher_label(subject_label(subject)))
    raise bad_request("Pick an app, website, channel or page for permanent rules.")


def _get_or_create_permanent_group(db: Session, now: datetime, action: PermanentAction) -> Group:
    seed_key, name, color, schedule_action = PERMANENT_GROUPS[action]
    # Keep a parent's custom group intact even if it has the same name.
    names = set(db.scalars(select(Group.name)))
    candidate = name
    suffix = 2
    while candidate in names:
        candidate = f"{name} ({suffix})"
        suffix += 1
    created = insert_ignore(
        db, Group, {"name": candidate, "color": color, "seed_key": seed_key, "created_at": now}, ["seed_key"]
    )
    g = db.scalar(select(Group).where(Group.seed_key == seed_key))
    assert g is not None
    if created:
        p = Policy(all_kids=True, enabled=True, created_at=now)
        p.schedule = [ScheduleEntry(weekdays=127, start="00:00", end="00:00", action=schedule_action)]
        g.policies = [p]
    return g


def _apply_permanent_rule(
    db: Session, now: datetime, action: PermanentAction, scope: GrantScopeOut, subject: Subject
) -> bool:
    """A permanent block takes precedence over an AI exception."""
    kind, value, label = _matcher_from_scope(scope, subject)
    target = _get_or_create_permanent_group(db, now, action)
    insert_ignore(
        db,
        Matcher,
        {"group_id": target.id, "kind": kind, "value": value, "label": label},
        ["group_id", "kind", "value"],
    )
    if action == "allow":
        return kind == "process"
    opposite_key = PERMANENT_GROUPS["allow"][0]
    opp = db.scalar(select(Group).where(Group.seed_key == opposite_key))
    if opp is not None:
        dup = db.scalar(
            select(Matcher).where(Matcher.group_id == opp.id, Matcher.kind == kind, Matcher.value == value)
        )
        if dup is not None:
            db.delete(dup)
    return kind == "process"


def _is_system_request(subject: Subject) -> bool:
    return subject.bundle_id in (UNLOCK_BUNDLE_ID, UNPAIR_BUNDLE_ID)


def _resolved(st: AppState, db: Session, r: AccessRequest, g: Grant | None) -> None:
    data: dict[str, object] = {"request_id": r.id, "status": r.status}
    if (go := device_grant_out(g)) is not None:
        data["grant"] = go.model_dump()
    ids = [r.device_id] if g and g.scope_kind == "unlock" else kid_device_ids(db, r.kid_id)
    publish_devices(st, ids, "request_resolved", data)
    st.hub.publish("parents", "request", {"request_id": r.id, "kid_id": r.kid_id, "status": r.status})


@router.post(
    "/requests/{request_id}/approve",
    response_model=RequestOut,
    tags=["requests"],
    responses={409: {"model": ErrorResponse}},
)
def approve(
    request_id: str,
    background_tasks: BackgroundTasks,
    body: ApproveIn | None = Body(default=None),
    adult: Adult = Depends(current_adult),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> RequestOut:
    """Approve, also after expiry. Approving twice replaces the grant."""
    payload = body or ApproveIn()
    r = _request(db, request_id)
    if r.status == "denied":
        raise ApiError(409, "already_denied", "This request was denied.")
    ctx = Ctx(st, db)
    opts = scope_options(ctx, r.subject)
    chosen = (
        default_scope(opts, r.subject, check_source(db, r))
        if payload.scope is None
        else next((o for o in opts if o.kind == payload.scope.kind and o.value == payload.scope.value), None)
    )
    if chosen is None:
        raise bad_request("Scope is not valid for this request.")
    reason = _clean_reason(payload.reason)
    now = st.clock.now()
    kid_name = _kid_name(db, r.kid_id)

    if chosen.kind == "unpair":
        dev = db.get(Device, r.device_id)
        r.status = "approved"
        r.resolved_at = now
        r.resolved_by_adult_id = adult.id
        r.resolution_reason = reason
        r.permanent_action = None
        r.grant_id = None
        if dev is not None:
            dev.token_hash = None
            for kind in ("quit", "silent", "extension_missing"):
                close_alert(db, dev, kind, now)
            db.add(
                DeviceEvent(
                    id=new_id(),
                    device_id=dev.id,
                    session_id=dev.session_id or "",
                    type="unpair",
                    at=now,
                    received_at=now,
                    data={"access_request_id": r.id, "approved_by": adult.name},
                )
            )
        db.commit()
        st.metrics.record_access_request(kid_name, "approved")
        publish_device(st, r.device_id, "request_resolved", {"request_id": r.id, "status": r.status})
        publish_device(st, r.device_id, "unpaired", {})
        st.hub.publish("parents", "request", {"request_id": r.id, "kid_id": r.kid_id, "status": r.status})
        st.hub.publish("parents", "device", {"device_id": r.device_id, "kid_id": r.kid_id})
        return request_out(Ctx(st, db), r)

    if payload.always:
        if chosen.kind == "unlock":
            raise bad_request("Full unlock cannot be permanent.")
        if r.grant_id:
            old = db.get(Grant, r.grant_id)
            if old is not None:
                db.delete(old)
            r.grant_id = None
        touched_proc = _apply_permanent_rule(db, now, "allow", chosen, r.subject)
        if touched_proc:
            get_settings(db).config_version += 1
        r.status = "approved"
        r.resolved_at = now
        r.resolved_by_adult_id = adult.id
        r.resolution_reason = reason
        r.permanent_action = "allow"
        db.commit()
        st.metrics.record_access_request(kid_name, "approved")
        if touched_proc:
            version = get_settings(db).config_version
            publish_devices(st, kid_device_ids(db), "config_changed", {"config_version": version})
        _resolved(st, db, r, None)
        rules_changed(st, db)
        return request_out(Ctx(st, db), r)

    mem_all, mem_kids = _memory_targets(db, r.kid_id, payload.remember_all_kids, payload.remember_kid_ids)
    if payload.minutes is None:
        raise bad_request("minutes is required unless `always` is true.")
    if r.grant_id:
        old = db.get(Grant, r.grant_id)
        if old is not None:
            db.delete(old)
    dev = db.get(Device, r.device_id) if chosen.kind == "unlock" else None
    if dev:
        end_unlocks(db, [dev], now)
    g = Grant(
        kid_id=r.kid_id,
        scope_kind=chosen.kind,
        scope_value=r.device_id if chosen.kind == "unlock" else chosen.value,
        label=chosen.label,
        starts_at=now,
        ends_at=now + timedelta(minutes=payload.minutes),
        created_by_adult_id=adult.id,
        access_request_id=r.id,
    )
    db.add(g)
    db.flush()
    r.status = "approved"
    r.resolved_at = now
    r.resolved_by_adult_id = adult.id
    r.resolution_reason = reason
    r.permanent_action = None
    r.grant_id = g.id
    if dev:
        dev.unlocked_until = g.ends_at
        db.add(
            DeviceEvent(
                id=new_id(),
                device_id=dev.id,
                session_id=dev.session_id or "",
                type="unlocked",
                at=now,
                received_at=now,
                data={"until": fmt_ts(g.ends_at), "minutes": payload.minutes, "access_request_id": r.id},
            )
        )
        commit_controls(st, db, [dev.id])
    else:
        db.commit()
        publish_devices(st, kid_device_ids(db, r.kid_id), "invalidate_cache", {"all": True})
    st.metrics.record_access_request(kid_name, "approved")
    _resolved(st, db, r, g)
    if reason and st.llm.configured and not _is_system_request(r.subject) and (mem_all or mem_kids):
        ev = {"outcome": "approved", "parent_reason": reason}
        background_tasks.add_task(
            st.llm.learn_from_decision, st, all_kids=mem_all, kid_ids=mem_kids, event=ev
        )
    return request_out(Ctx(st, db), r)


@router.post(
    "/requests/{request_id}/deny",
    response_model=RequestOut,
    tags=["requests"],
    responses={409: {"model": ErrorResponse}},
)
def deny(
    request_id: str,
    background_tasks: BackgroundTasks,
    body: DenyIn | None = Body(default=None),
    adult: Adult = Depends(current_adult),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> RequestOut:
    payload = body or DenyIn()
    r = _request(db, request_id)
    if r.status == "approved":
        raise ApiError(409, "already_approved", "This request was approved. End the grant instead.")
    now = st.clock.now()
    reason = _clean_reason(payload.reason)
    ctx = Ctx(st, db)
    opts = scope_options(ctx, r.subject)
    chosen: GrantScopeOut | None = None
    if payload.scope is not None:
        chosen = next(
            (o for o in opts if o.kind == payload.scope.kind and o.value == payload.scope.value), None
        )
        if chosen is None:
            raise bad_request("Scope is not valid for this request.")
    elif payload.always:
        chosen = default_scope(opts, r.subject, check_source(db, r))

    mem_all, mem_kids = _memory_targets(db, r.kid_id, payload.remember_all_kids, payload.remember_kid_ids)
    touched_proc = False
    if payload.always:
        if _is_system_request(r.subject):
            raise bad_request("System requests cannot be permanently blocked.")
        assert chosen is not None
        touched_proc = _apply_permanent_rule(db, now, "block", chosen, r.subject)
        if touched_proc:
            get_settings(db).config_version += 1
        r.permanent_action = "block"
    else:
        r.permanent_action = None

    r.status = "denied"
    r.resolved_at = now
    r.resolved_by_adult_id = adult.id
    r.resolution_reason = reason
    kid_name = _kid_name(db, r.kid_id)
    db.commit()
    st.metrics.record_access_request(kid_name, "denied")
    if touched_proc:
        version = get_settings(db).config_version
        publish_devices(st, kid_device_ids(db), "config_changed", {"config_version": version})
    _resolved(st, db, r, None)
    if payload.always:
        rules_changed(st, db)
    if reason and st.llm.configured and not _is_system_request(r.subject) and (mem_all or mem_kids):
        ev = {"outcome": "always_blocked" if payload.always else "denied", "parent_reason": reason}
        background_tasks.add_task(
            st.llm.learn_from_decision, st, all_kids=mem_all, kid_ids=mem_kids, event=ev
        )
    return request_out(Ctx(st, db), r)


# Grants


class GrantIn(BaseModel):
    minutes: int = Field(ge=1, le=10080)
    scope: ScopeIn
    label: str | None = Field(default=None, max_length=300)


@router.get(
    "/kids/{kid_id}/grants",
    response_model=list[GrantOut],
    tags=["requests"],
    dependencies=[Depends(current_adult)],
)
def list_grants(
    kid_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> list[GrantOut]:
    """Active and future grants."""
    get_kid(db, kid_id)
    rows = db.scalars(
        select(Grant).where(Grant.kid_id == kid_id, Grant.ends_at > st.clock.now()).order_by(Grant.ends_at)
    )
    return [grant_out(g) for g in rows]


@router.post("/kids/{kid_id}/grants", response_model=GrantOut, status_code=201, tags=["requests"])
def create_grant(
    kid_id: str,
    body: GrantIn,
    adult: Adult = Depends(current_adult),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> GrantOut:
    get_kid(db, kid_id)
    now = st.clock.now()
    g = Grant(
        kid_id=kid_id,
        scope_kind=body.scope.kind,
        scope_value=body.scope.value,
        label=body.label or body.scope.value,
        starts_at=now,
        ends_at=now + timedelta(minutes=body.minutes),
        created_by_adult_id=adult.id,
    )
    db.add(g)
    db.commit()
    publish_devices(st, kid_device_ids(db, g.kid_id), "invalidate_cache", {"all": True})
    return grant_out(g)


@router.delete(
    "/grants/{grant_id}",
    status_code=204,
    response_class=Response,
    tags=["requests"],
    dependencies=[Depends(current_adult)],
)
def end_grant(grant_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> Response:
    """End a grant now."""
    g = db.get(Grant, grant_id)
    if g is None:
        raise not_found()
    now = st.clock.now()
    if g.ends_at > now:
        if g.scope_kind == "unlock":
            device = db.get(Device, g.scope_value)
            if device and device.kid_id == g.kid_id and device.unlocked_until == g.ends_at:
                end_unlocks(db, [device], now)
                commit_controls(st, db, [device.id])
                st.hub.publish("parents", "device", {"device_id": device.id, "kid_id": g.kid_id})
                return Response(status_code=204)
        g.ends_at = max(now, g.starts_at)
    db.commit()
    publish_devices(st, kid_device_ids(db, g.kid_id), "invalidate_cache", {"all": True})
    return Response(status_code=204)
