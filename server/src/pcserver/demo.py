"""Dev only: two demo kids with a realistic week of activity (`pc-admin demo-seed`)."""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    AccessRequest,
    Alert,
    ChallengeResponse,
    Check,
    Device,
    DeviceEvent,
    Grant,
    Group,
    Kid,
    KidMessage,
    Matcher,
    Policy,
    ScheduleEntry,
    Segment,
)
from .rules.service import get_settings
from .rules.timeutil import wall
from .security import new_token, sha256
from .subjects import SubjectIn, SubjectInfo, to_info, upsert_subject


def app(bundle: str, name: str, window: str | None = None) -> SubjectInfo:
    return to_info(SubjectIn(kind="app", bundle_id=bundle, app_name=name, window_title=window))


def cli(bundle: str, name: str, process: str, label: str) -> SubjectInfo:
    return to_info(
        SubjectIn(kind="app", bundle_id=bundle, app_name=name, process=process, process_name=label)
    )


def page(url: str, title: str, **meta: Any) -> SubjectInfo:
    return to_info(SubjectIn(kind="web", url=url, title=title, meta=meta or {"site": None}))


def yt(
    video_id: str, title: str, channel_id: str, channel: str, handle: str, minutes: int, short: bool = False
) -> SubjectInfo:
    url = (
        f"https://www.youtube.com/shorts/{video_id}"
        if short
        else f"https://www.youtube.com/watch?v={video_id}"
    )
    return to_info(
        SubjectIn(
            kind="web",
            url=url,
            title=f"{title} - YouTube",
            meta={
                "site": "youtube",
                "page": "shorts" if short else "watch",
                "video_id": video_id,
                "channel_id": channel_id,
                "channel_name": channel,
                "channel_handle": handle,
                "duration_seconds": minutes * 60,
                "is_short": short,
                "is_live": False,
            },
        )
    )


@dataclass
class Item:
    subject: SubjectInfo
    weight: float
    minutes: tuple[int, int]
    decision: str = "allow"
    source: str = "default"
    reason: str | None = None
    note: str | None = None


ROBER = ("UCY1kMZp36IQSyNx_9h4mpCg", "Mark Rober", "@MarkRober")
VERITASIUM = ("UCHnyfMqiRRG1u-2MsSQLbXA", "Veritasium", "@veritasium")
KURZ = ("UCsXVk37bltHxD1rDPwtNM8Q", "Kurzgesagt – In a Nutshell", "@kurzgesagt")
MRBEAST = ("UCX6OQ3DkcsbYNE6H8uQQuVA", "MrBeast", "@MrBeast")
DREAM = ("UCTkXRDQl0luXxVQrRQvWS6w", "Dream", "@dream")
SKIBIDI = ("UCzlyjzPTSnpY3bjnPbIOsXw", "DaFuq!?Boom!", "@DaFuqBoom")
STEVE = ("UCEIwxahdLz7bap-VDs9h35A", "Steve Mould", "@SteveMould")

