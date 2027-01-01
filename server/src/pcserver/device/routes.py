"""Device protocol v1 (docs/device-protocol.md)."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..api.common import commit_controls, end_unlocks, kid_device_ids, publish_devices
from ..api.messages import MESSAGE_TTL, device_message_event, live_message_event, pending_device_message
from ..clock import fmt_ts, parse_ts
from ..db import insert_ignore, session_scope
from ..errors import ApiError, ErrorResponse, bad_request, not_found
from ..hub import PARENTS, HubEvent, device_channel
from ..models import (
    AccessRequest,
    ChallengeResponse,
    Check,
    Device,
    DeviceEvent,
    Grant,
    Kid,
    KidMessage,
    Segment,
    UnlockCode,
    new_id,
)
from ..push.notify import access_request_payload, challenge_payload, kid_reply_payload, send
from ..push.usage import record_usage_notification
from ..rules.check import run_check
from ..rules.service import get_settings, watched_processes
from ..security import new_token, normalize_pairing_code, sha256
from ..state import AppState, get_db, get_state
from ..subjects import SubjectIn, to_info, upsert_subject
from .alerts import apply_event, close_alert, notify_alerts
from .capabilities import Platform, device_capabilities

router = APIRouter(
    prefix="/api/device/v1",
    tags=["device"],
    responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}},
)

REQUEST_TTL = timedelta(minutes=60)


class In(BaseModel):
    model_config = ConfigDict(extra="ignore")


# Auth


def _lookup_device(db: Session, request: Request) -> Device:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise ApiError(401, "device_unknown", "Missing device token.")
    d = db.scalar(select(Device).where(Device.token_hash == sha256(auth[7:].strip())))
    if d is None:
        raise ApiError(401, "device_unknown", "Unknown device.")
    if d.revoked_at is not None:
        raise ApiError(401, "device_revoked", "This device was removed.")
    return d


def current_device(request: Request, db: Session = Depends(get_db)) -> Device:
    """Device bound to the request session `db` (sync routes)."""
    return _lookup_device(db, request)


def detached_device(request: Request) -> Device:
    """Device loaded in a short session (async and streaming routes: no session held)."""
    st: AppState = request.app.state.pc
    with session_scope(st.sessions) as db:
        return _lookup_device(db, request)


def skew(st: AppState, sent_at: str | None) -> timedelta:
    """Offset to add to client times when the client clock is off by more than 5 s."""
    if not sent_at:
        return timedelta(0)
    try:
        off = st.clock.now() - parse_ts(sent_at)
    except ValueError:
        return timedelta(0)
    return off if abs(off) > timedelta(seconds=5) else timedelta(0)


def client_ts(value: str, off: timedelta) -> datetime:
    try:
        return parse_ts(value) + off
    except ValueError as e:
        raise bad_request(f"invalid time {value!r}") from e


def subject_info(s: SubjectIn) -> Any:
    try:
        return to_info(s)
    except ValueError as e:
        raise bad_request(str(e)) from e


# Pairing


class PairIn(In):
    code: str = Field(max_length=40)
    platform: Platform = "macos"
    os_version: str | None = Field(default=None, max_length=40)
    client_version: str | None = Field(default=None, max_length=40)
    hardware_model: str | None = Field(default=None, max_length=60)


class KidRef(BaseModel):
    id: str
    name: str


class PairOut(BaseModel):
    device_id: str
    device_token: str
    device_name: str
    kid: KidRef
    server_time: str


class _RateLimiter:
    def __init__(self, limit: int, window: float) -> None:
        self.limit, self.window = limit, window
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def blocked(self, key: str) -> float:
        q = self.hits[key]
        now = time.monotonic()
        while q and q[0] < now - self.window:
            q.popleft()
        return (q[0] + self.window - now) if len(q) >= self.limit else 0.0

    def hit(self, key: str) -> None:
        self.hits[key].append(time.monotonic())


pair_limiter = _RateLimiter(10, 600)
unlock_limiter = _RateLimiter(5, 600)


@router.post(
    "/pair", response_model=PairOut, responses={404: {"model": ErrorResponse}, 429: {"model": ErrorResponse}}
)
def pair(
    body: PairIn, request: Request, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> PairOut:
    ip = request.client.host if request.client else "?"
    wait = pair_limiter.blocked(ip)
    if wait:
        st.metrics.record_rate_limited("pair")
        raise ApiError(429, "rate_limited", "Too many attempts.", {"Retry-After": str(int(wait) + 1)})
    now = st.clock.now()
    code = normalize_pairing_code(body.code)
    d = db.scalar(select(Device).where(Device.pairing_code_hash == sha256(code))) if len(code) == 8 else None
    if d is None or d.pairing_expires_at is None or d.pairing_expires_at < now:
        pair_limiter.hit(ip)
        raise ApiError(404, "code_invalid", "This code is not valid or has expired.")
    token = new_token("dt_")
    d.token_hash = sha256(token)
    d.pairing_code_hash = None
    d.pairing_expires_at = None
    d.paired_at = now
    d.revoked_at = None
    d.platform = body.platform
    d.os_version = body.os_version
    d.client_version = body.client_version
    d.hardware_model = body.hardware_model
    d.last_seen_at = now
    kid = db.get(Kid, d.kid_id)
    assert kid is not None
    db.commit()
    st.hub.publish("parents", "device", {"device_id": d.id, "kid_id": kid.id, "status": "paired"})
    return PairOut(
        device_id=d.id,
        device_token=token,
        device_name=d.name,
        kid=KidRef(id=kid.id, name=kid.name),
        server_time=fmt_ts(now),
    )


# Unlock


class UnlockIn(In):
    code: str = Field(max_length=20)
    sent_at: str | None = None


class UnlockOut(BaseModel):
    until: str
    minutes: int


@router.post(
    "/unlock",
    response_model=UnlockOut,
    responses={404: {"model": ErrorResponse}, 429: {"model": ErrorResponse}},
)
def unlock(
    body: UnlockIn,
    st: AppState = Depends(get_state),
    device: Device = Depends(current_device),
    db: Session = Depends(get_db),
) -> UnlockOut:
    wait = unlock_limiter.blocked(device.id)
    if wait:
        st.metrics.record_rate_limited("unlock")
        raise ApiError(429, "rate_limited", "Too many attempts.", {"Retry-After": str(int(wait) + 1)})
    now = st.clock.now()
    code = "".join(c for c in body.code if c.isdigit())
    u = (
        db.scalar(
            select(UnlockCode).where(
                UnlockCode.kid_id == device.kid_id,
                UnlockCode.code_hash == sha256(code),
                UnlockCode.used_at.is_(None),
                UnlockCode.expires_at > now,
            )
        )
        if len(code) == 6
        else None
    )
    # Single use, also when two devices send the same code at the same time.
    used = (
        db.execute(
            update(UnlockCode)
            .where(UnlockCode.id == u.id, UnlockCode.used_at.is_(None))
            .values(used_at=now, used_device_id=device.id)
        ).rowcount  # type: ignore[attr-defined]
        if u is not None
        else 0
    )
    if not used or u is None:
        unlock_limiter.hit(device.id)
        db.rollback()
        raise ApiError(404, "code_invalid", "This code is not valid or has expired.")
    until = now + timedelta(minutes=u.minutes)
    end_unlocks(db, [device], now)
    device.unlocked_until = until
    db.add(
        DeviceEvent(
            id=new_id(),
            device_id=device.id,
            session_id=device.session_id or "",
            type="unlocked",
            at=now,
            received_at=now,
            data={"until": fmt_ts(until), "minutes": u.minutes, "unlock_code_id": u.id},
        )
    )
    commit_controls(st, db, [device.id])
    st.hub.publish("parents", "device", {"device_id": device.id, "kid_id": device.kid_id})
    return UnlockOut(until=fmt_ts(until), minutes=u.minutes)


# Config


class DeviceRef(BaseModel):
    id: str
    name: str


class Timing(BaseModel):
    heartbeat_seconds: int = 60
    segment_flush_seconds: int = 15
    idle_seconds: int = 120
    extension_missing_seconds: int = 20
    check_timeout_seconds: int = 12
    pending_ui_delay_ms: int = 400
    max_ttl_seconds: int = 3600
    stale_cache_max_seconds: int = 86400


class WatchedProcess(BaseModel):
    name: str
    label: str


class ConfigOut(BaseModel):
    unlocked_until: str | None = None
    config_version: int
    device: DeviceRef
    kid: KidRef
    timing: Timing
    offline_default_action: Literal["allow", "block", "challenge"]
    processes: list[WatchedProcess] = Field(description="Terminal commands to look for (`process` matchers)")


@router.get("/config", response_model=ConfigOut)
def config(
    device: Device = Depends(current_device), db: Session = Depends(get_db), st: AppState = Depends(get_state)
) -> ConfigOut:
    s = get_settings(db)
    kid = db.get(Kid, device.kid_id)
    assert kid is not None
    offline = (
        s.offline_default_action
        if s.offline_default_action in ("allow", "block", "challenge")
        else "challenge"
    )
    caps = device_capabilities(device)
    return ConfigOut(
        unlocked_until=fmt_ts(device.unlocked_until)
        if device.unlocked_until and device.unlocked_until > st.clock.now()
        else None,
        config_version=s.config_version,
        device=DeviceRef(id=device.id, name=device.name),
        kid=KidRef(id=kid.id, name=kid.name),
        timing=Timing(
            max_ttl_seconds=s.cache_minutes * 60,
            idle_seconds=s.idle_seconds,
            extension_missing_seconds=s.extension_missing_seconds,
        ),
        offline_default_action=offline,  # type: ignore[arg-type]
        processes=[WatchedProcess(name=n, label=lab) for n, lab in watched_processes(db)]
        if caps.terminal_processes
        else [],
    )


# Check


class CheckIn(In):
    subject: SubjectIn
    sent_at: str | None = None


class CheckOut(BaseModel):
    check_id: str | None
    subject_key: str
    decision: Literal["allow", "block", "challenge"]
    source: Literal["rule", "llm", "default", "grant"]
    reason: str | None
    ttl_seconds: int
    llm_pending: bool
    request_id: str | None = None
    request_expires_at: str | None = None


@router.post("/check", response_model=CheckOut, response_model_exclude_unset=True)
async def check(body: CheckIn, request: Request, device: Device = Depends(detached_device)) -> CheckOut:
    st: AppState = request.app.state.pc
    info = subject_info(body.subject)
    r = await run_check(st, device.kid_id, device.id, info)
    extra: dict[str, Any] = {}
    if r.request_id is not None:
        extra["request_id"] = r.request_id
    if r.request_expires_at is not None:
        extra["request_expires_at"] = r.request_expires_at
    return CheckOut(
        check_id=r.check_id,
        subject_key=r.subject_key,
        decision=r.decision,  # type: ignore[arg-type]
        source=r.source,  # type: ignore[arg-type]
        reason=r.reason,
        ttl_seconds=r.ttl_seconds,
        llm_pending=r.llm_pending,
        **extra,
    )


# Usage


class SegmentIn(In):
    id: str = Field(min_length=1, max_length=36)
    subject: SubjectIn
    started_at: str
    ended_at: str
    open: bool = False
    background: bool = False


class UsageIn(In):
    sent_at: str | None = None
    segments: list[SegmentIn] = Field(max_length=1000)


class Accepted(BaseModel):
    accepted: int


@router.post("/usage", response_model=Accepted)
def usage(
    body: UsageIn,
    st: AppState = Depends(get_state),
    device: Device = Depends(current_device),
    db: Session = Depends(get_db),
) -> Accepted:
    now = st.clock.now()
    off = skew(st, body.sent_at)
    n = 0
    for seg in body.segments:
        info = subject_info(seg.subject)
        a, b = client_ts(seg.started_at, off), client_ts(seg.ended_at, off)
        b = min(b, now + timedelta(seconds=5))
        if b < a:
            continue
        srow = upsert_subject(db, info, b)
        values = {
            "id": seg.id,
            "device_id": device.id,
            "kid_id": device.kid_id,
            "subject_id": srow.id,
            "started_at": a,
            "ended_at": b,
            "open": seg.open,
            "background": seg.background,
            "window_title": info.window_title or None,
            "updated_at": now,
        }
        if insert_ignore(db, Segment, values, ["id"]):
            n += 1
            continue
        row = db.get(Segment, seg.id, populate_existing=True)
        if row is None or row.device_id != device.id:
            continue
        n += 1
        if not seg.open:
            # Final version wins: it may end earlier (idle starts at the last input).
            row.started_at, row.ended_at, row.open = a, b, False
        elif row.open:
            row.ended_at = max(row.ended_at, b)
            row.started_at = min(row.started_at, a)
        else:
            continue  # an open version after the final one (retry out of order)
        row.background = seg.background
        row.window_title = info.window_title or None
        row.updated_at = now
    db.commit()
    if n:
        st.metrics.record_usage_segments(n)
        st.hub.publish("parents", "activity", {"kid_id": device.kid_id, "device_id": device.id})
    return Accepted(accepted=n)


# Challenge responses


class ChallengeIn(In):
    id: str = Field(min_length=1, max_length=36)
    check_id: str | None = None
    subject: SubjectIn
    choice: Literal["continue", "go_back"]
    at: str
    sent_at: str | None = None


@router.post("/challenge-responses", status_code=204, response_class=Response)
def challenge_response(
    body: ChallengeIn,
    st: AppState = Depends(get_state),
    device: Device = Depends(current_device),
    db: Session = Depends(get_db),
) -> Response:
    now = st.clock.now()
    at = client_ts(body.at, skew(st, body.sent_at))
    subject = subject_info(body.subject)
    srow = upsert_subject(db, subject, now)
    created = insert_ignore(
        db,
        ChallengeResponse,
        {
            "id": body.id,
            "check_id": body.check_id,
            "device_id": device.id,
            "kid_id": device.kid_id,
            "subject_id": srow.id,
            "choice": body.choice,
            "at": at,
        },
        ["id"],
    )
    payload = None
    kid_name = "unknown"
    if created:
        kid = db.get(Kid, device.kid_id)
        if kid is not None:
            kid_name = kid.name
    if created and body.choice == "continue" and get_settings(db).notify_challenge_continue:
        check = db.get(Check, body.check_id) if body.check_id else None
        if check is not None and (
            check.kid_id != device.kid_id
            or check.device_id != device.id
            or check.subject_id != srow.id
            or check.decision != "challenge"
        ):
            check = None
        status = (check.trace or {}).get("llm", {}).get("status") if check else None
        if status not in {"failed", "not_configured"} and record_usage_notification(
            db, device.kid_id, subject, "challenge_continue", now
        ):
            kid = db.get(Kid, device.kid_id)
            assert kid is not None
            payload = challenge_payload(kid, srow, (check.parent_note or check.reason) if check else None)
    db.commit()
    if not created:
        return Response(status_code=204)
    st.metrics.record_challenge_response(kid_name, body.choice)
    st.hub.publish(
        "parents",
        "challenge",
        {
            "id": body.id,
            "kid_id": device.kid_id,
            "subject_key": srow.key,
            "choice": body.choice,
            "at": fmt_ts(at),
        },
    )
    if payload is not None:
        send(st, payload)
    return Response(status_code=204)


# Access requests


class AccessRequestIn(In):
    id: str = Field(min_length=1, max_length=36)
    check_id: str | None = None
    subject: SubjectIn
    message: str | None = Field(default=None, max_length=300)


class AccessRequestCreated(BaseModel):
    request_id: str
    status: Literal["pending", "approved", "denied", "expired"]
    expires_at: str


class GrantScope(BaseModel):
    kind: Literal["subject", "app", "domain", "youtube_channel", "group", "unlock", "unpair"]
    value: str
    label: str


class GrantOut(BaseModel):
    ends_at: str
    scope: GrantScope


class AccessRequestOut(BaseModel):
    request_id: str
    status: Literal["pending", "approved", "denied", "expired"]
    grant: GrantOut | None = None


def grant_out(g: Grant | None) -> GrantOut | None:
    if g is None:
        return None
    return GrantOut(
        ends_at=fmt_ts(g.ends_at),
        scope=GrantScope(kind=g.scope_kind, value=g.scope_value, label=g.label),  # type: ignore[arg-type]
    )


def request_out(db: Session, r: AccessRequest) -> AccessRequestOut:
    g = db.get(Grant, r.grant_id) if r.grant_id else None
    return AccessRequestOut(request_id=r.id, status=r.status, grant=grant_out(g))  # type: ignore[arg-type]


def expire_if_due(r: AccessRequest, now: datetime) -> bool:
    if r.status == "pending" and r.expires_at <= now:
        r.status = "expired"
        r.resolved_at = r.expires_at
        return True
    return False


@router.post("/access-requests", status_code=201, response_model=AccessRequestCreated)
def create_access_request(
    body: AccessRequestIn,
    st: AppState = Depends(get_state),
    device: Device = Depends(current_device),
    db: Session = Depends(get_db),
) -> AccessRequestCreated:
    now = st.clock.now()
    created = False
    reason = None
    if db.get(AccessRequest, body.id) is None:
        subject = subject_info(body.subject)
        srow = upsert_subject(db, subject, now)
        previous = db.scalar(
            select(Check)
            .where(
                Check.kid_id == device.kid_id,
                Check.device_id == device.id,
                Check.subject_id == srow.id,
                Check.id == body.check_id if body.check_id else Check.created_at >= now - timedelta(days=1),
            )
            .order_by(Check.created_at.desc())
            .limit(1)
        )
        if previous is not None and previous.decision == "allow":
            previous = None
        if previous:
            reason = previous.parent_note or previous.reason
        created = insert_ignore(
            db,
            AccessRequest,
            {
                "id": body.id,
                "kid_id": device.kid_id,
                "device_id": device.id,
                "subject_id": srow.id,
                "check_id": previous.id if previous else None,
                "message": (body.message or "").strip() or None,
                "status": "pending",
                "created_at": now,
                "expires_at": now + REQUEST_TTL,
            },
            ["id"],
        )
        if created and srow.bundle_id not in {"guardian.unlock", "guardian.unpair"}:
            record_usage_notification(db, device.kid_id, subject, "access_request", now)
        db.commit()
    r = db.get(AccessRequest, body.id, populate_existing=True)
    assert r is not None
    if created:
        kid = db.get(Kid, device.kid_id)
        assert kid is not None
        st.metrics.record_access_request(kid.name, "requested")
        st.hub.publish("parents", "request", {"request_id": r.id, "kid_id": kid.id, "status": "pending"})
        send(st, access_request_payload(r, kid, device, reason))
    elif r.device_id != device.id:
        raise not_found()
    else:
        if expire_if_due(r, now):
            kid = db.get(Kid, device.kid_id)
            kid_name = kid.name if kid is not None else "unknown"
            db.commit()
            st.metrics.record_access_request(kid_name, "expired")
    return AccessRequestCreated(request_id=r.id, status=r.status, expires_at=fmt_ts(r.expires_at))  # type: ignore[arg-type]


@router.get(
    "/access-requests/{request_id}",
    response_model=AccessRequestOut,
    responses={404: {"model": ErrorResponse}},
)
def get_access_request(
    request_id: str,
    st: AppState = Depends(get_state),
    device: Device = Depends(current_device),
    db: Session = Depends(get_db),
) -> AccessRequestOut:
    r = db.get(AccessRequest, request_id)
    if r is None or r.kid_id != device.kid_id:
        raise not_found("Unknown request.")
    if expire_if_due(r, st.clock.now()):
        kid = db.get(Kid, r.kid_id)
        kid_name = kid.name if kid is not None else "unknown"
        db.commit()
        st.metrics.record_access_request(kid_name, "expired")
    return request_out(db, r)


# Heartbeat


class ExtensionState(In):
    status: Literal["ok", "missing", "unknown"] = "unknown"
    version: str | None = None
    instances: int | None = None


class HeartbeatState(In):
    screen: Literal["active", "locked", "asleep"] | None = None
    idle: bool | None = None
    subject_key: str | None = None
    extension: ExtensionState | None = None
    queue_length: int | None = None


class HeartbeatIn(In):
    sent_at: str | None = None
    session_id: str | None = None
    state: HeartbeatState = Field(default_factory=HeartbeatState)


class HeartbeatOut(BaseModel):
    server_time: str
    config_version: int


@router.post("/heartbeat", response_model=HeartbeatOut)
def heartbeat(
    body: HeartbeatIn,
    st: AppState = Depends(get_state),
    device: Device = Depends(current_device),
    db: Session = Depends(get_db),
) -> HeartbeatOut:
    now = st.clock.now()
    was_silent = close_alert(db, device, "silent", now) is not None
    device.last_seen_at = now
    device.last_state = body.state.model_dump(exclude_none=True)
    if body.session_id:
        device.session_id = body.session_id
    if body.state.extension and body.state.extension.version:
        device.extension_version = body.state.extension.version
    s = get_settings(db)
    db.commit()
    st.metrics.record_heartbeat()
    if was_silent and body.state.screen != "asleep":
        st.hub.publish(
            "parents", "device", {"device_id": device.id, "kid_id": device.kid_id, "status": "online"}
        )
    return HeartbeatOut(server_time=fmt_ts(now), config_version=s.config_version)


# Events


class EventIn(In):
    id: str = Field(min_length=1, max_length=36)
    type: str = Field(max_length=30)
    at: str
    session_id: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class EventsIn(In):
    sent_at: str | None = None
    events: list[EventIn] = Field(max_length=1000)


@router.post("/events", response_model=Accepted)
def events(
    body: EventsIn,
    st: AppState = Depends(get_state),
    device: Device = Depends(current_device),
    db: Session = Depends(get_db),
) -> Accepted:
    now = st.clock.now()
    off = skew(st, body.sent_at)
    new: list[DeviceEvent] = []
    n = 0
    for e in body.events:
        n += 1
        values = {
            "id": e.id,
            "device_id": device.id,
            "session_id": e.session_id or "",
            "type": e.type,
            "at": client_ts(e.at, off),
            "received_at": now,
            "data": e.data,
        }
        if insert_ignore(db, DeviceEvent, values, ["id"]):
            ev = db.get(DeviceEvent, e.id)
            assert ev is not None
            new.append(ev)
    unlocked_until = device.unlocked_until
    alerts = []
    for ev in sorted(new, key=lambda x: x.at):
        alerts.extend(apply_event(db, device, ev))
    db.flush()
    payloads = notify_alerts(st, db, alerts)
    if unlocked_until != device.unlocked_until:
        end_unlocks(db, [device], now)
        commit_controls(st, db, [device.id])
    else:
        db.commit()
    for ev in new:
        st.metrics.record_device_event(ev.type)
    for p in payloads:
        send(st, p)
    if new:
        st.hub.publish("parents", "device", {"device_id": device.id, "kid_id": device.kid_id})
    return Accepted(accepted=n)


# Messages


class MessageRespondIn(In):
    action: Literal["ack", "reply"]
    body: str | None = Field(default=None, max_length=500)


class MessageRespondOut(BaseModel):
    message_id: str
    status: Literal["acknowledged", "replied"]


@router.post(
    "/messages/{message_id}/respond",
    response_model=MessageRespondOut,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def respond_message(
    message_id: str,
    body: MessageRespondIn,
    st: AppState = Depends(get_state),
    device: Device = Depends(current_device),
    db: Session = Depends(get_db),
) -> MessageRespondOut:
    m = db.get(KidMessage, message_id)
    if m is None or m.kid_id != device.kid_id:
        raise not_found("Unknown message.")
    now = st.clock.now()
    if body.action == "reply":
        text = (body.body or "").strip()
        if not text:
            raise bad_request("Reply cannot be empty.")
        if m.replied_at is not None or m.dismissed_at is not None:
            return MessageRespondOut(message_id=m.id, status="replied")
        m.reply_body = text
        m.replied_at = now
        m.replied_device_id = device.id
        m.expires_at = max(m.expires_at, now + MESSAGE_TTL)
        kid = db.get(Kid, device.kid_id)
        assert kid is not None
        dids = kid_device_ids(db, device.kid_id)
        db.commit()
        publish_devices(st, dids, "message_dismissed", {"message_id": m.id})
        st.hub.publish(PARENTS, "message", live_message_event(m, kid.name, "replied", now))
        send(st, kid_reply_payload(m, kid))
        return MessageRespondOut(message_id=m.id, status="replied")

    if m.replied_at is not None:
        return MessageRespondOut(message_id=m.id, status="replied")
    if m.acknowledged_at is not None or m.dismissed_at is not None:
        return MessageRespondOut(message_id=m.id, status="acknowledged")
    m.acknowledged_at = now
    kid = db.get(Kid, device.kid_id)
    assert kid is not None
    dids = kid_device_ids(db, device.kid_id)
    db.commit()
    publish_devices(st, dids, "message_dismissed", {"message_id": m.id})
    st.hub.publish(PARENTS, "message", live_message_event(m, kid.name, "acknowledged", now))
    return MessageRespondOut(message_id=m.id, status="acknowledged")


# Stream


@router.get(
    "/stream",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {"text/event-stream": {}},
            "description": "SSE: hello, invalidate_cache, config_changed, request_resolved, message, message_dismissed, unpaired",
        }
    },
)
async def stream(request: Request, device: Device = Depends(detached_device)) -> StreamingResponse:
    st: AppState = request.app.state.pc
    device_id = device.id
    kid_id = device.kid_id

    def initial() -> tuple[int, dict[str, Any] | None]:
        with session_scope(st.sessions) as db:
            cv_val = get_settings(db).config_version
            msg = pending_device_message(db, kid_id, st.clock.now())
            return cv_val, device_message_event(msg) if msg is not None else None

    cv, pending_msg = await run_in_threadpool(initial)
    ch = device_channel(device_id)
    q = st.hub.subscribe(ch)

    async def gen() -> AsyncIterator[str]:
        try:
            yield "retry: 1000\n\n"
            yield HubEvent("hello", {"config_version": cv, "server_time": fmt_ts(st.clock.now())}).sse()
            if pending_msg is not None:
                yield HubEvent("message", pending_msg).sse()
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), st.sse_ping_seconds)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield ev.sse()
                if ev.event == "unpaired":
                    return
        finally:
            st.hub.unsubscribe(ch, q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
