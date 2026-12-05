"""Access requests (approve / deny) and grants."""

from __future__ import annotations

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..auth.sessions import current_adult
from ..clock import fmt_ts
from ..device.routes import expire_if_due
from ..device.routes import grant_out as device_grant_out
from ..errors import ApiError, ErrorResponse, bad_request, not_found
from ..models import AccessRequest, Adult, Check, Device, DeviceEvent, Grant, Kid, new_id
from ..state import AppState, get_db, get_state
from .common import (
    Ctx,
    GrantOut,
    GrantScopeOut,
    ScopeKind,
    SubjectOut,
    default_scope,
    get_kid,
    grant_out,
    kid_device_ids,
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


class RequestOut(BaseModel):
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
    grant: GrantOut | None
    scope_options: list[GrantScopeOut] = Field(description="Possible grant scopes, narrowest first")
    default_scope: GrantScopeOut


def check_source(db: Session, r: AccessRequest) -> str | None:
    c = db.get(Check, r.check_id) if r.check_id else None
    return c.source if c else None


def request_out(ctx: Ctx, r: AccessRequest) -> RequestOut:
    db = ctx.db
    kid = db.get(Kid, r.kid_id)
    dev = db.get(Device, r.device_id)
    adult = db.get(Adult, r.resolved_by_adult_id) if r.resolved_by_adult_id else None
    g = db.get(Grant, r.grant_id) if r.grant_id else None
    opts = scope_options(ctx, r.subject)
    return RequestOut(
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
        grant=grant_out(g) if g else None,
        scope_options=opts,
        default_scope=default_scope(opts, r.subject, check_source(db, r)),
    )


def list_requests_db(
    st: AppState, db: Session, status: str | None, kid_id: str | None, limit: int
) -> list[RequestOut]:
    now = st.clock.now()
    pend = db.scalars(
        select(AccessRequest).where(AccessRequest.status == "pending", AccessRequest.expires_at <= now)
    ).all()
    for r in pend:
        expire_if_due(r, now)
    if pend:
        db.commit()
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
        db.commit()
    return request_out(Ctx(st, db), r)


class ScopeIn(BaseModel):
    kind: ScopeKind
    value: str = Field(min_length=1, max_length=2000)


class ApproveIn(BaseModel):
    minutes: int = Field(ge=1, le=1440)
    scope: ScopeIn | None = Field(default=None, description="Default: `default_scope` of the request")


def _resolved(st: AppState, db: Session, r: AccessRequest, g: Grant | None) -> None:
    data: dict[str, object] = {"request_id": r.id, "status": r.status}
    if (go := device_grant_out(g)) is not None:
        data["grant"] = go.model_dump()
    ids = kid_device_ids(db, r.kid_id)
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
    body: ApproveIn,
    adult: Adult = Depends(current_adult),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> RequestOut:
    """Approve, also after expiry. Approving twice replaces the grant."""
    r = _request(db, request_id)
    if r.status == "denied":
        raise ApiError(409, "already_denied", "This request was denied.")
    ctx = Ctx(st, db)
    opts = scope_options(ctx, r.subject)
    chosen = (
        default_scope(opts, r.subject, check_source(db, r))
        if body.scope is None
        else next((o for o in opts if o.kind == body.scope.kind and o.value == body.scope.value), None)
    )
    if chosen is None:
        raise bad_request("Scope is not valid for this request.")
    now = st.clock.now()
    if r.grant_id:
        old = db.get(Grant, r.grant_id)
        if old is not None:
            db.delete(old)
    g = Grant(
        kid_id=r.kid_id,
        scope_kind=chosen.kind,
        scope_value=r.device_id if chosen.kind == "unlock" else chosen.value,
        label=chosen.label,
        starts_at=now,
        ends_at=now + timedelta(minutes=body.minutes),
        created_by_adult_id=adult.id,
        access_request_id=r.id,
    )
    db.add(g)
    db.flush()
    r.status = "approved"
    r.resolved_at = now
    r.resolved_by_adult_id = adult.id
    r.grant_id = g.id
    if chosen.kind == "unlock":
        dev = db.get(Device, r.device_id)
        if dev is not None:
            dev.unlocked_until = g.ends_at
            db.add(
                DeviceEvent(
                    id=new_id(),
                    device_id=dev.id,
                    session_id=dev.session_id or "",
                    type="unlocked",
                    at=now,
                    received_at=now,
                    data={
                        "until": fmt_ts(g.ends_at),
                        "minutes": body.minutes,
                        "access_request_id": r.id,
                    },
                )
            )
    db.commit()
    _resolved(st, db, r, g)
    if chosen.kind == "unlock":
        st.hub.publish("parents", "device", {"device_id": r.device_id, "kid_id": r.kid_id})
    rules_changed(st, db)
    return request_out(Ctx(st, db), r)


@router.post(
    "/requests/{request_id}/deny",
    response_model=RequestOut,
    tags=["requests"],
    responses={409: {"model": ErrorResponse}},
)
def deny(
    request_id: str,
    adult: Adult = Depends(current_adult),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> RequestOut:
    r = _request(db, request_id)
    if r.status == "approved":
        raise ApiError(409, "already_approved", "This request was approved. End the grant instead.")
    r.status = "denied"
    r.resolved_at = st.clock.now()
    r.resolved_by_adult_id = adult.id
    db.commit()
    _resolved(st, db, r, None)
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
    rules_changed(st, db)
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
        g.ends_at = max(now, g.starts_at)
    db.commit()
    rules_changed(st, db)
    return Response(status_code=204)
