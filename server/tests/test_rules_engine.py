from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from pcserver.rules import timeutil
from pcserver.rules.engine import (
    GrantSpec,
    GroupSpec,
    LimitSpec,
    MatcherSpec,
    PolicySpec,
    RuleSet,
    ScheduleSpec,
    evaluate,
)
from pcserver.rules.matching import matches, normalize_value
from pcserver.subjects import SubjectIn, SubjectInfo, to_info

KID = "kid-a"
OTHER = "kid-b"
ALL = 127
MON_FRI = 0b0011111
MON = 1
SUN = 64

PARIS = "Europe/Paris"


def app(bundle: str, name: str = "", *, is_browser: bool = False) -> SubjectInfo:
    return to_info(SubjectIn(kind="app", bundle_id=bundle, app_name=name or bundle, is_browser=is_browser))


def term(bundle: str, process: str, name: str = "") -> SubjectInfo:
    return to_info(
        SubjectIn(kind="app", bundle_id=bundle, app_name=bundle, process=process, process_name=name or None)
    )


def web(url: str, **meta: object) -> SubjectInfo:
    return to_info(SubjectIn(kind="web", url=url, title="t", meta=dict(meta)))


def local(s: str, tz: str = "UTC") -> datetime:
    """'2026-12-07 20:30' local → aware UTC. 2026-12-07 is a Monday."""
    return datetime.fromisoformat(s).replace(tzinfo=ZoneInfo(tz)).astimezone(UTC)


def sched(start: str, end: str, action: str, weekdays: int = ALL, id: str = "e") -> ScheduleSpec:
    return ScheduleSpec(id, weekdays, start, end, action)


def group(
    name: str,
    matchers: list[tuple[str, str]],
    schedule: list[ScheduleSpec] | None = None,
    limits: list[LimitSpec] | None = None,
    kids: list[str] | None = None,
    enabled: bool = True,
) -> GroupSpec:
    pol = PolicySpec(
        id=f"p-{name}",
        all_kids=kids is None,
        kid_ids=frozenset(kids or []),
        enabled=enabled,
        schedule=tuple(schedule or []),
        limits=tuple(limits or []),
    )
    return GroupSpec(
        id=f"g-{name}",
        name=name,
        matchers=tuple(MatcherSpec(k, v) for k, v in matchers),
        policies=(pol,) if (schedule or limits) else (),
    )


def usage_fn(table: dict[tuple[str, str], float]):
    def fn(g: GroupSpec, period: str, _a: datetime, _now: datetime) -> float:
        return table.get((g.name, period), 0.0) * 60

    return fn


GAMES = [("app", "com.mojang.minecraft"), ("domain", "poki.com")]
YOUTUBE = [("domain", "youtube.com"), ("domain", "youtu.be")]
AI = [("app", "com.openai.*"), ("domain", "chatgpt.com")]
BROWSERS = [("app", "com.apple.Safari")]


@dataclass
class Case:
    name: str
    groups: list[GroupSpec]
    subject: SubjectInfo
    now: datetime
    decision: str | None  # None: LLM needed and no answer given
    source: str = ""
    reason: str | None = "*"  # "*" = do not check
    ttl: int | None = None
    usage: dict[tuple[str, str], float] = field(default_factory=dict)
    llm: tuple[str, str] | None = None
    tz: str = "UTC"
    defaults: tuple[str, str] = ("allow", "allow")
    grants: list[GrantSpec] = field(default_factory=list)
    kid: str = KID


MON_2030 = "2026-12-07 20:30"

