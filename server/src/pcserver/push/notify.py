"""Push payloads for parents. Format: `PushPayload` (also in openapi.json components)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from ..models import AccessRequest, Alert, Device, Kid, KidMessage, Subject
from ..subjects import info_from_row

if TYPE_CHECKING:
    from ..state import AppState


class PushAction(BaseModel):
    action: str
    title: str


class PushPayload(BaseModel):
    """Web Push message data. The service worker shows `title`/`body`; a tap opens `url`.

    `actions` (not on iOS): `approve:<minutes>` → POST /api/requests/{request_id}/approve {minutes};
    `deny` → POST /api/requests/{request_id}/deny.
    """

    type: Literal["access_request", "challenge_continue", "llm_notice", "device_alert", "kid_reply", "test"]
    title: str
    body: str
    url: str
    tag: str
    kid_id: str | None = None
    request_id: str | None = None
    device_id: str | None = None
    actions: list[PushAction] = []


def subject_label(s: Subject) -> str:
    info = info_from_row(s)
    if info.kind == "app":
        return info.display_name
    title = (info.title or "").removesuffix(" - YouTube").strip()
    ch = info.meta.get("channel_name")
    if title and ch:
        return f"{title} ({ch})"
    return title or info.host or info.url or "Web page"


def access_request_payload(r: AccessRequest, kid: Kid, device: Device | None = None) -> PushPayload:
    target = (device.name.strip() if device and device.name else "") or "this device"
    if r.subject.bundle_id == "guardian.unlock":
        title = f"{kid.name} asks to unlock {target}"[:120]
    elif r.subject.bundle_id == "guardian.unpair":
        title = f"{kid.name} asks to unpair {target}"[:120]
    else:
        title = f"{kid.name} asks for {subject_label(r.subject)}"[:120]
    actions = (
        [PushAction(action="deny", title="Deny")]
        if r.subject.bundle_id == "guardian.unpair"
        else [
            PushAction(action="approve:30", title="Allow 30 min"),
            PushAction(action="deny", title="Deny"),
        ]
    )
    return PushPayload(
        type="access_request",
        title=title,
        body=r.message or "Tap to answer.",
        url=f"/requests/{r.id}",
        tag=f"request-{r.id}",
        kid_id=kid.id,
        request_id=r.id,
        actions=actions,
    )


def challenge_payload(kid: Kid, subject: Subject, reason: str | None) -> PushPayload:
    label = subject_label(subject)
    return PushPayload(
        type="challenge_continue",
        title=f"{kid.name} continued to {label}"[:120],
        body=reason or "Continued after a challenge.",
        url=f"/kids/{kid.id}",
        tag=f"challenge-{kid.id}-{subject.id}",
        kid_id=kid.id,
    )


def llm_notice_payload(
    kid: Kid, subject: Subject, parent_note: str | None, kid_reason: str | None
) -> PushPayload:
    label = subject_label(subject)
    return PushPayload(
        type="llm_notice",
        title=f"{kid.name}: allowed {label}"[:120],
        body=(parent_note or kid_reason or "Allowed by AI.")[:240],
        url=f"/kids/{kid.id}",
        tag=f"llm-allow-{kid.id}-{subject.id}",
        kid_id=kid.id,
    )


ALERT_TEXT = {
    "quit": "The app was quit. Protection is off.",
    "silent": "No contact. Protection may be off.",
    "killed": "The app was stopped without a clean exit.",
    "extension_missing": "Extension is missing or off.",
    "unpaired": "The device was unpaired.",
}


def alert_payload(alert: Alert, device: Device, kid: Kid) -> PushPayload:
    return PushPayload(
        type="device_alert",
        title=f"{kid.name}: {device.name}",
        body=ALERT_TEXT.get(alert.kind, alert.kind),
        url=f"/devices/{device.id}",
        tag=f"alert-{device.id}-{alert.kind}",
        kid_id=kid.id,
        device_id=device.id,
    )


def kid_reply_payload(msg: KidMessage, kid: Kid) -> PushPayload:
    return PushPayload(
        type="kid_reply",
        title=f"{kid.name} replied"[:120],
        body=(msg.reply_body or "")[:240],
        url=f"/kids/{kid.id}",
        tag=f"kid-reply-{msg.id}",
        kid_id=kid.id,
    )


def send(st: AppState, payload: PushPayload) -> None:
    st.push.notify(payload.model_dump(exclude_none=True))
