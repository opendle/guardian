from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import session_scope
from ..errors import ApiError
from ..models import Adult, AuthSession, Invite
from ..security import new_token, sha256
from ..state import AppState, get_db, get_state

COOKIE = "pc_session"
SESSION_DAYS = 90
INVITE_HOURS = 24


def create_session(db: Session, adult_id: str, user_agent: str, now: datetime) -> str:
    token = new_token()
    db.add(
        AuthSession(
            id_hash=sha256(token),
            adult_id=adult_id,
            created_at=now,
            expires_at=now + timedelta(days=SESSION_DAYS),
            last_seen_at=now,
            user_agent=user_agent[:400],
        )
    )
    return token


def set_cookie(st: AppState, response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=st.config.secure_cookies,
        path="/",
    )


def _adult(db: Session, request: Request, now: datetime) -> Adult:
    token = request.cookies.get(COOKIE)
    if not token:
        raise ApiError(401, "unauthorized", "Sign in first.")
    s = db.get(AuthSession, sha256(token))
    if s is None or s.expires_at <= now:
        raise ApiError(401, "unauthorized", "Sign in first.")
    if now - s.last_seen_at > timedelta(hours=1):
        s.last_seen_at = now
        s.expires_at = now + timedelta(days=SESSION_DAYS)
    adult = db.get(Adult, s.adult_id)
    if adult is None:
        raise ApiError(401, "unauthorized", "Sign in first.")
    return adult


def current_adult(
    request: Request, st: AppState = Depends(get_state), db: Session = Depends(get_db)
) -> Adult:
    adult = _adult(db, request, st.clock.now())
    db.commit()
    return adult


def detached_adult(request: Request) -> Adult:
    """For streaming routes: no DB session is held during the response."""
    st: AppState = request.app.state.pc
    with session_scope(st.sessions) as db:
        return _adult(db, request, st.clock.now())


def create_invite(
    db: Session,
    name: str,
    now: datetime,
    by: str | None = None,
    *,
    adult_id: str | None = None,
    hours: float = INVITE_HOURS,
) -> tuple[Invite, str]:
    token = new_token()
    inv = Invite(
        token_hash=sha256(token),
        name=name.strip(),
        created_by_adult_id=by,
        adult_id=adult_id,
        created_at=now,
        expires_at=now + timedelta(hours=hours),
    )
    db.add(inv)
    db.flush()
    return inv, token


def find_invite(db: Session, token: str, now: datetime) -> Invite | None:
    inv = db.scalar(select(Invite).where(Invite.token_hash == sha256(token)))
    if inv is None or inv.used_at is not None or inv.expires_at <= now:
        return None
    return inv


def invite_url(st: AppState, token: str) -> str:
    return f"{st.config.public_url}/invite/{token}"