CASES = [
    Case(
        "no group, app default allow",
        [],
        app("com.apple.TextEdit"),
        local(MON_2030),
        "allow",
        "default",
        None,
        3600,
    ),
    Case(
        "no group, web default llm needs llm",
        [],
        web("https://example.com/"),
        local(MON_2030),
        None,
        defaults=("allow", "llm"),
    ),
    Case(
        "no group, web default llm answered",
        [],
        web("https://example.com/"),
        local(MON_2030),
        "challenge",
        "llm",
        "Hmm",
        defaults=("allow", "llm"),
        llm=("challenge", "Hmm"),
    ),
    Case(
        "default block",
        [],
        app("x.y"),
        local(MON_2030),
        "block",
        "default",
        None,
        defaults=("block", "allow"),
    ),
    Case(
        "all-day block",
        [group("Other browsers", BROWSERS, [sched("00:00", "00:00", "block")])],
        app("com.apple.Safari"),
        local(MON_2030),
        "block",
        "rule",
        "Other browsers: blocked.",
        3600,
    ),
    Case(
        "evening block inside window",
        [group("Games", GAMES, [sched("20:00", "24:00", "block", MON_FRI)])],
        app("com.mojang.minecraft"),
        local(MON_2030),
        "block",
        "rule",
        "Games: blocked until 00:00.",
        3600,
    ),
    Case(
        "evening block TTL before window",
        [group("Games", GAMES, [sched("20:00", "24:00", "block", MON_FRI)])],
        app("com.mojang.minecraft"),
        local("2026-12-07 19:50"),
        "allow",
        "default",
        None,
        600,
    ),
    Case(
        "evening block at exact start",
        [group("Games", GAMES, [sched("20:00", "24:00", "block", MON_FRI)])],
        app("com.mojang.minecraft"),
        local("2026-12-07 20:00"),
        "block",
        "rule",
    ),
    Case(
        "evening block end is exclusive (midnight)",
        [group("Games", GAMES, [sched("20:00", "24:00", "block", MON_FRI)])],
        app("com.mojang.minecraft"),
        local("2026-12-08 00:00"),
        "allow",
        "default",
    ),
    Case(
        "TTL lowers just before midnight end",
        [group("Games", GAMES, [sched("20:00", "24:00", "block", MON_FRI)])],
        app("com.mojang.minecraft"),
        local("2026-12-07 23:58:30"),
        "block",
        "rule",
        ttl=90,
    ),
    Case(
        "weekday not selected",
        [group("Games", GAMES, [sched("20:00", "24:00", "block", MON_FRI)])],
        app("com.mojang.minecraft"),
        local("2026-12-12 21:00"),  # Saturday
        "allow",
        "default",
    ),
    Case(
        "cross-midnight window, next morning",
        [group("Games", GAMES, [sched("22:00", "07:00", "block", MON)])],
        app("com.mojang.minecraft"),
        local("2026-12-08 03:00"),  # Tuesday 03:00, window started Monday
        "block",
        "rule",
        "Games: blocked until 07:00.",
    ),
    Case(
        "cross-midnight window, weekday of start only",
        [group("Games", GAMES, [sched("22:00", "07:00", "block", MON)])],
        app("com.mojang.minecraft"),
        local("2026-12-07 03:00"),  # Monday 03:00 needs Sunday's window
        "allow",
        "default",
    ),
    Case(
        "cross-midnight window, Sunday into Monday",
        [group("Games", GAMES, [sched("22:00", "07:00", "block", SUN)])],
        app("com.mojang.minecraft"),
        local("2026-12-07 06:59"),
        "block",
        "rule",
        ttl=60,
    ),
    Case(
        "timezone: Paris evening is UTC afternoon",
        [group("Games", GAMES, [sched("20:00", "22:00", "block")])],
        app("com.mojang.minecraft"),
        local("2026-12-07 20:30", PARIS),
        "block",
        "rule",
        "Games: blocked until 22:00.",
        tz=PARIS,
    ),
    Case(
        "timezone: same instant outside window in UTC rules",
        [group("Games", GAMES, [sched("20:00", "22:00", "block")])],
        app("com.mojang.minecraft"),
        local("2026-12-07 20:30", PARIS),
        "allow",
        "default",
    ),
    Case(
        "challenge schedule",
        [group("Games", GAMES, [sched("17:00", "19:00", "challenge")])],
        web("https://poki.com/en/g/x"),
        local("2026-12-07 18:00"),
        "challenge",
        "rule",
        "Your schedule asks you to pause before you use Games.",
    ),
    Case(
        "allow schedule only",
        [group("Edu", [("domain", "khanacademy.org")], [sched("00:00", "00:00", "allow")])],
        web("https://www.khanacademy.org/math"),
        local(MON_2030),
        "allow",
        "rule",
        None,
    ),
    Case(
        "overlap: block wins over allow",
        [
            group("Edu", [("domain", "youtube.com")], [sched("00:00", "00:00", "allow")]),
            group("Night", [("domain", "youtube.com")], [sched("20:00", "23:00", "block")]),
        ],
        web("https://www.youtube.com/"),
        local(MON_2030),
        "block",
        "rule",
        "Night: blocked until 23:00.",
    ),
    Case(
        "overlap: challenge wins over allow",
        [
            group("A", YOUTUBE, [sched("00:00", "00:00", "allow")]),
            group("B", YOUTUBE, [sched("00:00", "00:00", "challenge")]),
        ],
        web("https://youtu.be/x"),
        local(MON_2030),
        "challenge",
        "rule",
    ),
    Case(
        "llm + block: block, no llm",
        [
            group("YouTube", YOUTUBE, [sched("00:00", "00:00", "llm")]),
            group("Night", YOUTUBE, [sched("20:00", "23:00", "block")]),
        ],
        web("https://www.youtube.com/watch?v=1"),
        local(MON_2030),
        "block",
        "rule",
    ),
    Case(
        "llm alone needs llm",
        [group("YouTube", YOUTUBE, [sched("00:00", "00:00", "llm")])],
        web("https://www.youtube.com/watch?v=1"),
        local(MON_2030),
        None,
    ),
    Case(
        "llm allow, source llm",
        [group("YouTube", YOUTUBE, [sched("00:00", "00:00", "llm")])],
        web("https://www.youtube.com/watch?v=1"),
        local(MON_2030),
        "allow",
        "llm",
        "Science!",
        llm=("allow", "Science!"),
    ),
    Case(
        "llm allow + rule challenge: rule wins",
        [
            group("YouTube", YOUTUBE, [sched("00:00", "00:00", "llm")]),
            group("Evening", YOUTUBE, [sched("20:00", "23:00", "challenge")]),
        ],
        web("https://www.youtube.com/watch?v=1"),
        local(MON_2030),
        "challenge",
        "rule",
        "Your schedule asks you to pause before you use Evening.",
        llm=("allow", "Science!"),
    ),
    Case(
        "llm block + rule challenge: llm wins",
        [
            group("YouTube", YOUTUBE, [sched("00:00", "00:00", "llm")]),
            group("Evening", YOUTUBE, [sched("20:00", "23:00", "challenge")]),
        ],
        web("https://www.youtube.com/watch?v=1"),
        local(MON_2030),
        "block",
        "llm",
        "Too much",
        llm=("block", "Too much"),
    ),
    Case(
        "limit under challenge threshold",
        [group("AI chat", AI, limits=[LimitSpec("l", "day", 30, 60)])],
        app("com.openai.chat"),
        local(MON_2030),
        "allow",
        "default",
        None,
        1200,
        usage={("AI chat", "day"): 10},
    ),
    Case(
        "limit: TTL to challenge threshold",
        [group("AI chat", AI, limits=[LimitSpec("l", "day", 30, 60)])],
        app("com.openai.chat"),
        local(MON_2030),
        "allow",
        "default",
        ttl=300,
        usage={("AI chat", "day"): 25},
    ),
    Case(
        "limit: challenge after threshold",
        [group("AI chat", AI, limits=[LimitSpec("l", "day", 30, 60)])],
        app("com.openai.chat"),
        local(MON_2030),
        "challenge",
        "rule",
        "You used AI chat for 45 minutes today.",
        900,
        usage={("AI chat", "day"): 45},
    ),
    Case(
        "limit: TTL to block threshold",
        [group("AI chat", AI, limits=[LimitSpec("l", "day", 30, 60)])],
        app("com.openai.chat"),
        local(MON_2030),
        "challenge",
        "rule",
        ttl=120,
        usage={("AI chat", "day"): 58},
    ),
    Case(
        "limit: block",
        [group("AI chat", AI, limits=[LimitSpec("l", "day", 30, 60)])],
        web("https://chatgpt.com/c/1"),
        local(MON_2030),
        "block",
        "rule",
        "Daily limit for AI chat reached.",
        usage={("AI chat", "day"): 75},
    ),
    Case(
        "limit: block TTL lowers to midnight reset",
        [group("AI chat", AI, limits=[LimitSpec("l", "day", None, 60)])],
        app("com.openai.chat"),
        local("2026-12-07 23:57"),
        "block",
        "rule",
        ttl=180,
        usage={("AI chat", "day"): 75},
    ),
    Case(
        "limit: block limits LLM",
        [
            group("YouTube", YOUTUBE, [sched("00:00", "00:00", "llm")], [LimitSpec("l", "week", None, 300)]),
        ],
        web("https://www.youtube.com/watch?v=1"),
        local(MON_2030),
        "block",
        "rule",
        "Weekly limit for YouTube reached.",
        usage={("YouTube", "week"): 301},
    ),
    Case(
        "limit: only challenge set, hours format",
        [group("AI chat", AI, limits=[LimitSpec("l", "month", 600, None)])],
        app("com.openai.chat"),
        local(MON_2030),
        "challenge",
        "rule",
        "You used AI chat for 10 h 05 min this month.",
        usage={("AI chat", "month"): 605},
    ),
    Case(
        "policy for other kid ignored",
        [group("Games", GAMES, [sched("00:00", "00:00", "block")], kids=[OTHER])],
        app("com.mojang.minecraft"),
        local(MON_2030),
        "allow",
        "default",
    ),
    Case(
        "policy for this kid applies",
        [group("Games", GAMES, [sched("00:00", "00:00", "block")], kids=[KID])],
        app("com.mojang.minecraft"),
        local(MON_2030),
        "block",
        "rule",
    ),
    Case(
        "disabled policy ignored",
        [group("Games", GAMES, [sched("00:00", "00:00", "block")], enabled=False)],
        app("com.mojang.minecraft"),
        local(MON_2030),
        "allow",
        "default",
        ttl=3600,
    ),
    Case(
        "subject grant beats block",
        [group("Other browsers", BROWSERS, [sched("00:00", "00:00", "block")])],
        app("com.apple.Safari"),
        local(MON_2030),
        "allow",
        "grant",
        None,
        600,
        grants=[
            GrantSpec(
                "gr",
                "app",
                "com.apple.safari",
                "Safari",
                local("2026-12-07 20:00"),
                local("2026-12-07 20:40"),
            )
        ],
    ),
    Case(
        "expired grant ignored",
        [group("Other browsers", BROWSERS, [sched("00:00", "00:00", "block")])],
        app("com.apple.Safari"),
        local(MON_2030),
        "block",
        "rule",
        grants=[
            GrantSpec(
                "gr", "app", "com.apple.Safari", "", local("2026-12-07 19:00"), local("2026-12-07 20:30")
            )
        ],
    ),
    Case(
        "group grant",
        [group("Games", GAMES, [sched("00:00", "00:00", "block")])],
        web("https://poki.com/x"),
        local(MON_2030),
        "allow",
        "grant",
        grants=[
            GrantSpec("gr", "group", "g-Games", "", local("2026-12-07 20:00"), local("2026-12-07 22:00"))
        ],
    ),
    Case(
        "domain grant covers subdomain",
        [group("Games", GAMES, [sched("00:00", "00:00", "block")])],
        web("https://en.poki.com/x"),
        local(MON_2030),
        "allow",
        "grant",
        grants=[
            GrantSpec("gr", "domain", "poki.com", "", local("2026-12-07 20:00"), local("2026-12-07 22:00"))
        ],
    ),
    Case(
        "channel grant does not cover other channel",
        [group("YouTube", YOUTUBE, [sched("00:00", "00:00", "block")])],
        web("https://www.youtube.com/watch?v=1", channel_id="UCother"),
        local(MON_2030),
        "block",
        "rule",
        grants=[
            GrantSpec(
                "gr", "youtube_channel", "UCrober", "", local("2026-12-07 20:00"), local("2026-12-07 22:00")
            )
        ],
    ),
    Case(
        "TTL floor 5 s",
        [group("Games", GAMES, [sched("20:31", "21:00", "block")])],
        app("com.mojang.minecraft"),
        local("2026-12-07 20:30:58"),
        "allow",
        "default",
        ttl=5,
    ),
    Case(
        "youtube channel matcher",
        [group("Good channels", [("youtube_channel", "UCrober")], [sched("00:00", "00:00", "allow")])],
        web("https://www.youtube.com/watch?v=1", channel_id="UCrober"),
        local(MON_2030),
        "allow",
        "rule",
    ),
]