SHARED: list[Item] = [
    Item(app("com.apple.finder", "Finder"), 2, (1, 3), "allow", "rule"),
    Item(
        page("https://www.khanacademy.org/math/algebra", "Algebra | Khan Academy"),
        3,
        (8, 25),
        "allow",
        "rule",
    ),
    Item(
        page("https://en.wikipedia.org/wiki/Black_hole", "Black hole - Wikipedia"),
        1.5,
        (3, 10),
        "allow",
        "rule",
    ),
    Item(
        yt("hFZFjoX2cGg", "Glitter Bomb 1.0 vs Porch Pirates", *ROBER, 13),
        3,
        (8, 14),
        "allow",
        "llm",
        "Engineering and science. Enjoy!",
        "Mark Rober engineering video: builds a device and explains the design. Educational.",
    ),
    Item(
        yt("xtIFdh8hS6M", "World's Largest Elephant Toothpaste Experiment", *ROBER, 12),
        2,
        (6, 12),
        "allow",
        "llm",
        "Chemistry in action. Have fun!",
        "Science experiment with explanations of catalysis. Educational.",
    ),
    Item(
        yt("pTn6Ewhb27k", "Why No One Has Measured The Speed Of Light", *VERITASIUM, 19),
        2,
        (10, 19),
        "allow",
        "llm",
        "Great physics question. Enjoy!",
        "Veritasium physics explainer. High educational value.",
    ),
    Item(
        yt("QImCld9YubE", "What Is Life? Is Death Real?", *KURZ, 10),
        1.5,
        (6, 10),
        "allow",
        "llm",
        "Big ideas, nicely explained.",
        "Kurzgesagt animated science explainer about biology.",
    ),
    Item(
        yt("0e3GPea1Tyg", "$456,000 Squid Game In Real Life!", *MRBEAST, 25),
        2,
        (5, 15),
        "challenge",
        "llm",
        "This one is mostly a big stunt. Is it worth your time now?",
        "MrBeast challenge/stunt video: entertainment with little learning value.",
    ),
    Item(
        yt("tnTPaLOaHz8", "Last To Leave Circle Wins $500,000", *MRBEAST, 22),
        1,
        (4, 12),
        "block",
        "llm",
        "You already watched a lot of challenge videos today. Try something else!",
        "Binge pattern: third MrBeast challenge today (45+ min of stunts).",
    ),
    Item(
        yt("aG7l9oNnhHQ", "Why This Chain Seems to Defy Gravity", *STEVE, 15),
        1,
        (6, 15),
        "allow",
        "llm",
        "Cool physics. Enjoy!",
        "Steve Mould physics demonstration. Educational.",
    ),
    Item(
        page("https://www.youtube.com/", "YouTube", site="youtube", page="home"),
        2,
        (1, 3),
        "allow",
        "llm",
        None,
        "YouTube home page: navigation.",
    ),
    Item(page("https://www.google.com/search?q=volcano+facts", "volcano facts - Google Search"), 1, (1, 3)),
    Item(page("https://lichess.org/", "lichess.org • Free Online Chess"), 1, (10, 25)),
    Item(app("com.apple.Safari", "Safari"), 0.4, (0, 1), "block", "rule", "Other browsers: blocked."),
]

ALICE: list[Item] = [
    Item(
        app("com.microsoft.VSCode", "Visual Studio Code", "game.py — pygame-snake"),
        3,
        (15, 45),
        "allow",
        "rule",
    ),
    Item(app("com.openai.chat", "ChatGPT", "Explain recursion"), 2.5, (5, 20), "allow", "default"),
    Item(cli("com.googlecode.iterm2", "iTerm2", "claude", "Claude Code"), 1.5, (10, 30), "allow", "default"),
    Item(
        page("https://chatgpt.com/c/68a1", "Help with French essay"),
        1.5,
        (5, 15),
        "challenge",
        "rule",
        "You used AI chat for 52 minutes today.",
    ),
    Item(
        page("https://docs.google.com/document/d/1x/edit", "History project - Google Docs"),
        2,
        (10, 30),
        "allow",
        "rule",
    ),
    Item(
        app("com.hnc.Discord", "Discord"),
        2,
        (5, 20),
        "challenge",
        "rule",
        "Do you really need Social networks now?",
    ),
    Item(
        page("https://www.instagram.com/", "Instagram"),
        1,
        (3, 10),
        "challenge",
        "rule",
        "Do you really need Social networks now?",
    ),
    Item(app("com.figma.Desktop", "Figma", "Poster – science fair"), 1, (10, 30)),
    Item(page("https://www.duolingo.com/learn", "Duolingo - Learn Spanish"), 1.5, (5, 12), "allow", "rule"),
    Item(page("https://www.netflix.com/watch/81231974", "Netflix"), 1, (20, 45)),
]

