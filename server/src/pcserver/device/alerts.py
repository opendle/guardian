"""Device lifecycle → alerts (architecture > Device lifecycle and alerts) and device status."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import fmt_ts, parse_ts
from ..models import Alert, Device, DeviceEvent, Kid
from ..push.notify import PushPayload, alert_payload
from ..rules.service import get_settings
from .capabilities import device_capabilities

if TYPE_CHECKING:
    from ..state import AppState

LIFECYCLE = ("started", "stopping", "sleep", "wake")
# Asleep this long without contact: open a `silent` alert without push (the app may be blocked from the network).
ASLEEP_SILENT_HOURS = 24
# A `sleep` this soon after the last contact explains a `silent` alert (sleep was sent late).
SLEEP_EXPLAINS_SILENT = timedelta(minutes=5)
SILENT_REPEAT = timedelta(hours=4)


def open_alert(db: Session, device: Device, kind: str) -> Alert | None:
    return db.scalar(
        select(Alert).where(Alert.device_id == device.id, Alert.kind == kind, Alert.closed_at.is_(None))
    )


def raise_alert(
    db: Session, device: Device, kind: str, at: datetime, data: dict[str, Any] | None = None
) -> Alert | None:
    """Open an alert unless one is open. Returns the new alert."""
    if open_alert(db, device, kind) is not None:
        return None
    a = Alert(device_id=device.id, kind=kind, opened_at=at, data=data or {})
    db.add(a)
    db.flush()
    return a


def event_alert(db: Session, device: Device, kind: str, at: datetime, data: dict[str, Any]) -> Alert:
    a = Alert(device_id=device.id, kind=kind, opened_at=at, closed_at=at, data=data)
    db.add(a)
    db.flush()
    return a


def close_alert(db: Session, device: Device, kind: str, at: datetime) -> Alert | None:
    a = open_alert(db, device, kind)
    if a is not None:
        a.closed_at = max(at, a.opened_at)
    return a


def apply_event(db: Session, device: Device, ev: DeviceEvent) -> list[Alert]:
    """Update device and alerts for one new event. Returns alerts to notify (if still open later)."""
    data = ev.data or {}
    out: list[Alert] = []
    if ev.type == "started":
        prev_boot = device.boot_time
        device.session_id = ev.session_id or device.session_id
        if isinstance(data.get("client_version"), str):
            device.client_version = data["client_version"]
        if isinstance(data.get("os_version"), str):
            device.os_version = data["os_version"]
        boot = _ts(data.get("boot_time"))
        if boot is not None:
            device.boot_time = boot
        close_alert(db, device, "quit", ev.at)
        prev = data.get("previous_run") or {}
        if prev.get("clean_exit") is False:
            same_boot = (
                boot is not None and prev_boot is not None and abs((boot - prev_boot).total_seconds()) < 5
            )
            out.append(
                event_alert(
                    db,
                    device,
                    "killed",
                    ev.at,
                    {"same_boot": same_boot, "last_alive_at": prev.get("last_alive_at")},
                )
            )
    elif ev.type == "stopping":
        if data.get("reason") in ("quit", "signal"):
            a = raise_alert(db, device, "quit", ev.at, {"reason": data.get("reason")})
            if a:
                out.append(a)
    elif ev.type == "sleep":
        sleep_explains_silent(db, device, ev)
    elif ev.type == "extension_missing":
        a = raise_alert(db, device, "extension_missing", ev.at, {"since": data.get("since")})
        if a:
            out.append(a)
    elif ev.type == "extension_ok":
        close_alert(db, device, "extension_missing", ev.at)
        if isinstance(data.get("version"), str):
            device.extension_version = data["version"]
    elif ev.type == "unpair":
        device.token_hash = None
        for kind in ("quit", "silent", "extension_missing"):
            close_alert(db, device, kind, ev.at)
        out.append(event_alert(db, device, "unpaired", ev.at, {}))
    elif ev.type == "relocked" and device.unlocked_until is not None and device.unlocked_until > ev.at:
        # A queued relock from an earlier session can arrive after a new parent unlock.
        latest = db.scalar(
            select(DeviceEvent.at)
            .where(DeviceEvent.device_id == device.id, DeviceEvent.type == "unlocked")
            .order_by(DeviceEvent.at.desc())
            .limit(1)
        )
        if latest is None or ev.at >= latest:
            device.unlocked_until = None
    return out


def sleep_explains_silent(db: Session, device: Device, ev: DeviceEvent) -> None:
    """A late `sleep` (lid closed before it was sent) shows that a `silent` alert was sleep: close and mark it."""
    a = db.scalar(
        select(Alert)
        .where(
            Alert.device_id == device.id,
            Alert.kind == "silent",
            Alert.opened_at <= ev.at + timedelta(seconds=2),
            Alert.opened_at >= ev.at - SLEEP_EXPLAINS_SILENT,
        )
        .order_by(Alert.opened_at.desc())
        .limit(1)
    )
    if a is None or (a.closed_at is not None and a.closed_at < ev.at):
        return
    a.data = {**(a.data or {}), "asleep": True}
    if a.closed_at is None:
        a.closed_at = max(ev.received_at, a.opened_at)


def notify_alerts(st: AppState, db: Session, alerts: list[Alert]) -> list[PushPayload]:
    """Publish alert events. Returns push payloads: send them after the commit (push writes to the DB)."""
    out: list[PushPayload] = []
    settings = get_settings(db)
    now = st.clock.now()
    for a in alerts:
        device = db.get(Device, a.device_id)
        if device is None:
            continue
        kid = db.get(Kid, device.kid_id)
        if kid is None:
            continue
        still = a.closed_at is None or a.kind in ("killed", "unpaired")
        if not still:
            continue
        st.hub.publish(
            "parents",
            "alert",
            {
                "id": a.id,
                "kid_id": kid.id,
                "device_id": device.id,
                "device_name": device.name,
                "kind": a.kind,
                "opened_at": fmt_ts(a.opened_at),
                "closed_at": fmt_ts(a.closed_at) if a.closed_at else None,
            },
        )
        if settings.notify_device_alerts and a.notified_at is None and "asleep_since" not in a.data:
            if a.kind == "silent" and db.scalar(
                select(Alert.id)
                .where(
                    Alert.device_id == device.id,
                    Alert.kind == "silent",
                    Alert.notified_at > now - SILENT_REPEAT,
                    Alert.id != a.id,
                )
                .limit(1)
            ):
                continue
            a.notified_at = now
            out.append(alert_payload(a, device, kid))
    return out


def last_lifecycle(db: Session, device_id: str) -> DeviceEvent | None:
    return db.scalar(
        select(DeviceEvent)
        .where(DeviceEvent.device_id == device_id, DeviceEvent.type.in_(LIFECYCLE))
        .order_by(DeviceEvent.at.desc())
        .limit(1)
    )


def device_status(db: Session, d: Device, now: datetime, silent_after_minutes: int) -> str:
    """pairing | online | asleep | off | stopped | silent | unpaired | revoked"""
    return device_state(db, d, now, silent_after_minutes)[0]


def _is_asleep(ev: DeviceEvent | None, d: Device) -> bool:
    """True when the Mac is asleep, including DarkWake heartbeats sent while the display stayed asleep."""
    if (d.last_state or {}).get("screen") == "asleep":
        return True
    return (
        ev is not None
        and ev.type == "sleep"
        and (d.last_seen_at is None or ev.at >= d.last_seen_at - timedelta(seconds=2))
    )


def _is_off(ev: DeviceEvent | None, d: Device) -> bool:
    return (
        ev is not None
        and ev.type == "stopping"
        and (d.last_seen_at is None or ev.at >= d.last_seen_at - timedelta(seconds=2))
    )


def device_state(
    db: Session, d: Device, now: datetime, silent_after_minutes: int
) -> tuple[str, datetime | None]:
    """(status, since): since = start of `asleep`, `off`, `stopped` or `silent`."""
    if d.revoked_at is not None:
        return "revoked", None
    if d.token_hash is None:
        return ("pairing" if d.paired_at is None else "unpaired"), None
    quit_alert = open_alert(db, d, "quit")
    if quit_alert is not None:
        return "stopped", quit_alert.opened_at
    caps = device_capabilities(d)
    ev = last_lifecycle(db, d.id)
    seen = d.last_seen_at
    if _is_off(ev, d):
        assert ev is not None
        if caps.heartbeat_liveness and open_alert(db, d, "silent") is not None:
            return "silent", ev.at
        return "off", ev.at
    if _is_asleep(ev, d):
        since = ev.at if ev is not None and ev.type == "sleep" else seen
        if caps.heartbeat_liveness and open_alert(db, d, "silent") is not None:
            return "silent", since
        return "asleep", since
    if not caps.heartbeat_liveness:
        silent_after_minutes = min(silent_after_minutes, 5)
    if seen is not None and now - seen <= timedelta(minutes=silent_after_minutes):
        return "online", None
    if not caps.heartbeat_liveness:
        return ("asleep", seen) if d.paired_at else ("pairing", None)
    return ("silent", seen) if d.paired_at else ("pairing", None)


def check_silent(st: AppState, db: Session) -> list[PushPayload]:
    """Open `silent` alerts for paired devices without heartbeat (maintenance loop)."""
    settings = get_settings(db)
    now = st.clock.now()
    limit = now - timedelta(minutes=settings.silent_after_minutes)
    devices = db.scalars(
        select(Device).where(
            Device.token_hash.is_not(None),
            Device.revoked_at.is_(None),
            Device.last_seen_at.is_not(None),
            Device.last_seen_at < limit,
        )
    ).all()
    new: list[Alert] = []
    for d in devices:
        if not device_capabilities(d).heartbeat_liveness:
            continue
        ev = last_lifecycle(db, d.id)
        if _is_off(ev, d):
            continue
        if _is_asleep(ev, d):
            since = ev.at if ev is not None and ev.type == "sleep" else d.last_seen_at
            if (
                since is not None
                and d.last_seen_at is not None
                and now - max(since, d.last_seen_at) >= timedelta(hours=ASLEEP_SILENT_HOURS)
            ):
                a = raise_alert(
                    db,
                    d,
                    "silent",
                    now,
                    {"asleep_since": fmt_ts(since), "last_seen_at": fmt_ts(d.last_seen_at)},
                )
                if a:
                    new.append(a)
            continue
        a = raise_alert(
            db,
            d,
            "silent",
            d.last_seen_at or now,
            {"last_seen_at": fmt_ts(d.last_seen_at) if d.last_seen_at else None},
        )
        if a:
            new.append(a)
    if not new:
        return []
    db.flush()
    return notify_alerts(st, db, new)


def _ts(v: Any) -> datetime | None:
    if not isinstance(v, str):
        return None
    try:
        return parse_ts(v)
    except ValueError:
        return None