@pytest.mark.parametrize("c", CASES, ids=[c.name for c in CASES])
def test_engine(c: Case) -> None:
    rules = RuleSet(tuple(c.groups), c.defaults[0], c.defaults[1], c.tz)
    ev = evaluate(rules, c.kid, c.subject, c.now, usage_fn(c.usage), c.grants)
    if c.decision is None:
        assert ev.needs_llm
        return
    assert ev.needs_llm == (c.llm is not None)
    out = ev.outcome(c.llm)
    assert (out.decision, out.source) == (c.decision, c.source)
    if c.reason != "*":
        assert out.reason == c.reason
    if c.ttl is not None:
        assert out.ttl_seconds == c.ttl
    assert 5 <= out.ttl_seconds <= 3600
    assert ev.trace()["groups"] == [{"id": g.id, "name": g.name} for g in ev.groups]


MATCH_CASES = [
    ("app", "com.openai.chat", app("com.openai.chat"), True),
    ("app", "com.openai.chat", app("com.openai.chatx"), False),
    ("app", "com.openai.*", app("com.openai.codex"), True),
    ("app", "com.openai.*", app("com.openaix.chat"), False),
    ("app", "com.apple.Safari", app("com.apple.safari"), True),
    ("app", "com.apple.Safari", web("https://com.apple.Safari/"), False),
    ("domain", "youtube.com", web("https://www.youtube.com/watch?v=1"), True),
    ("domain", "youtube.com", web("https://youtube.com/"), True),
    ("domain", "youtube.com", web("https://notyoutube.com/"), False),
    ("domain", "youtube.com", web("https://youtube.com.evil.net/"), False),
    ("domain", "youtube.com", app("youtube.com"), False),
    ("url_prefix", "https://www.youtube.com/shorts/", web("https://www.youtube.com/shorts/abc"), True),
    ("url_prefix", "https://www.youtube.com/shorts/", web("https://www.youtube.com/watch?v=1"), False),
    ("url_pattern", "https://*.google.com/*", web("https://docs.google.com/document/1"), True),
    ("url_pattern", "https://*.google.com/*", web("https://google.com/"), False),
    ("url_pattern", "https://example.com/a.b", web("https://example.com/aXb"), False),
    ("youtube_channel", "UC1", web("https://www.youtube.com/watch?v=1", channel_id="UC1"), True),
    ("youtube_channel", "UC1", web("https://www.youtube.com/watch?v=1"), False),
    ("process", "claude", term("com.googlecode.iterm2", "claude"), True),
    ("process", "claude", term("com.googlecode.iterm2", "Claude"), True),
    ("process", "claude", term("com.googlecode.iterm2", "claudex"), False),
    ("process", "claude", app("com.googlecode.iterm2"), False),
    ("process", "claude", app("claude"), False),
    ("app", "com.googlecode.iterm2", term("com.googlecode.iterm2", "claude"), True),
]


