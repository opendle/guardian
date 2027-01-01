"""Periodic maintenance: silent devices, request expiry, retention."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import delete, select
from starlette.concurrency import run_in_threadpool

from .api.common import publish_devices
from .db import session_scope
from .device.alerts import check_silent
from .models import (
    AccessRequest,
    Alert,
    AuthSession,
    ChallengeResponse,
    Check,
    Device,
    DeviceEvent,
    Invite,
    Kid,
    KidMessage,
    LlmAnswer,
    Segment,
    UnlockCode,
    UsageNotification,
)
from .push.notify import send
from .push.usage import USAGE_NOTIFICATION_WINDOW
from .state import AppState

log = logging.getLogger(__name__)

RETENTION = timedelta(days=400)


def expire_requests(st: AppState) -> int:
    now = st.clock.now()
    expired_kid_names: list[str] = []
    with session_scope(st.sessions) as db:
        rows = db.scalars(
            select(AccessRequest).where(AccessRequest.status == "pending", AccessRequest.expires_at <= now)
        ).all()
        out = []
        for r in rows:
            r.status = "expired"
            r.resolved_at = r.expires_at
            kid = db.get(Kid, r.kid_id)
            out.append((r.id, r.kid_id))
            expired_kid_names.append(kid.name if kid is not None else "unknown")
        db.flush()
        for rid, kid_id in out:
            device_ids = list(
                db.scalars(select(Device.id).where(Device.kid_id == kid_id, Device.token_hash.is_not(None)))
            )
            publish_devices(st, device_ids, "request_resolved", {"request_id": rid, "status": "expired"})
            st.hub.publish("parents", "request", {"request_id": rid, "kid_id": kid_id, "status": "expired"})
    for kid_name in expired_kid_names:
        st.metrics.record_access_request(kid_name, "expired")
    return len(expired_kid_names)


def retention(st: AppState) -> None:
    now = st.clock.now()
    old = now - RETENTION
    with session_scope(st.sessions) as db:
        db.execute(delete(Segment).where(Segment.ended_at < old))
        db.execute(delete(Check).where(Check.created_at < old))
        db.execute(delete(DeviceEvent).where(DeviceEvent.at < old))
        db.execute(delete(ChallengeResponse).where(ChallengeResponse.at < old))
        db.execute(
            delete(UsageNotification).where(UsageNotification.created_at <= now - USAGE_NOTIFICATION_WINDOW)
        )
        db.execute(delete(Alert).where(Alert.opened_at < old, Alert.closed_at.is_not(None)))
        db.execute(delete(LlmAnswer).where(LlmAnswer.expires_at < now))
        db.execute(delete(Invite).where(Invite.expires_at < now, Invite.used_at.is_(None)))
        db.execute(delete(AuthSession).where(AuthSession.expires_at < now))
        db.execute(delete(UnlockCode).where(UnlockCode.expires_at < old))
        db.execute(delete(KidMessage).where(KidMessage.created_at < old))
        for d in db.scalars(select(Device).where(Device.pairing_expires_at < now)):
            d.pairing_code_hash = None
            d.pairing_expires_at = None
    st.metrics.record_maintenance_retention()


def tick(st: AppState) -> None:
    with session_scope(st.sessions) as db:
        payloads = check_silent(st, db)
    for p in payloads:
        send(st, p)
    expire_requests(st)
    st.metrics.record_maintenance_tick()


async def maintenance_loop(st: AppState, every: float = 30.0) -> None:
    n = 0
    while True:
        try:
            await run_in_threadpool(tick, st)
            st.metrics.record_maintenance_tick()
        except Exception:
            st.metrics.record_maintenance_error("tick")
            log.exception("maintenance tick failed")
        if n % 2880 == 0:  # about daily
            try:
                await run_in_threadpool(retention, st)
                st.metrics.record_maintenance_retention()
            except Exception:
                st.metrics.record_maintenance_error("retention")
                log.exception("maintenance retention failed")
        n += 1
        await asyncio.sleep(every)
