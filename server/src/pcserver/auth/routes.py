"""Passkey auth (WebAuthn), sessions, adults and invites."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from webauthn import (
    base64url_to_bytes,
    generate_authentication_options,
    generate_registration_options,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.exceptions import InvalidAuthenticationResponse, InvalidRegistrationResponse
from webauthn.helpers.options_to_json_dict import options_to_json_dict
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from ..clock import fmt_ts
from ..errors import ApiError, ErrorResponse, not_found
from ..models import Adult, AuthSession, Invite, Passkey, new_id
from ..security import sha256
from ..state import AppState, get_db, get_state
from .sessions import (
    COOKIE,
    create_invite,
    create_session,
    current_adult,
    find_invite,
    invite_url,
    set_cookie,
)

router = APIRouter(
    prefix="/api", tags=["auth"], responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}}
)

RP_NAME = "Guardian"
FLOW_SECONDS = 300


@dataclass
class Flow:
    kind: str  # register | login | add
    challenge: bytes
    expires: float
    invite_id: str | None = None
    adult_id: str | None = None
    name: str = ""


_flows: dict[str, Flow] = {}


def _new_flow(flow: Flow) -> str:
    now = time.monotonic()
    for k in [k for k, f in _flows.items() if f.expires < now]:
        del _flows[k]
    fid = secrets.token_urlsafe(16)
    _flows[fid] = flow
    return fid


def _take_flow(fid: str, kind: str) -> Flow:
    f = _flows.pop(fid, None)
    if f is None or f.kind != kind or f.expires < time.monotonic():
        raise ApiError(400, "flow_expired", "Try again.")
    return f


def device_label(ua: str) -> str:
    os_ = next(
        (
            n
            for k, n in (
                ("iPhone", "iPhone"),
                ("iPad", "iPad"),
                ("Android", "Android"),
                ("Mac OS", "Mac"),
                ("Windows", "Windows"),
                ("Linux", "Linux"),
            )
            if k in ua
        ),
        "Device",
    )
    br = next(
        (
            n
            for k, n in (
                ("Edg/", "Edge"),
                ("Firefox/", "Firefox"),
                ("Chrome/", "Chrome"),
                ("CriOS", "Chrome"),
                ("Safari/", "Safari"),
            )
            if k in ua
        ),
        "",
    )
    return f"{os_} {br}".strip()


# Models


class AdultOut(BaseModel):
    id: str
    name: str
    created_at: str


class PasskeyOut(BaseModel):
    id: str
    label: str
    created_at: str
    last_used_at: str | None


class MeOut(BaseModel):
    adult: AdultOut
    passkeys: list[PasskeyOut]


class InviteInfo(BaseModel):
    name: str
    expires_at: str
    allow_link_login: bool = False
    is_login: bool = False


class AuthModeOut(BaseModel):
    http_mode: bool


class OptionsOut(BaseModel):
    flow_id: str
    options: dict[str, Any] = Field(
        description="PublicKeyCredentialCreationOptions or RequestOptions JSON (base64url)"
    )


class RegisterOptionsIn(BaseModel):
    token: str


class VerifyIn(BaseModel):
    flow_id: str
    credential: dict[str, Any] = Field(description="PublicKeyCredential JSON (toJSON(), base64url)")


class InviteIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class InviteOut(BaseModel):
    url: str
    expires_at: str


def adult_out(a: Adult) -> AdultOut:
    return AdultOut(id=a.id, name=a.name, created_at=fmt_ts(a.created_at))


def passkey_out(p: Passkey) -> PasskeyOut:
    return PasskeyOut(
        id=p.id,
        label=p.label,
        created_at=fmt_ts(p.created_at),
        last_used_at=fmt_ts(p.last_used_at) if p.last_used_at else None,
    )


def me_out(db: Session, a: Adult) -> MeOut:
    keys = db.scalars(select(Passkey).where(Passkey.adult_id == a.id).order_by(Passkey.created_at)).all()
    return MeOut(adult=adult_out(a), passkeys=[passkey_out(p) for p in keys])


def _registration_options(
    st: AppState, user_id: str, name: str, exclude: list[Passkey]
) -> tuple[bytes, dict[str, Any]]:
    opts = generate_registration_options(
        rp_id=st.config.rp_id,
        rp_name=RP_NAME,
        user_id=user_id.encode(),
        user_name=name,
        user_display_name=name,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=p.credential_id) for p in exclude],
    )
    return opts.challenge, options_to_json_dict(opts)


def _store_passkey(
    st: AppState, db: Session, flow: Flow, credential: dict[str, Any], adult_id: str, ua: str
) -> None:
    try:
        v = verify_registration_response(
            credential=credential,
            expected_challenge=flow.challenge,
            expected_rp_id=st.config.rp_id,
            expected_origin=st.config.origin,
        )
    except (InvalidRegistrationResponse, ValueError, KeyError, TypeError) as e:
        raise ApiError(400, "passkey_invalid", "The passkey was not accepted.") from e
    transports = (credential.get("response") or {}).get("transports") or []
    db.add(
        Passkey(
            adult_id=adult_id,
            credential_id=v.credential_id,
            public_key=v.credential_public_key,
            sign_count=v.sign_count,
            transports=list(transports),
            label=device_label(ua),
            created_at=st.clock.now(),
        )
    )


# Invites and registration


@router.get("/auth/mode", response_model=AuthModeOut)
def auth_mode(st: AppState = Depends(get_state)) -> AuthModeOut:
    """Public: tells the sign-in screen whether the server runs over plain HTTP (no passkeys on LAN)."""
    return AuthModeOut(http_mode=not st.config.secure_cookies)


@router.get("/auth/invites/{token}", response_model=InviteInfo, responses={404: {"model": ErrorResponse}})
def get_invite(token: str, st: AppState = Depends(get_state), db: Session = Depends(get_db)) -> InviteInfo:
    inv = find_invite(db, token, st.clock.now())
    if inv is None:
        raise ApiError(404, "invite_invalid", "This link is not valid or has expired.")
    return InviteInfo(
        name=inv.name,
        expires_at=fmt_ts(inv.expires_at),
        allow_link_login=not st.config.secure_cookies,
        is_login=inv.adult_id is not None,
    )


@router.post("/auth/invites/accept", response_model=MeOut, responses={403: {"model": ErrorResponse}})
def accept_invite_http(
    body: RegisterOptionsIn,
    request: Request,
    response: Response,
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> MeOut:
    """Plain-HTTP sign-in from a one-time invite or login link (when WebAuthn cannot run over HTTP)."""
    if st.config.secure_cookies:
        raise ApiError(403, "https_required", "Use a passkey over HTTPS.")
    now = st.clock.now()
    inv = find_invite(db, body.token, now)
    if inv is None:
        raise ApiError(400, "invite_invalid", "This link is not valid or has expired.")
    if inv.adult_id is not None:
        adult = db.get(Adult, inv.adult_id)
        if adult is None:
            raise ApiError(400, "invite_invalid", "This account no longer exists.")
    else:
        adult = Adult(id=new_id(), name=inv.name, created_at=now)
        db.add(adult)
        db.flush()
        inv.adult_id = adult.id
    inv.used_at = now
    token = create_session(db, adult.id, request.headers.get("user-agent", ""), now)
    db.commit()
    set_cookie(st, response, token)
    return me_out(db, adult)


@router.post("/auth/login-link", response_model=InviteOut, status_code=201)
def create_login_link(
    adult: Adult = Depends(current_adult),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> InviteOut:
    """One-time 15-minute sign-in link for another device on a plain-HTTP server."""
    if st.config.secure_cookies:
        raise ApiError(403, "https_required", "Use a passkey over HTTPS.")
    inv, token = create_invite(db, adult.name, st.clock.now(), adult.id, adult_id=adult.id, hours=0.25)
    db.commit()
    return InviteOut(url=invite_url(st, token), expires_at=fmt_ts(inv.expires_at))


@router.post("/auth/register/options", response_model=OptionsOut, responses={404: {"model": ErrorResponse}})
def register_options(
    body: RegisterOptionsIn, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> OptionsOut:
    inv = find_invite(db, body.token, st.clock.now())
    if inv is None:
        raise ApiError(404, "invite_invalid", "This link is not valid or has expired.")
    adult_id = new_id()
    challenge, opts = _registration_options(st, adult_id, inv.name, [])
    fid = _new_flow(
        Flow(
            "register",
            challenge,
            time.monotonic() + FLOW_SECONDS,
            invite_id=inv.id,
            adult_id=adult_id,
            name=inv.name,
        )
    )
    return OptionsOut(flow_id=fid, options=opts)


@router.post("/auth/register/verify", response_model=MeOut)
def register_verify(
    body: VerifyIn,
    request: Request,
    response: Response,
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> MeOut:
    flow = _take_flow(body.flow_id, "register")
    now = st.clock.now()
    inv = db.get(Invite, flow.invite_id) if flow.invite_id else None
    if inv is None or inv.used_at is not None or inv.expires_at <= now:
        raise ApiError(404, "invite_invalid", "This link is not valid or has expired.")
    assert flow.adult_id is not None
    adult = Adult(id=flow.adult_id, name=inv.name, created_at=now)
    db.add(adult)
    db.flush()
    ua = request.headers.get("user-agent", "")
    _store_passkey(st, db, flow, body.credential, adult.id, ua)
    inv.used_at = now
    inv.adult_id = adult.id
    token = create_session(db, adult.id, ua, now)
    db.commit()
    set_cookie(st, response, token)
    return me_out(db, adult)


# Login


@router.post("/auth/login/options", response_model=OptionsOut)
def login_options(st: AppState = Depends(get_state)) -> OptionsOut:
    opts = generate_authentication_options(
        rp_id=st.config.rp_id, user_verification=UserVerificationRequirement.PREFERRED
    )
    fid = _new_flow(Flow("login", opts.challenge, time.monotonic() + FLOW_SECONDS))
    return OptionsOut(flow_id=fid, options=options_to_json_dict(opts))


@router.post("/auth/login/verify", response_model=MeOut)
def login_verify(
    body: VerifyIn,
    request: Request,
    response: Response,
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> MeOut:
    flow = _take_flow(body.flow_id, "login")
    try:
        raw = base64url_to_bytes(str(body.credential.get("rawId") or body.credential.get("id") or ""))
    except Exception as e:
        raise ApiError(400, "passkey_invalid", "Unknown passkey.") from e
    pk = db.scalar(select(Passkey).where(Passkey.credential_id == raw))
    if pk is None:
        raise ApiError(400, "passkey_unknown", "Unknown passkey.")
    try:
        v = verify_authentication_response(
            credential=body.credential,
            expected_challenge=flow.challenge,
            expected_rp_id=st.config.rp_id,
            expected_origin=st.config.origin,
            credential_public_key=pk.public_key,
            credential_current_sign_count=pk.sign_count,
        )
    except (InvalidAuthenticationResponse, ValueError, KeyError, TypeError) as e:
        raise ApiError(400, "passkey_invalid", "The passkey was not accepted.") from e
    now = st.clock.now()
    pk.sign_count = v.new_sign_count
    pk.last_used_at = now
    token = create_session(db, pk.adult_id, request.headers.get("user-agent", ""), now)
    db.commit()
    set_cookie(st, response, token)
    adult = db.get(Adult, pk.adult_id)
    assert adult is not None
    return me_out(db, adult)


@router.post("/auth/logout", status_code=204, response_class=Response)
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    token = request.cookies.get(COOKIE)
    if token:
        s = db.get(AuthSession, sha256(token))
        if s is not None:
            db.delete(s)
            db.commit()
    r = Response(status_code=204)
    r.delete_cookie(COOKIE, path="/")
    return r


@router.get("/auth/me", response_model=MeOut)
def me(adult: Adult = Depends(current_adult), db: Session = Depends(get_db)) -> MeOut:
    return me_out(db, adult)


# Passkeys of the signed-in adult


@router.post("/auth/passkeys/options", response_model=OptionsOut)
def add_passkey_options(
    adult: Adult = Depends(current_adult), st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> OptionsOut:
    keys = list(db.scalars(select(Passkey).where(Passkey.adult_id == adult.id)))
    challenge, opts = _registration_options(st, adult.id, adult.name, keys)
    fid = _new_flow(Flow("add", challenge, time.monotonic() + FLOW_SECONDS, adult_id=adult.id))
    return OptionsOut(flow_id=fid, options=opts)


@router.post("/auth/passkeys/verify", response_model=MeOut)
def add_passkey_verify(
    body: VerifyIn,
    request: Request,
    adult: Adult = Depends(current_adult),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> MeOut:
    flow = _take_flow(body.flow_id, "add")
    if flow.adult_id != adult.id:
        raise ApiError(400, "flow_expired", "Try again.")
    _store_passkey(st, db, flow, body.credential, adult.id, request.headers.get("user-agent", ""))
    db.commit()
    return me_out(db, adult)


@router.delete(
    "/auth/passkeys/{passkey_id}",
    status_code=204,
    response_class=Response,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def delete_passkey(
    passkey_id: str, adult: Adult = Depends(current_adult), db: Session = Depends(get_db)
) -> Response:
    pk = db.get(Passkey, passkey_id)
    if pk is None or pk.adult_id != adult.id:
        raise not_found()
    n = db.scalar(select(func.count()).select_from(Passkey).where(Passkey.adult_id == adult.id)) or 0
    if n <= 1:
        raise ApiError(409, "last_passkey", "You cannot remove your last passkey.")
    db.delete(pk)
    db.commit()
    return Response(status_code=204)


# Adults


@router.get("/adults", response_model=list[AdultOut], tags=["adults"])
def list_adults(_a: Adult = Depends(current_adult), db: Session = Depends(get_db)) -> list[AdultOut]:
    return [adult_out(a) for a in db.scalars(select(Adult).order_by(Adult.created_at))]


@router.post("/adults/invites", response_model=InviteOut, status_code=201, tags=["adults"])
def invite_adult(
    body: InviteIn,
    adult: Adult = Depends(current_adult),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> InviteOut:
    inv, token = create_invite(db, body.name, st.clock.now(), adult.id)
    db.commit()
    return InviteOut(url=invite_url(st, token), expires_at=fmt_ts(inv.expires_at))


@router.delete(
    "/adults/{adult_id}",
    status_code=204,
    response_class=Response,
    tags=["adults"],
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def delete_adult(
    adult_id: str, adult: Adult = Depends(current_adult), db: Session = Depends(get_db)
) -> Response:
    if adult_id == adult.id:
        raise ApiError(409, "self_delete", "You cannot remove yourself.")
    a = db.get(Adult, adult_id)
    if a is None:
        raise not_found()
    db.delete(a)
    db.commit()
    return Response(status_code=204)