@pytest.mark.parametrize(("kind", "value", "subject", "expected"), MATCH_CASES)
def test_matchers(kind: str, value: str, subject: SubjectInfo, expected: bool) -> None:
    assert matches(kind, value, subject) is expected


@pytest.mark.parametrize(
    ("kind", "raw", "clean"),
    [
        ("domain", "https://www.YouTube.com/watch?v=1", "www.youtube.com"),
        ("domain", "*.poki.com", "poki.com"),
        ("domain", " Roblox.com/ ", "roblox.com"),
        ("app", " com.x.y ", "com.x.y"),
        ("process", " /opt/homebrew/bin/Claude ", "claude"),
    ],
)
def test_normalize_value(kind: str, raw: str, clean: str) -> None:
    assert normalize_value(kind, raw) == clean


# Time utilities: DST and period edges.


def test_dst_spring_forward_window_duration() -> None:
    tz = ZoneInfo(PARIS)
    # 2026-03-29: 02:00 → 03:00 in Paris. Window 01:00–04:00 is 2 real hours.
    now = local("2026-03-29 01:30", PARIS)
    w = timeutil.active_window(ALL, "01:00", "04:00", now, tz)
    assert w is not None
    assert w.end_utc - w.start_utc == timedelta(hours=2)
    assert timeutil.next_boundary(ALL, "01:00", "04:00", now, tz) == local("2026-03-29 04:00", PARIS)


