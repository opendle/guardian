"""Web Push subscriptions and Chrome policy profile."""

from __future__ import annotations

import plistlib
import uuid

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth.sessions import current_adult
from ..db import insert_ignore
from ..errors import ErrorResponse
from ..models import Adult, PushSubscription, new_id
from ..push.notify import PushPayload
from ..state import AppState, get_db, get_state

router = APIRouter(prefix="/api", responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}})


class VapidKey(BaseModel):
    public_key: str = Field(description="applicationServerKey, base64url")


class PushKeys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=200)


class SubscriptionIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000)
    keys: PushKeys


class SubscriptionDelete(BaseModel):
    endpoint: str


@router.get("/push/key", response_model=VapidKey, tags=["push"])
def vapid_key(st: AppState = Depends(get_state)) -> VapidKey:
    return VapidKey(public_key=st.push.public_key)


@router.post("/push/subscriptions", status_code=204, response_class=Response, tags=["push"])
def subscribe(
    body: SubscriptionIn,
    request: Request,
    adult: Adult = Depends(current_adult),
    st: AppState = Depends(get_state),
    db: Session = Depends(get_db),
) -> Response:
    insert_ignore(
        db,
        PushSubscription,
        {
            "id": new_id(),
            "endpoint": body.endpoint,
            "adult_id": adult.id,
            "p256dh": body.keys.p256dh,
            "auth": body.keys.auth,
            "created_at": st.clock.now(),
            "failure_count": 0,
        },
        ["endpoint"],
    )
    sub = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    assert sub is not None
    sub.adult_id = adult.id
    sub.p256dh = body.keys.p256dh
    sub.auth = body.keys.auth
    sub.user_agent = request.headers.get("user-agent", "")[:400]
    sub.failure_count = 0
    db.commit()
    return Response(status_code=204)


@router.post(
    "/push/unsubscribe",
    status_code=204,
    response_class=Response,
    tags=["push"],
    dependencies=[Depends(current_adult)],
)
def unsubscribe(body: SubscriptionDelete, db: Session = Depends(get_db)) -> Response:
    sub = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if sub is not None:
        db.delete(sub)
        db.commit()
    return Response(status_code=204)


@router.post("/push/test", status_code=204, response_class=Response, tags=["push"])
def test_push(adult: Adult = Depends(current_adult), st: AppState = Depends(get_state)) -> Response:
    """Send a test notification to the devices of the signed-in adult."""
    st.push.notify(
        PushPayload(
            type="test",
            title="Notifications work",
            body="You will get requests and alerts here.",
            url="/",
            tag="test",
        ).model_dump(exclude_none=True),
        adult.id,
    )
    return Response(status_code=204)


CHROME_POLICIES = {
    "IncognitoModeAvailability": 1,
    "BrowserGuestModeEnabled": False,
    "BrowserAddPersonEnabled": False,
    "ExtensionDeveloperModeSettings": 0,
}


# Unlisted Chrome Web Store item. Chrome on a Mac without MDM installs by policy only store extensions.
STORE_EXTENSION_ID = "pdpmlknfdjomcnfcjofgmcblfipjiado"
WEB_STORE_UPDATE_URL = "https://clients2.google.com/service/update2/crx"


def chrome_mobileconfig(public_url: str) -> bytes:
    ns = uuid.uuid5(uuid.NAMESPACE_URL, public_url)
    payload: dict[str, object] = {
        "PayloadType": "com.google.Chrome",
        "PayloadVersion": 1,
        "PayloadIdentifier": "io.github.tubededentifrice.ParentalControl.chrome",
        "PayloadUUID": str(uuid.uuid5(ns, "chrome")).upper(),
        "PayloadDisplayName": "Google Chrome",
        "PayloadEnabled": True,
        **CHROME_POLICIES,
        "ExtensionInstallForcelist": [f"{STORE_EXTENSION_ID};{WEB_STORE_UPDATE_URL}"],
    }
    profile = {
        "PayloadType": "Configuration",
        "PayloadVersion": 1,
        "PayloadIdentifier": "io.github.tubededentifrice.ParentalControl.profile",
        "PayloadUUID": str(uuid.uuid5(ns, "profile")).upper(),
        "PayloadDisplayName": "Guardian: Chrome",
        "PayloadDescription": "Installs the Guardian extension. Turns off Incognito, Guest mode and new profiles in Google Chrome.",
        "PayloadOrganization": "Guardian",
        "PayloadScope": "System",
        "PayloadRemovalDisallowed": False,
        "PayloadContent": [payload],
    }
    return plistlib.dumps(profile)


@router.get(
    "/chrome-policy.mobileconfig",
    response_class=Response,
    tags=["settings"],
    responses={200: {"content": {"application/x-apple-aspen-config": {}}}},
)
def chrome_policy(st: AppState = Depends(get_state)) -> Response:
    """Public: the kid Mac install page links to it. It holds no secret."""
    return Response(
        chrome_mobileconfig(st.config.public_url),
        media_type="application/x-apple-aspen-config",
        headers={"Content-Disposition": 'attachment; filename="parental-control-chrome.mobileconfig"'},
    )
