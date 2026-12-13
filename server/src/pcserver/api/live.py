"""Real-time page: snapshot + SSE stream for parents."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload
from starlette.concurrency import run_in_threadpool

from ..auth.sessions import current_adult, detached_adult
from ..clock import fmt_ts, parse_ts
from ..db import session_scope
from ..errors import ErrorResponse
from ..hub import PARENTS, HubEvent
from ..models import Device, Kid, Segment
from ..rules import timeutil
from ..rules.service import screen_seconds, tz_of
from ..state import AppState, get_db, get_state
from .activity import TimelineEntry, build_timeline
from .common import Ctx, DeviceOut, KidOut, SubjectOut, device_out, kid_out
from .messages import KidMessageOut, active_message, message_out
from .requests import RequestOut, list_requests_db

router = APIRouter(prefix="/api", tags=["live"], responses={401: {"model": ErrorResponse}})

CURRENT_FRESH = timedelta(seconds=90)
RECENT_WINDOW = timedelta(hours=3)
RECENT_COUNT = 12
FOLD_SLACK = timedelta(seconds=10)
DEBOUNCE_SECONDS = 1.0


class CurrentActivity(BaseModel):
    subject: SubjectOut
    device_id: str
    since: str
    seconds: int


class KidLive(BaseModel):
    kid: KidOut
    current: CurrentActivity | None = Field(description="Subject on screen now, or null")
    today_seconds: int
    devices: list[DeviceOut]
    recent: list[TimelineEntry] = Field(description="Latest timeline entries, newest first")
    message: KidMessageOut | None = Field(default=None, description="Active message to this kid, if any")


class LiveSnapshot(BaseModel):
    server_time: str
    kids: list[KidLive]
    pending_requests: list[RequestOut]


def kid_live(st: AppState, db: Session, kid: Kid) -> KidLive:
    now = st.clock.now()
    ctx = Ctx(st, db)
    current = None
    seg = db.scalar(
        select(Segment)
        .options(joinedload(Segment.subject))
        .where(
            Segment.kid_id == kid.id,
            Segment.open.is_(True),
            Segment.background.is_(False),
            Segment.ended_at > now - CURRENT_FRESH,
        )
        .order_by(Segment.ended_at.desc())
        .limit(1)
    )
    if seg is not None:
        # Merge with the previous segments of the same subject for a meaningful "since".
        since = seg.started_at
        current = CurrentActivity(
            subject=ctx.subject(seg.subject).model_copy(update={"window_title": seg.window_title}),
            device_id=seg.device_id,
            since=fmt_ts(since),
            seconds=round((min(seg.ended_at, now) - since).total_seconds()),
        )
    tz = tz_of(db)
    day_start = timeutil.period_bounds("day", now, tz)[0]
    today = screen_seconds(db, kid.id, day_start, now)
    entries = fold_events(build_timeline(st, db, kid.id, now - RECENT_WINDOW, now + timedelta(seconds=1)))[
        :RECENT_COUNT
    ]
    if current is not None:
        for e in entries:
            if (
                getattr(e, "type", "") == "activity"
                and e.open
                and e.device_id == current.device_id
                and e.subject.key == current.subject.key
            ):
                current.since = e.started_at
                current.seconds = e.seconds
                break
    devices = db.scalars(
        select(Device).where(Device.kid_id == kid.id, Device.revoked_at.is_(None)).order_by(Device.created_at)
    )
    msg = active_message(db, kid.id, now)
    return KidLive(
        kid=kid_out(st, db, kid),
        current=current,
        today_seconds=round(today),
        devices=[device_out(st, db, d) for d in devices],
        recent=entries,
        message=message_out(msg) if msg is not None else None,
    )


def fold_events(entries: list[Any]) -> list[Any]:
    """Drop decisions and challenges made during a shown visit of the same subject: its row carries the mark."""
    runs: dict[tuple[str, str], list[tuple[datetime, datetime]]] = {}
    for e in entries:
        if e.type == "activity":
            runs.setdefault((e.device_id, e.subject.key), []).append(
                (parse_ts(e.started_at), parse_ts(e.ended_at))
            )

    def folded(e: Any) -> bool:
        if e.type not in ("decision", "challenge"):
            return False
        first, last = parse_ts(e.at), parse_ts(getattr(e, "last_at", e.at))
        return any(
            a - FOLD_SLACK <= first and last <= b + FOLD_SLACK
            for a, b in runs.get((e.device_id, e.subject.key), ())
        )

    return [e for e in entries if not folded(e)]


def snapshot(st: AppState, db: Session) -> LiveSnapshot:
    kids = db.scalars(select(Kid).order_by(Kid.created_at)).all()
    return LiveSnapshot(
        server_time=fmt_ts(st.clock.now()),
        kids=[kid_live(st, db, k) for k in kids],
        pending_requests=list_requests_db(st, db, "pending", None, 50),
    )


@router.get("/live/snapshot", response_model=LiveSnapshot, dependencies=[Depends(current_adult)])
def live_snapshot(st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> LiveSnapshot:
    """Same data as the `snapshot` event of `/api/live`."""
    return snapshot(st, db)


KID_EVENTS = {"activity", "decision", "challenge", "request", "alert", "device", "message"}


@router.get(
    "/live",
    response_class=StreamingResponse,
    dependencies=[Depends(detached_adult)],
    responses={
        200: {
            "content": {"text/event-stream": {}},
            "description": (
                "SSE. `snapshot` (LiveSnapshot) at connect. `activity` (KidLive) when a kid's state changes "
                "(debounced 1 s). `decision` (LiveDecisionEvent), `alert` (LiveAlertEvent), `request` "
                "(LiveRequestEvent), `message` (LiveMessageEvent) for toasts and badges. Comment `: ping` every 25 s."
            ),
        }
    },
)
async def live(request: Request) -> StreamingResponse:
    st: AppState = request.app.state.pc
    q = st.hub.subscribe(PARENTS)

    def snap() -> str:
        with session_scope(st.sessions) as db:
            return HubEvent("snapshot", snapshot(st, db).model_dump(mode="json")).sse()

    def kid_event(kid_id: str) -> str | None:
        with session_scope(st.sessions) as db:
            kid = db.get(Kid, kid_id)
            if kid is None:
                return None
            return HubEvent("activity", kid_live(st, db, kid).model_dump(mode="json")).sse()

    async def gen() -> AsyncIterator[str]:
        try:
            yield "retry: 2000\n\n"
            yield await run_in_threadpool(snap)
            dirty: set[str] = set()
            deadline: float | None = None
            loop = asyncio.get_running_loop()
            last_send = loop.time()
            while True:
                timeout = st.sse_ping_seconds if deadline is None else max(0.0, deadline - loop.time())
                try:
                    ev = await asyncio.wait_for(q.get(), timeout)
                except TimeoutError:
                    ev = None
                if ev is not None:
                    kid_id = ev.data.get("kid_id")
                    if ev.event in ("decision", "alert", "request", "message"):
                        yield ev.sse()
                        last_send = loop.time()
                    if ev.event in KID_EVENTS and isinstance(kid_id, str):
                        dirty.add(kid_id)
                        if deadline is None:
                            deadline = loop.time() + DEBOUNCE_SECONDS
                if deadline is not None and loop.time() >= deadline:
                    for kid_id in sorted(dirty):
                        data = await run_in_threadpool(kid_event, kid_id)
                        if data:
                            yield data
                    dirty.clear()
                    deadline = None
                    last_send = loop.time()
                elif (
                    ev is None and deadline is None and loop.time() - last_send >= st.sse_ping_seconds - 0.01
                ):
                    yield ": ping\n\n"
                    last_send = loop.time()
        finally:
            st.hub.unsubscribe(PARENTS, q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# Event payload models (documented in openapi components).


class LiveDecisionEvent(BaseModel):
    check_id: str
    kid_id: str
    device_id: str | None
    subject_key: str
    label: str
    decision: str
    source: str
    reason: str | None
    parent_note: str | None
    at: str


class LiveAlertEvent(BaseModel):
    id: str
    kid_id: str
    device_id: str
    device_name: str
    kind: str
    opened_at: str
    closed_at: str | None


class LiveRequestEvent(BaseModel):
    request_id: str
    kid_id: str
    status: str


class LiveMessageEvent(BaseModel):
    message_id: str
    kid_id: str
    kid_name: str
    sender_name: str
    body: str
    status: Literal["sent", "acknowledged", "replied", "dismissed"]
    reply_body: str | None = None
    at: str