def test_dst_fall_back_day_length() -> None:
    tz = ZoneInfo(PARIS)
    a, b = timeutil.period_bounds("day", local("2026-10-25 12:00", PARIS), tz)
    assert b - a == timedelta(hours=25)


@pytest.mark.parametrize(
    ("period", "now", "start", "end"),
    [
        ("day", "2026-12-07 00:00", "2026-12-07 00:00", "2026-12-08 00:00"),
        ("day", "2026-12-07 23:59:59", "2026-12-07 00:00", "2026-12-08 00:00"),
        ("week", "2026-12-07 00:00", "2026-12-07 00:00", "2026-12-14 00:00"),
        ("week", "2026-12-06 23:59", "2026-11-30 00:00", "2026-12-07 00:00"),
        ("month", "2026-12-31 23:59", "2026-12-01 00:00", "2027-01-01 00:00"),
        ("month", "2026-02-15 10:00", "2026-02-01 00:00", "2026-03-01 00:00"),
    ],
)
def test_period_bounds(period: str, now: str, start: str, end: str) -> None:
    tz = ZoneInfo(PARIS)
    a, b = timeutil.period_bounds(period, local(now, PARIS), tz)
    assert (a, b) == (local(start, PARIS), local(end, PARIS))


def test_midnight_day_limit_resets() -> None:
    g = group("AI chat", AI, limits=[LimitSpec("l", "day", None, 60)])
    rules = RuleSet((g,), timezone=PARIS)
    seen: list[datetime] = []

    def fn(_g: GroupSpec, _p: str, start: datetime, _now: datetime) -> float:
        seen.append(start)
        return 90 * 60 if start == local("2026-12-07 00:00", PARIS) else 0.0

    before = evaluate(rules, KID, app("com.openai.chat"), local("2026-12-07 23:59", PARIS), fn).outcome()
    after = evaluate(rules, KID, app("com.openai.chat"), local("2026-12-08 00:00", PARIS), fn).outcome()
    assert (before.decision, before.ttl_seconds) == ("block", 60)
    assert after.decision == "allow"
    assert seen == [local("2026-12-07 00:00", PARIS), local("2026-12-08 00:00", PARIS)]


