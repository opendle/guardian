from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base, UTCDateTime


def new_id() -> str:
    return str(uuid.uuid4())


def Id() -> Mapped[str]:
    return mapped_column(String(36), primary_key=True, default=new_id)


def Ts(nullable: bool = False) -> Any:
    return mapped_column(UTCDateTime(), nullable=nullable)


# People and auth


class Adult(Base):
    __tablename__ = "adult"
    id: Mapped[str] = Id()
    name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = Ts()
    passkeys: Mapped[list[Passkey]] = relationship(back_populates="adult", cascade="all, delete-orphan")


class Passkey(Base):
    __tablename__ = "passkey"
    id: Mapped[str] = Id()
    adult_id: Mapped[str] = mapped_column(ForeignKey("adult.id", ondelete="CASCADE"), index=True)
    credential_id: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    public_key: Mapped[bytes] = mapped_column(LargeBinary)
    sign_count: Mapped[int] = mapped_column(Integer, default=0)
    transports: Mapped[list[str]] = mapped_column(JSON, default=list)
    label: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = Ts()
    last_used_at: Mapped[datetime | None] = Ts(True)
    adult: Mapped[Adult] = relationship(back_populates="passkeys")


class Invite(Base):
    __tablename__ = "invite"
    id: Mapped[str] = Id()
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    created_by_adult_id: Mapped[str | None] = mapped_column(
        ForeignKey("adult.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = Ts()
    expires_at: Mapped[datetime] = Ts()
    used_at: Mapped[datetime | None] = Ts(True)
    adult_id: Mapped[str | None] = mapped_column(ForeignKey("adult.id", ondelete="SET NULL"), nullable=True)


class AuthSession(Base):
    __tablename__ = "session"
    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    adult_id: Mapped[str] = mapped_column(ForeignKey("adult.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = Ts()
    expires_at: Mapped[datetime] = Ts()
    last_seen_at: Mapped[datetime] = Ts()
    user_agent: Mapped[str] = mapped_column(String(400), default="")


class PushSubscription(Base):
    __tablename__ = "push_subscription"
    id: Mapped[str] = Id()
    adult_id: Mapped[str] = mapped_column(ForeignKey("adult.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(200))
    user_agent: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = Ts()
    last_success_at: Mapped[datetime | None] = Ts(True)
    failure_count: Mapped[int] = mapped_column(Integer, default=0)


# Kids and devices


class Kid(Base):
    __tablename__ = "kid"
    id: Mapped[str] = Id()
    name: Mapped[str] = mapped_column(String(100))
    birthdate: Mapped[date | None] = mapped_column(Date, nullable=True)
    instructions: Mapped[str] = mapped_column(Text, default="")
    learned_summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    color: Mapped[str] = mapped_column(String(20), default="")
    created_at: Mapped[datetime] = Ts()
    focus_until: Mapped[datetime | None] = Ts(True)
    focus_group_ids: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    focus_suspended_grants: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    devices: Mapped[list[Device]] = relationship(back_populates="kid", cascade="all, delete-orphan")


class Device(Base):
    __tablename__ = "device"
    id: Mapped[str] = Id()
    kid_id: Mapped[str] = mapped_column(ForeignKey("kid.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    platform: Mapped[str] = mapped_column(String(20), default="macos")
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    pairing_code_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    pairing_expires_at: Mapped[datetime | None] = Ts(True)
    paired_at: Mapped[datetime | None] = Ts(True)
    revoked_at: Mapped[datetime | None] = Ts(True)
    client_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    os_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    hardware_model: Mapped[str | None] = mapped_column(String(60), nullable=True)
    extension_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    session_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    boot_time: Mapped[datetime | None] = Ts(True)
    last_seen_at: Mapped[datetime | None] = Ts(True)
    last_state: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    unlocked_until: Mapped[datetime | None] = Ts(True)
    created_at: Mapped[datetime] = Ts()
    kid: Mapped[Kid] = relationship(back_populates="devices")


class UnlockCode(Base):
    """One-time code that turns off protection on one device of the kid for `minutes`."""

    __tablename__ = "unlock_code"
    id: Mapped[str] = Id()
    kid_id: Mapped[str] = mapped_column(ForeignKey("kid.id", ondelete="CASCADE"), index=True)
    # Not unique: 6 digits repeat over time. Only one unused, unexpired code per hash at a time.
    code_hash: Mapped[str] = mapped_column(String(64), index=True)
    minutes: Mapped[int] = mapped_column(Integer)
    created_by_adult_id: Mapped[str | None] = mapped_column(
        ForeignKey("adult.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = Ts()
    expires_at: Mapped[datetime] = Ts()
    used_at: Mapped[datetime | None] = Ts(True)
    used_device_id: Mapped[str | None] = mapped_column(
        ForeignKey("device.id", ondelete="SET NULL"), nullable=True
    )


class DeviceEvent(Base):
    __tablename__ = "device_event"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("device.id", ondelete="CASCADE"))
    session_id: Mapped[str] = mapped_column(String(36), default="")
    type: Mapped[str] = mapped_column(String(30))
    at: Mapped[datetime] = Ts()
    received_at: Mapped[datetime] = Ts()
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    __table_args__ = (Index("ix_device_event_device_at", "device_id", "at"),)


class Alert(Base):
    __tablename__ = "alert"
    id: Mapped[str] = Id()
    device_id: Mapped[str] = mapped_column(ForeignKey("device.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(30))
    opened_at: Mapped[datetime] = Ts()
    closed_at: Mapped[datetime | None] = Ts(True)
    notified_at: Mapped[datetime | None] = Ts(True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    __table_args__ = (Index("ix_alert_device_kind", "device_id", "kind", "closed_at"),)


# Rules


class Group(Base):
    __tablename__ = "group"
    id: Mapped[str] = Id()
    name: Mapped[str] = mapped_column(String(100), unique=True)
    color: Mapped[str] = mapped_column(String(20), default="")
    seed_key: Mapped[str | None] = mapped_column(String(40), unique=True, nullable=True)
    created_at: Mapped[datetime] = Ts()
    matchers: Mapped[list[Matcher]] = relationship(
        back_populates="group", cascade="all, delete-orphan", order_by="Matcher.kind, Matcher.value"
    )
    policies: Mapped[list[Policy]] = relationship(
        back_populates="group", cascade="all, delete-orphan", order_by="Policy.created_at"
    )


class Matcher(Base):
    __tablename__ = "matcher"
    id: Mapped[str] = Id()
    group_id: Mapped[str] = mapped_column(ForeignKey("group.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    value: Mapped[str] = mapped_column(String(2000))
    label: Mapped[str | None] = mapped_column(String(300), nullable=True)
    group: Mapped[Group] = relationship(back_populates="matchers")
    __table_args__ = (UniqueConstraint("group_id", "kind", "value"),)


class IgnoredItem(Base):
    """An app, site, channel or command hidden from the "Not in any group" list."""

    __tablename__ = "ignored_item"
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    value: Mapped[str] = mapped_column(String(500), primary_key=True)
    label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    ignored_at: Mapped[datetime] = Ts()


class Policy(Base):
    __tablename__ = "policy"
    id: Mapped[str] = Id()
    group_id: Mapped[str] = mapped_column(ForeignKey("group.id", ondelete="CASCADE"), index=True)
    all_kids: Mapped[bool] = mapped_column(Boolean, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = Ts()
    group: Mapped[Group] = relationship(back_populates="policies")
    kids: Mapped[list[PolicyKid]] = relationship(cascade="all, delete-orphan")
    schedule: Mapped[list[ScheduleEntry]] = relationship(
        cascade="all, delete-orphan", order_by="ScheduleEntry.start"
    )
    limits: Mapped[list[UsageLimit]] = relationship(cascade="all, delete-orphan")


class PolicyKid(Base):
    __tablename__ = "policy_kid"
    policy_id: Mapped[str] = mapped_column(ForeignKey("policy.id", ondelete="CASCADE"), primary_key=True)
    kid_id: Mapped[str] = mapped_column(ForeignKey("kid.id", ondelete="CASCADE"), primary_key=True)


class ScheduleEntry(Base):
    __tablename__ = "schedule_entry"
    id: Mapped[str] = Id()
    policy_id: Mapped[str] = mapped_column(ForeignKey("policy.id", ondelete="CASCADE"), index=True)
    weekdays: Mapped[int] = mapped_column(Integer, default=127)
    start: Mapped[str] = mapped_column(String(5))
    end: Mapped[str] = mapped_column(String(5))
    action: Mapped[str] = mapped_column(String(10))


class UsageLimit(Base):
    __tablename__ = "usage_limit"
    id: Mapped[str] = Id()
    policy_id: Mapped[str] = mapped_column(ForeignKey("policy.id", ondelete="CASCADE"), index=True)
    period: Mapped[str] = mapped_column(String(10))
    challenge_after_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    block_after_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Grant(Base):
    __tablename__ = "grant"
    id: Mapped[str] = Id()
    kid_id: Mapped[str] = mapped_column(ForeignKey("kid.id", ondelete="CASCADE"), index=True)
    scope_kind: Mapped[str] = mapped_column(String(20))
    scope_value: Mapped[str] = mapped_column(String(2000))
    label: Mapped[str] = mapped_column(String(300), default="")
    starts_at: Mapped[datetime] = Ts()
    ends_at: Mapped[datetime] = Ts()
    created_by_adult_id: Mapped[str | None] = mapped_column(
        ForeignKey("adult.id", ondelete="SET NULL"), nullable=True
    )
    access_request_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class Settings(Base):
    __tablename__ = "settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    timezone: Mapped[str] = mapped_column(String(60), default="UTC")
    global_instructions: Mapped[str] = mapped_column(Text, default="")
    learned_summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    default_app_action: Mapped[str] = mapped_column(String(10), default="allow")
    default_web_action: Mapped[str] = mapped_column(String(10), default="allow")
    offline_default_action: Mapped[str] = mapped_column(String(10), default="challenge")
    llm_wait_seconds: Mapped[int] = mapped_column(Integer, default=8)
    cache_minutes: Mapped[int] = mapped_column(Integer, default=60, server_default="60")
    silent_after_minutes: Mapped[int] = mapped_column(Integer, default=20)
    extension_missing_seconds: Mapped[int] = mapped_column(Integer, default=20)
    idle_seconds: Mapped[int] = mapped_column(Integer, default=120)
    notify_challenge_continue: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_device_alerts: Mapped[bool] = mapped_column(Boolean, default=True)
    config_version: Mapped[int] = mapped_column(Integer, default=1)
    seeded_keys: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")


# Activity


class Subject(Base):
    __tablename__ = "subject"
    id: Mapped[str] = Id()
    key: Mapped[str] = mapped_column(String(2100), unique=True)
    kind: Mapped[str] = mapped_column(String(10))
    bundle_id: Mapped[str | None] = mapped_column(String(300), nullable=True, index=True)
    app_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    host: Mapped[str | None] = mapped_column(String(300), nullable=True, index=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    first_seen_at: Mapped[datetime] = Ts()
    last_seen_at: Mapped[datetime] = Ts()


class Segment(Base):
    __tablename__ = "segment"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("device.id", ondelete="CASCADE"))
    kid_id: Mapped[str] = mapped_column(ForeignKey("kid.id", ondelete="CASCADE"))
    subject_id: Mapped[str] = mapped_column(ForeignKey("subject.id"))
    started_at: Mapped[datetime] = Ts()
    ended_at: Mapped[datetime] = Ts()
    open: Mapped[bool] = mapped_column(Boolean, default=False)
    background: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    window_title: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    updated_at: Mapped[datetime] = Ts()
    subject: Mapped[Subject] = relationship()
    __table_args__ = (
        Index("ix_segment_kid_started", "kid_id", "started_at"),
        Index("ix_segment_kid_ended", "kid_id", "ended_at"),
    )


class Check(Base):
    __tablename__ = "check"
    id: Mapped[str] = Id()
    device_id: Mapped[str | None] = mapped_column(ForeignKey("device.id", ondelete="CASCADE"), nullable=True)
    kid_id: Mapped[str] = mapped_column(ForeignKey("kid.id", ondelete="CASCADE"))
    subject_id: Mapped[str] = mapped_column(ForeignKey("subject.id"))
    decision: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(10))
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    ttl_seconds: Mapped[int] = mapped_column(Integer)
    trace: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    llm_pending: Mapped[bool] = mapped_column(Boolean, default=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = Ts()
    subject: Mapped[Subject] = relationship()
    __table_args__ = (Index("ix_check_kid_created", "kid_id", "created_at"),)


class LlmAnswer(Base):
    __tablename__ = "llm_answer"
    id: Mapped[str] = Id()
    kid_id: Mapped[str] = mapped_column(ForeignKey("kid.id", ondelete="CASCADE"))
    subject_key: Mapped[str] = mapped_column(String(2100))
    instructions_hash: Mapped[str] = mapped_column(String(64))
    decision: Mapped[str] = mapped_column(String(20))
    kid_reason: Mapped[str] = mapped_column(Text, default="")
    parent_note: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = Ts()
    expires_at: Mapped[datetime] = Ts()
    __table_args__ = (UniqueConstraint("kid_id", "subject_key", "instructions_hash"),)


class ChallengeResponse(Base):
    __tablename__ = "challenge_response"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    check_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("device.id", ondelete="CASCADE"))
    kid_id: Mapped[str] = mapped_column(ForeignKey("kid.id", ondelete="CASCADE"))
    subject_id: Mapped[str] = mapped_column(ForeignKey("subject.id"))
    choice: Mapped[str] = mapped_column(String(10))
    at: Mapped[datetime] = Ts()
    subject: Mapped[Subject] = relationship()
    __table_args__ = (Index("ix_challenge_kid_at", "kid_id", "at"),)


class UsageNotification(Base):
    __tablename__ = "usage_notification"
    id: Mapped[str] = Id()
    kid_id: Mapped[str] = mapped_column(ForeignKey("kid.id", ondelete="CASCADE"))
    service_key: Mapped[str] = mapped_column(String(2100))
    kind: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = Ts()
    __table_args__ = (Index("ix_usage_notification_kid_created", "kid_id", "created_at"),)


class AccessRequest(Base):
    __tablename__ = "access_request"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kid_id: Mapped[str] = mapped_column(ForeignKey("kid.id", ondelete="CASCADE"), index=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("device.id", ondelete="CASCADE"))
    subject_id: Mapped[str] = mapped_column(ForeignKey("subject.id"))
    check_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    created_at: Mapped[datetime] = Ts()
    expires_at: Mapped[datetime] = Ts()
    resolved_at: Mapped[datetime | None] = Ts(True)
    resolved_by_adult_id: Mapped[str | None] = mapped_column(
        ForeignKey("adult.id", ondelete="SET NULL"), nullable=True
    )
    resolution_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    permanent_action: Mapped[str | None] = mapped_column(String(10), nullable=True)
    grant_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    subject: Mapped[Subject] = relationship()


class KidMessage(Base):
    __tablename__ = "kid_message"
    id: Mapped[str] = Id()
    kid_id: Mapped[str] = mapped_column(ForeignKey("kid.id", ondelete="CASCADE"))
    sender_adult_id: Mapped[str | None] = mapped_column(
        ForeignKey("adult.id", ondelete="SET NULL"), nullable=True
    )
    sender_name: Mapped[str] = mapped_column(String(100))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = Ts()
    expires_at: Mapped[datetime] = Ts()
    acknowledged_at: Mapped[datetime | None] = Ts(True)
    reply_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    replied_at: Mapped[datetime | None] = Ts(True)
    replied_device_id: Mapped[str | None] = mapped_column(
        ForeignKey("device.id", ondelete="SET NULL"), nullable=True
    )
    dismissed_at: Mapped[datetime | None] = Ts(True)
    __table_args__ = (Index("ix_kid_message_kid_created", "kid_id", "created_at"),)
