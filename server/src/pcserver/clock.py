from __future__ import annotations

from datetime import UTC, datetime, timedelta


class Clock:
    """Source of time. Tests replace it with `FrozenClock`."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class FrozenClock(Clock):
    def __init__(self, at: datetime) -> None:
        self.at = at.astimezone(UTC)

    def now(self) -> datetime:
        return self.at

    def advance(self, **kw: float) -> None:
        self.at += timedelta(**kw)

    def set(self, at: datetime) -> None:
        self.at = at.astimezone(UTC)


def parse_ts(value: str) -> datetime:
    """RFC 3339 → aware UTC datetime."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def fmt_ts(dt: datetime) -> str:
    """Aware datetime → RFC 3339 UTC with milliseconds."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"
