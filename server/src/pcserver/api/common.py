"""Shared parent API models and helpers."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..clock import fmt_ts
from ..device.alerts import device_state, open_alert
from ..device.capabilities import Platform, normalize_platform
from ..errors import not_found
from ..hub import device_channel
from ..llm.context import age_on
from ..models import Alert, Device, Grant, Kid, Subject
from ..push.notify import subject_label
from ..rules.engine import RuleSet
from ..rules.service import get_settings, load_rules, tz_of
from ..state import AppState
from ..subjects import SubjectInfo, info_from_row

Action = Literal["allow", "block", "challenge", "llm"]
Decision = Literal["allow", "block", "challenge"]
Source = Literal["rule", "llm", "default", "grant"]
DeviceStatus = Literal["pairing", "online", "asleep", "off", "stopped", "silent", "unpaired", "revoked"]
ScopeKind = Literal["subject", "app", "domain", "youtube_channel", "group", "unlock", "unpair"]
UNLOCK_BUNDLE_ID = "guardian.unlock"
UNPAIR_BUNDLE_ID = "guardian.unpair"


def ts(dt: datetime | None) -> str | None:
    return fmt_ts(dt) if dt else None


# Subjects


class YouTubeInfo(BaseModel):
    page: str | None = None
    video_id: str | None = None
    channel_id: str | None = None
    channel_name: str | None = None
    channel_handle: str | None = None
    is_short: bool | None = None
    duration_seconds: int | None = None


class GroupRef(BaseModel):
    id: str
    name: str
    color: str


class SubjectOut(BaseModel):
    key: str
    kind: Literal["app", "web"]
    label: str
    bundle_id: str | None = None
    app_name: str | None = None
    process: str | None = Field(default=None, description="Terminal command that runs in the app")
    process_name: str | None = None
    url: str | None = None
    host: str | None = None
    title: str | None = None
    window_title: str | None = Field(
        default=None, description="App window title of this visit (timeline, live)"
    )
    youtube: YouTubeInfo | None = None
    groups: list[GroupRef] = []


class Ctx:
    """Per-request cache: rules and group colors for subject output."""

    def __init__(self, st: AppState, db: Session) -> None:
        self.st = st
        self.db = db
        self._rules: RuleSet | None = None
        self._colors: dict[str, str] | None = None
        self._subject_groups: dict[str, list[GroupRef]] = {}

    @property
    def rules(self) -> RuleSet:
        if self._rules is None:
            cached = self.st.cached_rules()
            if cached is None:
                version = self.st.rules_version
                cached = load_rules(self.db, public_url=self.st.config.public_url)
                self.st.store_rules(version, cached)
            self._rules = cached
        return self._rules

    @property
    def colors(self) -> dict[str, str]:
        if self._colors is None:
            from ..models import Group

            self._colors = {g.id: g.color for g in self.db.scalars(select(Group))}
        return self._colors

    def groups_of(self, info: SubjectInfo) -> list[GroupRef]:
        if info.key not in self._subject_groups:
            self._subject_groups[info.key] = [
                GroupRef(id=g.id, name=g.name, color=self.colors.get(g.id, ""))
                for g in self.rules.matching_groups(info)
            ]
        return self._subject_groups[info.key]

    def subject(self, s: Subject) -> SubjectOut:
        info = info_from_row(s)
        yt = None
        if info.meta.get("site") == "youtube":
            m = info.meta
            yt = YouTubeInfo(
                page=_str(m.get("page")),
                video_id=_str(m.get("video_id")),
                channel_id=_str(m.get("channel_id")),
                channel_name=_str(m.get("channel_name")),
                channel_handle=_str(m.get("channel_handle")),
                is_short=m.get("is_short") if isinstance(m.get("is_short"), bool) else None,
                duration_seconds=m.get("duration_seconds")
                if isinstance(m.get("duration_seconds"), int)
                else None,
            )
        return SubjectOut(
            key=s.key,
            kind=s.kind,  # type: ignore[arg-type]
            label=subject_label(s),
            bundle_id=s.bundle_id,
            app_name=s.app_name,
            process=info.process,
            process_name=info.process_name,
            url=s.url,
            host=s.host,
            title=s.title,
            youtube=yt,
            groups=self.groups_of(info),
        )


def _str(v: object) -> str | None:
    return v if isinstance(v, str) and v else None


# Kids


class FocusOut(BaseModel):
    group_ids: list[str]
    ends_at: str


class KidOut(BaseModel):
    focus: FocusOut | None = None
    id: str
    name: str
    birthdate: date | None
    age: int | None
    instructions: str
    learned_summary: str
    color: str
    created_at: str


def kid_out(st: AppState, db: Session, k: Kid) -> KidOut:
    now = st.clock.now()
    today = now.astimezone(tz_of(db)).date()
    return KidOut(
        focus=FocusOut(group_ids=k.focus_group_ids, ends_at=fmt_ts(k.focus_until))
        if k.focus_until and k.focus_until > now
        else None,
        id=k.id,
        name=k.name,
        birthdate=k.birthdate,
        age=age_on(k.birthdate, today),
        instructions=k.instructions,
        learned_summary=k.learned_summary or "",
        color=k.color,
        created_at=fmt_ts(k.created_at),
    )


def get_kid(db: Session, kid_id: str) -> Kid:
    k = db.get(Kid, kid_id)
    if k is None:
        raise not_found("Unknown kid.")
    return k


# Devices


class AlertOut(BaseModel):
    id: str
    kind: Literal["quit", "silent", "killed", "extension_missing", "unpaired"]
    opened_at: str
    closed_at: str | None


class ExtensionOut(BaseModel):
    status: Literal["ok", "missing", "unknown"]
    version: str | None


class DeviceOut(BaseModel):
    id: str
    kid_id: str
    name: str
    platform: Platform
    status: DeviceStatus
    status_since: str | None = Field(description="Start of asleep, off, stopped or silent")
    extension: ExtensionOut
    client_version: str | None
    os_version: str | None
    hardware_model: str | None
    paired_at: str | None
    last_seen_at: str | None
    pairing_expires_at: str | None
    screen: Literal["active", "locked", "asleep"] | None
    unlocked_until: str | None = Field(description="Protection is off until this time")
    open_alerts: list[AlertOut]


def alert_out(a: Alert) -> AlertOut:
    return AlertOut(id=a.id, kind=a.kind, opened_at=fmt_ts(a.opened_at), closed_at=ts(a.closed_at))  # type: ignore[arg-type]


def device_out(st: AppState, db: Session, d: Device) -> DeviceOut:
    settings = get_settings(db)
    now = st.clock.now()
    status, since = device_state(db, d, now, settings.silent_after_minutes)
    state = d.last_state or {}
    ext_state = (state.get("extension") or {}).get("status")
    if open_alert(db, d, "extension_missing") is not None:
        ext = "missing"
    elif ext_state in ("ok", "missing"):
        ext = ext_state
    else:
        ext = "unknown"
    alerts = db.scalars(
        select(Alert).where(Alert.device_id == d.id, Alert.closed_at.is_(None)).order_by(Alert.opened_at)
    ).all()
    screen = state.get("screen") if status == "online" else None
    return DeviceOut(
        id=d.id,
        kid_id=d.kid_id,
        name=d.name,
        platform=normalize_platform(d.platform),
        status=status,  # type: ignore[arg-type]
        status_since=ts(since),
        extension=ExtensionOut(status=ext, version=d.extension_version),  # type: ignore[arg-type]
        client_version=d.client_version,
        os_version=d.os_version,
        hardware_model=d.hardware_model,
        paired_at=ts(d.paired_at),
        last_seen_at=ts(d.last_seen_at),
        pairing_expires_at=ts(d.pairing_expires_at)
        if d.pairing_expires_at and d.pairing_expires_at > now
        else None,
        screen=screen if screen in ("active", "locked", "asleep") else None,
        unlocked_until=ts(d.unlocked_until) if d.unlocked_until and d.unlocked_until > now else None,
        open_alerts=[alert_out(a) for a in alerts],
    )


def kid_device_ids(db: Session, kid_id: str | None = None) -> list[str]:
    q = select(Device.id).where(Device.token_hash.is_not(None), Device.revoked_at.is_(None))
    if kid_id:
        q = q.where(Device.kid_id == kid_id)
    return list(db.scalars(q))


def publish_device(st: AppState, device_id: str, event: str, data: dict[str, Any]) -> None:
    """Deliver a server → device event (SSE today; Option B APNs hook goes here)."""
    st.hub.publish(device_channel(device_id), event, data)


def publish_devices(st: AppState, device_ids: Iterable[str], event: str, data: dict[str, Any]) -> None:
    for did in device_ids:
        publish_device(st, did, event, data)


def end_unlocks(db: Session, devices: list[Device], now: datetime) -> None:
    for device in devices:
        if device.unlocked_until and device.unlocked_until > now:
            device.unlocked_until = None
    db.execute(
        update(Grant)
        .where(
            Grant.scope_kind == "unlock",
            Grant.scope_value.in_([d.id for d in devices]),
            Grant.ends_at > now,
        )
        .values(ends_at=now)
    )


def commit_controls(st: AppState, db: Session, device_ids: list[str]) -> None:
    settings = get_settings(db)
    settings.config_version += 1
    db.commit()
    publish_devices(st, device_ids, "config_changed", {"config_version": settings.config_version})
    publish_devices(st, device_ids, "invalidate_cache", {"all": True})


def rules_changed(st: AppState, db: Session) -> None:
    """After a commit that changes rules, grants or defaults: drop caches everywhere."""
    st.invalidate_rules()
    publish_devices(st, kid_device_ids(db), "invalidate_cache", {"all": True})


# Grants


class GrantScopeOut(BaseModel):
    kind: ScopeKind
    value: str
    label: str


class GrantOut(BaseModel):
    id: str
    kid_id: str
    scope: GrantScopeOut
    starts_at: str
    ends_at: str
    access_request_id: str | None


def grant_out(g: Grant) -> GrantOut:
    return GrantOut(
        id=g.id,
        kid_id=g.kid_id,
        scope=GrantScopeOut(kind=g.scope_kind, value=g.scope_value, label=g.label),  # type: ignore[arg-type]
        starts_at=fmt_ts(g.starts_at),
        ends_at=fmt_ts(g.ends_at),
        access_request_id=g.access_request_id,
    )


def scope_options(ctx: Ctx, s: Subject) -> list[GrantScopeOut]:
    """Possible grant scopes for a subject, narrowest first."""
    info = info_from_row(s)
    if info.kind == "app" and info.bundle_id == UNLOCK_BUNDLE_ID:
        return [GrantScopeOut(kind="unlock", value=UNLOCK_BUNDLE_ID, label="Full unlock")]
    if info.kind == "app" and info.bundle_id == UNPAIR_BUNDLE_ID:
        return [GrantScopeOut(kind="unpair", value=UNPAIR_BUNDLE_ID, label="Unpair device")]
    out = [GrantScopeOut(kind="subject", value=s.key, label=subject_label(s))]
    if info.kind == "app" and info.bundle_id:
        app = GrantScopeOut(kind="app", value=info.bundle_id, label=info.app_name or info.bundle_id)
        # A terminal command: the command first; the whole terminal app is the wider scope.
        out = [out[0], app] if info.process else [app]
    else:
        if info.channel_id:
            out.append(
                GrantScopeOut(
                    kind="youtube_channel",
                    value=info.channel_id,
                    label=str(info.meta.get("channel_name") or info.channel_id),
                )
            )
        if info.host:
            # Exact host first: approving www.google.com/search must not open gemini.google.com.
            out.append(GrantScopeOut(kind="domain", value=info.host, label=info.host))
            bare = info.host.removeprefix("www.")
            if bare != info.host:
                out.append(GrantScopeOut(kind="domain", value=bare, label=bare))
    for g in ctx.groups_of(info):
        out.append(GrantScopeOut(kind="group", value=g.id, label=g.name))
    return out


def default_scope(options: list[GrantScopeOut], s: Subject, source: str | None) -> GrantScopeOut:
    """Push "Allow" actions and the approve screen both use this.

    Web: the exact host when a rule or the default action blocked the site; the page itself
    when the LLM judged the page, for videos, or when the cause is unknown.
    """
    info = info_from_row(s)
    if info.kind == "web" and not info.meta.get("video_id") and source in ("rule", "default"):
        for o in options:
            if o.kind == "domain":
                return o
    return options[0]
