"""Local-time math for schedules and usage periods. All inputs and outputs in UTC are aware."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DAY = 1440
WEEKDAY_BITS = {i: 1 << i for i in range(7)}  # Mon = bit 0 (1) … Sun = bit 6 (64)


def parse_hm(value: str) -> int:
    h, m = value.split(":")
    hh, mm = int(h), int(m)
    if not (0 <= hh <= 24 and 0 <= mm < 60) or (hh == 24 and mm != 0):
        raise ValueError(f"invalid time {value!r}")
    return hh * 60 + mm


def window(start: str, end: str) -> tuple[int, int]:
    """(start minute, duration minutes). end <= start crosses midnight; start == end is 24 h."""
    s, e = parse_hm(start), parse_hm(end)
    if s == DAY:
        s = 0
    dur = e - s if e > s else e + DAY - s
    return s, dur


def wall(day: date, minutes: int, tz: ZoneInfo) -> datetime:
    """Local wall time `day + minutes` → aware UTC."""
    d = day + timedelta(days=minutes // DAY)
    m = minutes % DAY
    return datetime.combine(d, time(m // 60, m % 60), tzinfo=tz).astimezone(UTC)


@dataclass(frozen=True)
class ActiveWindow:
    start_utc: datetime
    end_utc: datetime
    all_day: bool


def active_window(weekdays: int, start: str, end: str, now: datetime, tz: ZoneInfo) -> ActiveWindow | None:
    local = now.astimezone(tz)
    today = local.date()
    s, dur = window(start, end)
    for day in (today, today - timedelta(days=1)):
        if not weekdays & WEEKDAY_BITS[day.weekday()]:
            continue
        a, b = wall(day, s, tz), wall(day, s + dur, tz)
        if a <= now < b:
            return ActiveWindow(a, b, all_day=(s == 0 and dur == DAY))
    return None


def next_boundary(weekdays: int, start: str, end: str, now: datetime, tz: ZoneInfo) -> datetime | None:
    """First window start or end strictly after `now` (searches the next 8 days)."""
    today = now.astimezone(tz).date()
    s, dur = window(start, end)
    best: datetime | None = None
    for off in range(-1, 9):
        day = today + timedelta(days=off)
        if not weekdays & WEEKDAY_BITS[day.weekday()]:
            continue
        for t in (wall(day, s, tz), wall(day, s + dur, tz)):
            if t > now and (best is None or t < best):
                best = t
    return best


def period_bounds(period: str, now: datetime, tz: ZoneInfo) -> tuple[datetime, datetime]:
    d = now.astimezone(tz).date()
    if period == "day":
        a, b = d, d + timedelta(days=1)
    elif period == "week":
        a = d - timedelta(days=d.weekday())
        b = a + timedelta(days=7)
    elif period == "month":
        a = d.replace(day=1)
        b = (a + timedelta(days=32)).replace(day=1)
    else:
        raise ValueError(period)
    return wall(a, 0, tz), wall(b, 0, tz)


def next_local_midnight(now: datetime, tz: ZoneInfo) -> datetime:
    return period_bounds("day", now, tz)[1]


def local_hm(dt: datetime, tz: ZoneInfo) -> str:
    return dt.astimezone(tz).strftime("%H:%M")