def test_hm_validation() -> None:
    with pytest.raises(ValueError):
        timeutil.parse_hm("25:00")
    with pytest.raises(ValueError):
        timeutil.parse_hm("24:30")
    assert timeutil.window("00:00", "00:00") == (0, 1440)
    assert timeutil.window("22:00", "07:00") == (1320, 540)
    assert timeutil.window("08:00", "24:00") == (480, 960)


def test_terminal_command_subject() -> None:
    s = term("com.googlecode.iterm2", "/usr/local/bin/claude", "Claude Code")
    assert s.key == "app:com.googlecode.iterm2/claude"
    assert (s.process, s.process_name, s.display_name) == (
        "claude",
        "Claude Code",
        "Claude Code in com.googlecode.iterm2",
    )
    plain = term("com.apple.Terminal", "codex")
    assert plain.process_name == "codex"
    assert app("com.apple.Terminal").key == "app:com.apple.Terminal"


def test_everything_schedule_blocks_all_without_polluting_category_groups() -> None:
    everything = group("Everything", [("all", "*")], [sched("21:00", "07:00", "block")])
    edu = group("Education", [("domain", "khanacademy.org")], [sched("00:00", "00:00", "allow")])
    rules = RuleSet((everything, edu), timezone=PARIS)
    zero = usage_fn({})

    site = web("https://khanacademy.org/math")
    other = app("com.example.App")
    assert [g.name for g in rules.matching_groups(site)] == ["Education"]
    assert rules.matching_groups(other) == []

    # At 21:30: Everything blocks both categorized and uncategorized subjects.
    ev_site = evaluate(rules, KID, site, local("2026-12-07 21:30", PARIS), zero)
    assert [g.name for g in ev_site.groups] == ["Education"]
    assert ev_site.outcome().decision == "block"
    assert ev_site.outcome().reason == "Everything: blocked until 07:00."

    ev_other = evaluate(rules, KID, other, local("2026-12-07 21:30", PARIS), zero)
    assert ev_other.groups == []
    assert ev_other.outcome().decision == "block"

    # At 15:00: Everything schedule is inactive; defaults/other rules apply.
    assert evaluate(rules, KID, site, local("2026-12-07 15:00", PARIS), zero).outcome().decision == "allow"
    assert evaluate(rules, KID, other, local("2026-12-07 15:00", PARIS), zero).outcome().decision == "allow"