LEO: list[Item] = [
    Item(
        page("https://scratch.mit.edu/projects/editor/", "Scratch - Imagine, Program, Share"),
        3,
        (10, 35),
        "allow",
        "rule",
    ),
    Item(app("com.mojang.minecraftlauncher", "Minecraft Launcher"), 3, (15, 45), "allow", "default"),
    Item(
        page("https://poki.com/en/g/subway-surfers", "Subway Surfers - Play it on Poki"),
        2,
        (5, 20),
        "challenge",
        "rule",
        "Do you really need Games now?",
    ),
    Item(
        page("https://www.roblox.com/games/920587237/Adopt-Me", "Adopt Me! - Roblox"),
        1.5,
        (10, 30),
        "allow",
        "default",
    ),
    Item(
        yt("kHC8aM4jQk4", "Dream Minecraft Speedrunner VS 3 Hunters", *DREAM, 40),
        1.5,
        (10, 25),
        "challenge",
        "llm",
        "Long gaming video. Want to build something yourself instead?",
        "Minecraft let's-play, entertainment only.",
    ),
    Item(
        yt("hU2wqJuOIp4", "skibidi toilet 77", *SKIBIDI, 1, True),
        1.5,
        (3, 10),
        "block",
        "llm",
        "Shorts are made to keep you scrolling. Let's pick something better.",
        "Skibidi toilet Shorts: low-value brainrot content for a 9-year-old.",
    ),
    Item(app("com.apple.GarageBand10", "GarageBand"), 1, (10, 25), "allow", "rule"),
    Item(page("https://www.typing.com/student/lessons", "Typing lessons | Typing.com"), 1, (5, 15)),
    Item(app("org.blender.blender", "Blender"), 0.5, (5, 20)),
]


def _session_windows(d: date, weekend: bool, rnd: random.Random) -> list[tuple[int, int]]:
    """Local minutes-of-day windows of computer use."""
    if weekend:
        return [
            (9 * 60 + rnd.randint(0, 60), 11 * 60 + rnd.randint(30, 90)),
            (14 * 60 + rnd.randint(0, 60), 17 * 60 + rnd.randint(0, 90)),
            (19 * 60, 20 * 60 + rnd.randint(0, 50)),
        ]
    return [
        (16 * 60 + 30 + rnd.randint(0, 30), 18 * 60 + rnd.randint(0, 45)),
        (19 * 60 + 15 + rnd.randint(0, 20), 20 * 60 + 15 + rnd.randint(0, 40)),
    ]


