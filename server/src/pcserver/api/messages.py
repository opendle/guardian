"""Parent-to-kid messages: one active note per kid with quick reply or acknowledgement."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..auth.sessions import current_adult
from ..clock import fmt_ts
from ..errors import ErrorResponse, bad_request, not_found
from ..hub import PARENTS
from ..models import Adult, Kid, KidMessage
from ..state import AppState, get_db, get_state
from .common import kid_device_ids, publish_devices, ts

router = APIRouter(prefix="/api", tags=["messages"], responses={401: {"model": ErrorResponse}})

MESSAGE_TTL = timedelta(hours=24)

MessageStatus = Literal["sent", "acknowledged", "replied"]


class KidMessageOut(BaseModel):
    id: str
    kid_id: str
    sender_name: str
    body: str
    status: MessageStatus
    reply_body: str | None = None
    created_at: str
    acknowledged_at: str | None = None
    replied_at: str | None = None


class SendMessageIn(BaseModel):
    kid_ids: list[str] = Field(min_length=1, max_length=50)
    body: str = Field(min_length=1, max_length=500)


def message_status(m: KidMessage) -> MessageStatus:
    if m.replied_at is not None:
        return "replied"
    if m.acknowledged_at is not None:
        return "acknowledged"
    return "sent"


def message_out(m: KidMessage) -> KidMessageOut:
    return KidMessageOut(
        id=m.id,
        kid_id=m.kid_id,
        sender_name=m.sender_name,
        body=m.body,
        status=message_status(m),
        reply_body=m.reply_body,
        created_at=fmt_ts(m.created_at),
        acknowledged_at=ts(m.acknowledged_at),
        replied_at=ts(m.replied_at),
    )


def device_message_event(m: KidMessage) -> dict[str, Any]:
    return {
        "message_id": m.id,
        "sender_name": m.sender_name,
        "body": m.body,
        "created_at": fmt_ts(m.created_at),
        "expires_at": fmt_ts(m.expires_at),
    }


def live_message_event(
    m: KidMessage,
    kid_name: str,
    status: Literal["sent", "acknowledged", "replied", "dismissed"],
    at: datetime,
) -> dict[str, Any]:
    return {
        "message_id": m.id,
        "kid_id": m.kid_id,
        "kid_name": kid_name,
        "sender_name": m.sender_name,
        "body": m.body,
        "status": status,
        "reply_body": m.reply_body,
        "at": fmt_ts(at),
    }


def active_message(db: Session, kid_id: str, now: datetime) -> KidMessage | None:
    """Latest undismissed, unexpired message for one kid (for parent UI)."""
    return db.scalar(
        select(KidMessage)
        .where(
            KidMessage.kid_id == kid_id,
            KidMessage.dismissed_at.is_(None),
            KidMessage.expires_at > now,
        )
        .order_by(KidMessage.created_at.desc())
        .limit(1)
    )


def pending_device_message(db: Session, kid_id: str, now: datetime) -> KidMessage | None:
    """Latest unanswered, unacknowledged, unexpired message for one kid (for devices)."""
    return db.scalar(
        select(KidMessage)
        .where(
            KidMessage.kid_id == kid_id,
            KidMessage.dismissed_at.is_(None),
            KidMessage.acknowledged_at.is_(None),
            KidMessage.replied_at.is_(None),
            KidMessage.expires_at > now,
        )
        .order_by(KidMessage.created_at.desc())
        .limit(1)
    )


@router.get("/messages", response_model=list[KidMessageOut], dependencies=[Depends(current_adult)])
def list_messages(st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> list[KidMessageOut]:
    now = st.clock.now()
    kids = db.scalars(select(Kid).order_by(Kid.created_at)).all()
    out: list[KidMessageOut] = []
    for k in kids:
        m = active_message(db, k.id, now)
        if m is not None:
            out.append(message_out(m))
    return out


@router.post(
    "/messages",
    status_code=201,
    response_model=list[KidMessageOut],
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def send_message(
    body: SendMessageIn,
    adult: Adult = Depends(current_adult),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> list[KidMessageOut]:
    text = body.body.strip()
    if not text:
        raise bad_request("Message cannot be empty.")
    kid_ids = list(dict.fromkeys(body.kid_ids))
    kids_by_id = {k.id: k for k in db.scalars(select(Kid).where(Kid.id.in_(kid_ids)))}
    if len(kids_by_id) != len(kid_ids):
        raise not_found("Unknown kid.")
    now = st.clock.now()
    expires = now + MESSAGE_TTL
    created: list[tuple[KidMessage, Kid]] = []
    for kid_id in kid_ids:
        kid = kids_by_id[kid_id]
        db.execute(
            update(KidMessage)
            .where(KidMessage.kid_id == kid_id, KidMessage.dismissed_at.is_(None))
            .values(dismissed_at=now)
        )
        msg = KidMessage(
            kid_id=kid.id,
            sender_adult_id=adult.id,
            sender_name=adult.name,
            body=text,
            created_at=now,
            expires_at=expires,
        )
        db.add(msg)
        created.append((msg, kid))
    db.flush()
    out = [message_out(m) for m, _ in created]
    device_map = {kid.id: kid_device_ids(db, kid.id) for _, kid in created}
    db.commit()
    for msg, kid in created:
        publish_devices(st, device_map[kid.id], "message", device_message_event(msg))
        st.hub.publish(PARENTS, "message", live_message_event(msg, kid.name, "sent", now))
    return out


@router.delete(
    "/messages/{message_id}",
    status_code=204,
    response_class=Response,
    dependencies=[Depends(current_adult)],
    responses={404: {"model": ErrorResponse}},
)
def dismiss_message(
    message_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> Response:
    m = db.get(KidMessage, message_id)
    if m is None:
        raise not_found("Unknown message.")
    if m.dismissed_at is not None:
        return Response(status_code=204)
    now = st.clock.now()
    m.dismissed_at = now
    kid = db.get(Kid, m.kid_id)
    kid_name = kid.name if kid is not None else ""
    dids = kid_device_ids(db, m.kid_id)
    db.commit()
    publish_devices(st, dids, "message_dismissed", {"message_id": m.id})
    st.hub.publish(PARENTS, "message", live_message_event(m, kid_name, "dismissed", now))
    return Response(status_code=204)