def test_browser_catchall_skips_apps_explicitly_categorized_elsewhere() -> None:
    browsers = group(
        "Other browsers",
        [("browser", "*"), ("app", "com.apple.Safari")],
        [sched("00:00", "00:00", "block")],
    )
    ai = group("AI chat", [("app", "com.t3tools.t3code")], [sched("00:00", "00:00", "allow")])
    rules = RuleSet((browsers, ai), timezone=PARIS)
    zero = usage_fn({})

    # T3 Code registers https: (is_browser=True) but is explicitly in AI chat: not blocked as a browser.
    t3 = app("com.t3tools.t3code", is_browser=True)
    assert [g.name for g in rules.matching_groups(t3)] == ["AI chat"]
    assert evaluate(rules, KID, t3, local(MON_2030), zero).outcome().decision == "allow"

    # Safari is explicitly in Other browsers, and an unknown browser is still caught by browser: *.
    safari = app("com.apple.Safari", is_browser=True)
    unknown_browser = app("org.example.NewBrowser", is_browser=True)
    assert [g.name for g in rules.matching_groups(safari)] == ["Other browsers"]
    assert [g.name for g in rules.matching_groups(unknown_browser)] == ["Other browsers"]
    assert evaluate(rules, KID, unknown_browser, local(MON_2030), zero).outcome().decision == "block"


def test_finder_is_never_blocked() -> None:
    everything = group("Everything", [("all", "*")], [sched("00:00", "00:00", "block")])
    explicit_block = group("Block Finder", [("app", "com.apple.finder")], [sched("00:00", "00:00", "block")])
    rules = RuleSet((everything, explicit_block), default_app_action="block", timezone=PARIS)

    ev = evaluate(rules, KID, app("com.apple.finder", "Finder"), local(MON_2030), usage_fn({}))
    assert not ev.needs_llm
    out = ev.outcome()
    assert (out.decision, out.source, out.reason, out.ttl_seconds) == ("allow", "rule", None, 3600)
