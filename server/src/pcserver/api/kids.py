"""Kids and devices."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth.sessions import current_adult
from ..clock import fmt_ts
from ..errors import ApiError, ErrorResponse, not_found
from ..models import Adult, Device, Kid, UnlockCode
from ..security import format_pairing_code, new_pairing_code, new_unlock_code, sha256
from ..state import AppState, get_db, get_state
from .common import (
    DeviceOut,
    KidOut,
    Platform,
    device_out,
    get_kid,
    kid_device_ids,
    kid_out,
    publish_device,
    publish_devices,
)

router = APIRouter(
    prefix="/api",
    dependencies=[Depends(current_adult)],
    responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)

PAIRING_TTL = timedelta(minutes=15)
UNLOCK_CODE_TTL = timedelta(minutes=10)


class KidIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    birthdate: date | None = None
    instructions: str = Field(default="", max_length=4000)
    color: str = Field(default="", max_length=20)


class KidPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    birthdate: date | None = None
    instructions: str | None = Field(default=None, max_length=4000)
    learned_summary: str | None = Field(default=None, max_length=4000)
    color: str | None = Field(default=None, max_length=20)


@router.get("/kids", response_model=list[KidOut], tags=["kids"])
def list_kids(st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> list[KidOut]:
    return [kid_out(st, db, k) for k in db.scalars(select(Kid).order_by(Kid.created_at))]


@router.post("/kids", response_model=KidOut, status_code=201, tags=["kids"])
def create_kid(body: KidIn, st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> KidOut:
    k = Kid(
        name=body.name.strip(),
        birthdate=body.birthdate,
        instructions=body.instructions,
        color=body.color,
        created_at=st.clock.now(),
    )
    db.add(k)
    db.commit()
    return kid_out(st, db, k)


@router.get("/kids/{kid_id}", response_model=KidOut, tags=["kids"])
def read_kid(kid_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> KidOut:
    return kid_out(st, db, get_kid(db, kid_id))


@router.patch("/kids/{kid_id}", response_model=KidOut, tags=["kids"])
def update_kid(
    kid_id: str, body: KidPatch, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> KidOut:
    k = get_kid(db, kid_id)
    fields = body.model_dump(exclude_unset=True)
    before = (k.instructions, k.learned_summary, k.birthdate)
    for f, v in fields.items():
        if f == "name" and v is not None:
            v = v.strip()
        if v is None and f != "birthdate":
            continue
        setattr(k, f, v)
    db.commit()
    if (k.instructions, k.learned_summary, k.birthdate) != before:
        # LLM inputs changed: devices drop cached decisions and check again.
        publish_devices(st, kid_device_ids(db, k.id), "invalidate_cache", {"all": True})
    return kid_out(st, db, k)


@router.delete("/kids/{kid_id}", status_code=204, response_class=Response, tags=["kids"])
def delete_kid(kid_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> Response:
    k = get_kid(db, kid_id)
    ids = [d.id for d in k.devices if d.token_hash]
    db.delete(k)
    db.commit()
    st.invalidate_rules()
    publish_devices(st, ids, "unpaired", {})
    return Response(status_code=204)


# Unlock codes


class UnlockCodeIn(BaseModel):
    minutes: int = Field(ge=5, le=24 * 60, description="How long the device stays unlocked")


class UnlockCodeOut(BaseModel):
    code: str = Field(description="6 digits, shown once")
    minutes: int
    expires_at: str = Field(description="The code is valid until then, one time")


@router.post("/kids/{kid_id}/unlock-codes", response_model=UnlockCodeOut, status_code=201, tags=["kids"])
def create_unlock_code(
    kid_id: str,
    body: UnlockCodeIn,
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
    adult: Adult = Depends(current_adult),
) -> UnlockCodeOut:
    """One-time code. Entered on a device, it turns off protection on that device for `minutes`."""
    get_kid(db, kid_id)
    now = st.clock.now()
    active = select(UnlockCode.code_hash).where(UnlockCode.used_at.is_(None), UnlockCode.expires_at > now)
    taken = set(db.scalars(active))
    code = new_unlock_code()
    while sha256(code) in taken:
        code = new_unlock_code()
    expires = now + UNLOCK_CODE_TTL
    db.add(
        UnlockCode(
            kid_id=kid_id,
            code_hash=sha256(code),
            minutes=body.minutes,
            created_by_adult_id=adult.id,
            created_at=now,
            expires_at=expires,
        )
    )
    db.commit()
    return UnlockCodeOut(code=code, minutes=body.minutes, expires_at=fmt_ts(expires))


# Devices


class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    platform: Platform = "macos"


class PairingOut(BaseModel):
    device: DeviceOut
    code: str = Field(description="Shown once, format XXXX-XXXX")
    expires_at: str


def _new_code(st: AppState, db: Session, d: Device) -> PairingOut:
    code = new_pairing_code()
    expires = st.clock.now() + PAIRING_TTL
    d.pairing_code_hash = sha256(code)
    d.pairing_expires_at = expires
    db.commit()
    return PairingOut(
        device=device_out(st, db, d), code=format_pairing_code(code), expires_at=fmt_ts(expires)
    )


@router.get("/devices", response_model=list[DeviceOut], tags=["devices"])
def list_devices(
    kid_id: str | None = None,
    include_revoked: bool = False,
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> list[DeviceOut]:
    q = select(Device).order_by(Device.created_at)
    if kid_id:
        q = q.where(Device.kid_id == kid_id)
    if not include_revoked:
        q = q.where(Device.revoked_at.is_(None))
    return [device_out(st, db, d) for d in db.scalars(q)]


@router.post("/kids/{kid_id}/devices", response_model=PairingOut, status_code=201, tags=["devices"])
def create_device(
    kid_id: str, body: DeviceIn, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> PairingOut:
    get_kid(db, kid_id)
    d = Device(
        kid_id=kid_id,
        name=body.name.strip(),
        platform=body.platform,
        created_at=st.clock.now(),
        last_state={},
    )
    db.add(d)
    db.flush()
    return _new_code(st, db, d)


def _device(db: Session, device_id: str) -> Device:
    d = db.get(Device, device_id)
    if d is None:
        raise not_found("Unknown device.")
    return d


@router.get("/devices/{device_id}", response_model=DeviceOut, tags=["devices"])
def read_device(
    device_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> DeviceOut:
    return device_out(st, db, _device(db, device_id))


@router.post("/devices/{device_id}/pairing-code", response_model=PairingOut, tags=["devices"])
def new_pairing_code_route(
    device_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> PairingOut:
    """New code for a new install or a re-pair. The old token stops working once the new code is used."""
    return _new_code(st, db, _device(db, device_id))


@router.patch("/devices/{device_id}", response_model=DeviceOut, tags=["devices"])
def rename_device(
    device_id: str, body: DeviceIn, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> DeviceOut:
    d = _device(db, device_id)
    d.name = body.name.strip()
    db.commit()
    return device_out(st, db, d)


@router.delete(
    "/devices/{device_id}",
    status_code=204,
    response_class=Response,
    tags=["devices"],
    responses={409: {"model": ErrorResponse}},
)
def revoke_device(
    device_id: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> Response:
    """Revoke a device. The app gets `unpaired` and stops enforcing. A device never paired is deleted."""
    d = _device(db, device_id)
    if d.paired_at is None:
        db.delete(d)
    elif d.revoked_at is None:
        d.revoked_at = st.clock.now()
        d.pairing_code_hash = None
        d.pairing_expires_at = None
    else:
        raise ApiError(409, "already_revoked", "This device is already removed.")
    db.commit()
    publish_device(st, device_id, "unpaired", {})
    return Response(status_code=204)