def demo_seed(db: Session, now: datetime) -> dict[str, Any]:
    rnd = random.Random(42)
    settings = get_settings(db)
    tz = ZoneInfo(settings.timezone or "UTC")

    # Turn on a few seeded policies so rules look real.
    for key in ("streaming", "ai_chat", "social"):
        g = db.scalar(select(Group).where(Group.seed_key == key))
        if g:
            for p in g.policies:
                p.enabled = True
    if db.scalar(select(Group).where(Group.name == "Great channels")) is None:
        g = Group(name="Great channels", color="#30b0c7", created_at=now)
        g.matchers = [
            Matcher(kind="youtube_channel", value=c[0], label=c[1]) for c in (ROBER, VERITASIUM, KURZ, STEVE)
        ]
        p = Policy(all_kids=True, enabled=True, created_at=now)
        p.schedule = [ScheduleEntry(weekdays=127, start="00:00", end="00:00", action="allow")]
        g.policies = [p]
        db.add(g)

    kids_spec = [
        (
            "Alice",
            date(2014, 5, 12),
            "#ff6b6b",
            "Alice MacBook Air",
            "Mac14,2",
            ALICE,
            "Alice is learning Python and likes to make small games. Coding help from AI is fine; essays must be her own work.",
        ),
        (
            "Leo",
            date(2017, 9, 3),
            "#4dabf7",
            "Leo iMac",
            "iMac21,1",
            LEO,
            "Leo is 9. No horror or scary content. Minecraft building is fine, watching others play for hours is not.",
        ),
    ]
    summary: dict[str, Any] = {"kids": [], "segments": 0, "checks": 0}
    today = now.astimezone(tz).date()
    cutoff = now - timedelta(minutes=7)
    for name, born, color, dev_name, model, own, instr in kids_spec:
        kid = Kid(
            name=name, birthdate=born, color=color, instructions=instr, created_at=now - timedelta(days=30)
        )
        db.add(kid)
        db.flush()
        dev = Device(
            kid_id=kid.id,
            name=dev_name,
            platform="macos",
            token_hash=sha256(new_token("dt_")),
            paired_at=now - timedelta(days=30),
            client_version="1.0.0",
            os_version="27.2",
            hardware_model=model,
            extension_version="1.0.0",
            session_id=str(uuid.uuid4()),
            boot_time=now - timedelta(hours=9),
            last_seen_at=now - timedelta(seconds=20),
            last_state={
                "screen": "active",
                "idle": False,
                "extension": {"status": "ok", "version": "1.0.0", "instances": 1},
                "queue_length": 0,
            },
            created_at=now - timedelta(days=30),
        )
        db.add(dev)
        db.flush()
        items = SHARED + own
        weights = [i.weight for i in items]
        rows: dict[str, str] = {}
        for i in items:
            rows[i.subject.key] = upsert_subject(db, i.subject, now - timedelta(days=8)).id

        def ev(kind: str, at: datetime, data: dict[str, Any], dev: Device = dev) -> None:
            db.add(
                DeviceEvent(
                    id=str(uuid.uuid4()),
                    device_id=dev.id,
                    session_id=dev.session_id or "",
                    type=kind,
                    at=at,
                    received_at=at,
                    data=data,
                )
            )

        for back in range(7, -1, -1):
            d = today - timedelta(days=back)
            weekend = d.weekday() >= 5
            windows = _session_windows(d, weekend, rnd)
            for wi, (ws, we) in enumerate(windows):
                t = wall(d, ws, tz)
                end = wall(d, we, tz)
                if t >= cutoff:
                    break
                ev(
                    "wake" if wi else "started",
                    t - timedelta(seconds=30),
                    {}
                    if wi
                    else {
                        "client_version": "1.0.0",
                        "os_version": "27.2",
                        "boot_time": (t - timedelta(minutes=2)).isoformat(),
                        "previous_run": {"clean_exit": True},
                    },
                )
                while t < min(end, cutoff):
                    it = rnd.choices(items, weights)[0]
                    dur = timedelta(minutes=rnd.randint(*it.minutes), seconds=rnd.randint(0, 59))
                    seg_end = min(t + dur, end, cutoff)
                    sid = rows[it.subject.key]
                    seg = Segment(
                        id=str(uuid.uuid4()),
                        device_id=dev.id,
                        kid_id=kid.id,
                        subject_id=sid,
                        started_at=t,
                        ended_at=seg_end,
                        open=False,
                        window_title=it.subject.window_title,
                        updated_at=seg_end,
                    )
                    db.add(seg)
                    summary["segments"] += 1
                    c = Check(
                        device_id=dev.id,
                        kid_id=kid.id,
                        subject_id=sid,
                        decision=it.decision,
                        source=it.source,
                        reason=it.reason,
                        parent_note=it.note,
                        ttl_seconds=900,
                        trace={"groups": [], "actions": [], "demo": True},
                        llm_pending=False,
                        latency_ms=rnd.randint(900, 4200) if it.source == "llm" else rnd.randint(3, 25),
                        created_at=t,
                    )
                    db.add(c)
                    db.flush()
                    summary["checks"] += 1
                    if it.decision == "challenge":
                        choice = "continue" if rnd.random() < 0.6 else "go_back"
                        db.add(
                            ChallengeResponse(
                                id=str(uuid.uuid4()),
                                check_id=c.id,
                                device_id=dev.id,
                                kid_id=kid.id,
                                subject_id=sid,
                                choice=choice,
                                at=t + timedelta(seconds=rnd.randint(3, 15)),
                            )
                        )
                        if choice == "go_back":
                            seg.ended_at = seg_end = min(seg_end, t + timedelta(seconds=10))
                    elif it.decision == "block":
                        seg.ended_at = seg_end = min(seg_end, t + timedelta(seconds=rnd.randint(5, 20)))
                    t = seg_end + timedelta(seconds=rnd.randint(2, 40))
                if end < cutoff:
                    ev(
                        "sleep" if wi < len(windows) - 1 else "stopping",
                        end,
                        {} if wi < len(windows) - 1 else {"reason": "shutdown"},
                    )

        # Requests: one approved with grant, one denied, one pending now.
        safari = rows[SHARED[-1].subject.key]
        r1t = wall(today - timedelta(days=2), 17 * 60 + 5, tz)
        r1 = AccessRequest(
            id=str(uuid.uuid4()),
            kid_id=kid.id,
            device_id=dev.id,
            subject_id=safari,
            message="I need Safari for a school test.",
            status="approved",
            created_at=r1t,
            expires_at=r1t + timedelta(hours=1),
            resolved_at=r1t + timedelta(minutes=3),
        )
        db.add(r1)
        db.flush()
        g1 = Grant(
            kid_id=kid.id,
            scope_kind="app",
            scope_value="com.apple.Safari",
            label="Safari",
            starts_at=r1t + timedelta(minutes=3),
            ends_at=r1t + timedelta(minutes=33),
            access_request_id=r1.id,
        )
        db.add(g1)
        db.flush()
        r1.grant_id = g1.id
        blocked = next(i for i in own + SHARED if i.decision == "block")
        r2t = wall(today - timedelta(days=1), 19 * 60 + 40, tz)
        db.add(
            AccessRequest(
                id=str(uuid.uuid4()),
                kid_id=kid.id,
                device_id=dev.id,
                subject_id=rows[blocked.subject.key],
                message="Just one more please",
                status="denied",
                created_at=r2t,
                expires_at=r2t + timedelta(hours=1),
                resolved_at=r2t + timedelta(minutes=6),
            )
        )
        pend = now - timedelta(minutes=rnd.randint(2, 20))
        db.add(
            AccessRequest(
                id=str(uuid.uuid4()),
                kid_id=kid.id,
                device_id=dev.id,
                subject_id=rows[blocked.subject.key],
                message="It is for a school project about science!" if name == "Alice" else None,
                status="pending",
                created_at=pend,
                expires_at=pend + timedelta(hours=1),
            )
        )

        # Alerts: a quit 3 days ago (closed), extension missing yesterday (closed); Leo has it open now.
        qt = wall(today - timedelta(days=3), 18 * 60 + 12, tz)
        db.add(
            Alert(
                device_id=dev.id,
                kind="quit",
                opened_at=qt,
                closed_at=qt + timedelta(minutes=4),
                notified_at=qt,
                data={"reason": "quit"},
            )
        )
        et = wall(today - timedelta(days=1), 17 * 60 + 2, tz)
        db.add(
            Alert(
                device_id=dev.id,
                kind="extension_missing",
                opened_at=et,
                closed_at=et + timedelta(minutes=9),
                notified_at=et,
                data={},
            )
        )
        if name == "Leo":
            db.add(
                Alert(
                    device_id=dev.id,
                    kind="extension_missing",
                    opened_at=now - timedelta(minutes=7),
                    notified_at=now - timedelta(minutes=7),
                    data={},
                )
            )
            dev.last_state = {**dev.last_state, "extension": {"status": "missing", "instances": 0}}
        # Keep one current open segment so the live page shows activity.
        cur_item = items[3] if name == "Alice" else own[0]
        db.add(
            Segment(
                id=str(uuid.uuid4()),
                device_id=dev.id,
                kid_id=kid.id,
                subject_id=rows[cur_item.subject.key],
                started_at=now - timedelta(minutes=6),
                ended_at=now,
                open=True,
                updated_at=now,
            )
        )
        if name == "Alice":
            db.add(
                KidMessage(
                    kid_id=kid.id,
                    sender_name="Vincent",
                    body="Dinner in 10 minutes!",
                    created_at=now - timedelta(minutes=4),
                    expires_at=now + timedelta(hours=24),
                    reply_body="Almost done, coming down in 2 min!",
                    replied_at=now - timedelta(minutes=2),
                    replied_device_id=dev.id,
                )
            )
        else:
            db.add(
                KidMessage(
                    kid_id=kid.id,
                    sender_name="Vincent",
                    body="Dinner in 10 minutes!",
                    created_at=now - timedelta(minutes=4),
                    expires_at=now + timedelta(hours=24),
                )
            )
        summary["kids"].append({"id": kid.id, "name": name, "device_id": dev.id})
    db.flush()
    return summary
