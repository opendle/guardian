"""First-start seed (architecture > Seed data). Each `seed_key` is created once and recorded in `settings.seeded_keys`."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Group, Matcher, Policy, ScheduleEntry, Settings, UsageLimit

ALL_DAYS = 127


@dataclass
class SeedGroup:
    key: str
    name: str
    color: str
    apps: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    # (start, end, action) all days
    schedule: list[tuple[str, str, str]] = field(default_factory=list)
    # (period, challenge_after, block_after)
    limits: list[tuple[str, int | None, int | None]] = field(default_factory=list)
    enabled: bool = False
    # (kind, value, label) matchers beyond plain apps and domains
    extra: list[tuple[str, str, str]] = field(default_factory=list)


# Also added to an existing "Other browsers" group by migration 0002 (keep both in sync).
OTHER_BROWSERS_EXTRA: list[tuple[str, str, str]] = [
    ("browser", "*", "Any other browser"),
    ("app", "com.google.Chrome.app.*", "Chrome web apps"),
    ("app", "com.apple.Safari.WebApp.*", "Safari web apps"),
    ("app", "com.microsoft.edgemac.*", "Edge channels and web apps"),
    ("app", "com.brave.Browser.*", "Brave channels and web apps"),
    ("app", "com.operasoftware.*", "Opera (all)"),
    ("app", "com.vivaldi.*", "Vivaldi (all)"),
    ("app", "org.chromium.*", "Chromium builds"),
]

# Also added to existing seeded groups by migration 0003 (keep both in sync).
AI_CHAT_APPS = [
    "com.openai.codex",  # ChatGPT desktop app with Codex
    "ai.opencode.desktop",
    "ai.opencode.desktop.*",  # beta and dev channels
    "com.t3tools.t3code",  # all channels (beta, nightly) share this ID
]
AI_CHAT_EXTRA: list[tuple[str, str, str]] = [
    ("process", "claude", "Claude Code"),
    ("process", "codex", "Codex"),
    ("process", "opencode", "OpenCode"),
]
YOUTUBE_DOMAINS = ["youtube.com", "youtu.be", "youtube-nocookie.com"]

SEED: list[SeedGroup] = [
    SeedGroup(
        "all",
        "Everything",
        "#636366",
        extra=[("all", "*", "All apps and sites")],
        schedule=[("21:00", "07:00", "block")],
    ),
    SeedGroup(
        "system",
        "System",
        "#8e8e93",
        apps=[
            "com.apple.finder",
            "com.apple.systempreferences",
            "com.apple.Preview",
            "com.apple.ActivityMonitor",
            "com.apple.calculator",
        ],
        schedule=[("00:00", "00:00", "allow")],
        enabled=True,
    ),
    SeedGroup(
        "other_browsers",
        "Other browsers",
        "#ff3b30",
        apps=[
            "com.apple.Safari",
            "com.apple.SafariTechnologyPreview",
            "org.mozilla.firefox",
            "org.mozilla.firefoxdeveloperedition",
            "company.thebrowser.Browser",
            "company.thebrowser.dia",
            "com.microsoft.edgemac",
            "com.brave.Browser",
            "com.operasoftware.Opera",
            "com.operasoftware.OperaGX",
            "com.vivaldi.Vivaldi",
            "com.kagi.kagimacOS",
            "org.torproject.torbrowser",
            "org.chromium.Chromium",
            "com.google.Chrome.beta",
            "com.google.Chrome.dev",
            "com.google.Chrome.canary",
            "app.zen-browser.zen",
            "com.openai.atlas",
            "ai.perplexity.comet",
            "org.mozilla.nightly",
            "io.gitlab.librewolf-community",
            "net.waterfox.waterfox",
            "com.duckduckgo.macos.browser",
            "com.sigmaos.sigmaos.macos",
            "ru.yandex.desktop.yandex-browser",
        ],
        extra=OTHER_BROWSERS_EXTRA,
        schedule=[("00:00", "00:00", "block")],
        enabled=True,
    ),
    SeedGroup(
        "youtube",
        "YouTube",
        "#ff0000",
        domains=YOUTUBE_DOMAINS,
        schedule=[("00:00", "00:00", "llm")],
    ),
    SeedGroup(
        "ai_chat",
        "AI chat",
        "#10a37f",
        apps=[
            "com.openai.chat",
            "com.anthropic.claudefordesktop",
            "com.google.GeminiMacOS",
            "ai.perplexity.mac",
            *AI_CHAT_APPS,
        ],
        extra=AI_CHAT_EXTRA,
        domains=[
            "chatgpt.com",
            "chat.openai.com",
            "claude.ai",
            "gemini.google.com",
            "perplexity.ai",
            "chat.mistral.ai",
            "copilot.microsoft.com",
            "grok.com",
            "chat.deepseek.com",
            "poe.com",
            "character.ai",
        ],
        limits=[("day", 45, 90)],
    ),
    SeedGroup(
        "games",
        "Games",
        "#af52de",
        apps=[
            "com.mojang.minecraftlauncher",
            "com.roblox.RobloxPlayer",
            "com.valvesoftware.steam",
            "com.epicgames.EpicGamesLauncher",
            "net.battle.app",
            "com.apple.Chess",
        ],
        domains=[
            "roblox.com",
            "poki.com",
            "crazygames.com",
            "miniclip.com",
            "coolmathgames.com",
            "friv.com",
            "y8.com",
            "agame.com",
            "kizi.com",
            "itch.io",
            "now.gg",
        ],
        schedule=[("21:00", "07:00", "block")],
        limits=[("day", 60, 120)],
    ),
    SeedGroup(
        "social",
        "Social networks",
        "#ff9500",
        apps=[
            "com.hnc.Discord",
            "net.whatsapp.WhatsApp",
            "ru.keepcoder.Telegram",
            "com.tinyspeck.slackmacgap",
        ],
        domains=[
            "tiktok.com",
            "instagram.com",
            "facebook.com",
            "x.com",
            "twitter.com",
            "snapchat.com",
            "reddit.com",
            "discord.com",
            "threads.net",
            "bsky.app",
            "pinterest.com",
            "tumblr.com",
        ],
        schedule=[("00:00", "00:00", "challenge")],
    ),
    SeedGroup(
        "streaming",
        "Video streaming",
        "#5856d6",
        apps=["com.apple.TV", "com.netflix.Netflix", "com.disney.disneyplus"],
        domains=[
            "netflix.com",
            "disneyplus.com",
            "primevideo.com",
            "max.com",
            "hulu.com",
            "crunchyroll.com",
            "twitch.tv",
            "kick.com",
            "tv.apple.com",
            "dailymotion.com",
            "vimeo.com",
            # Groups are tags: YouTube keeps its own group for per-video AI decisions.
            *YOUTUBE_DOMAINS,
        ],
        limits=[("day", 60, 120)],
    ),
    SeedGroup(
        "education",
        "Education",
        "#34c759",
        apps=[
            "com.apple.iWork.Pages",
            "com.apple.iWork.Numbers",
            "com.apple.iWork.Keynote",
            "com.apple.Dictionary",
            "com.apple.GarageBand10",
        ],
        domains=[
            "khanacademy.org",
            "wikipedia.org",
            "duolingo.com",
            "scratch.mit.edu",
            "code.org",
            "brilliant.org",
            "wolframalpha.com",
            "desmos.com",
            "geogebra.org",
            "britannica.com",
            "nationalgeographic.com",
            "ted.com",
            "quizlet.com",
            "classroom.google.com",
            "docs.google.com",
        ],
        schedule=[("00:00", "00:00", "allow")],
    ),
    SeedGroup(
        "dev_tools",
        "Dev tools",
        "#007aff",
        apps=[
            "com.microsoft.VSCode",
            "com.apple.dt.Xcode",
            "com.apple.Terminal",
            "com.googlecode.iterm2",
            "dev.warp.Warp-Stable",
            "com.todesktop.230313mzl4w4u92",
            "dev.zed.Zed",
            "com.jetbrains.*",
            "com.openai.codex",
            "com.sublimetext.4",
        ],
        domains=[
            "github.com",
            "gitlab.com",
            "stackoverflow.com",
            "developer.mozilla.org",
            "docs.python.org",
            "replit.com",
            "codepen.io",
        ],
        schedule=[("00:00", "00:00", "allow")],
    ),
]


def seed(db: Session, now: datetime, *, force: bool = False) -> list[str]:
    """Create settings and default groups not yet seeded. Returns names of created groups.

    Each seed key is recorded in `settings.seeded_keys` so groups a parent deletes stay deleted
    on restart or upgrade. Pass `force=True` (`pc-admin seed`) to restore missing default groups.
    """
    settings = db.get(Settings, 1)
    if settings is None:
        settings = Settings(id=1, timezone=os.environ.get("TZ") or "UTC", seeded_keys=[])
        db.add(settings)
    seeded = set(settings.seeded_keys or [])
    new_keys = list(settings.seeded_keys or [])
    created = []
    existing_keys = set(db.scalars(select(Group.seed_key).where(Group.seed_key.is_not(None))))
    existing_names = {n.lower() for n in db.scalars(select(Group.name))}
    for sg in SEED:
        already_seeded = sg.key in seeded
        if not already_seeded:
            new_keys.append(sg.key)
            seeded.add(sg.key)
        if (already_seeded and not force) or sg.key in existing_keys or sg.name.lower() in existing_names:
            continue
        g = Group(name=sg.name, color=sg.color, seed_key=sg.key, created_at=now)
        g.matchers = (
            [Matcher(kind="app", value=a) for a in sg.apps]
            + [Matcher(kind="domain", value=d) for d in sg.domains]
            + [Matcher(kind=k, value=v, label=lab) for k, v, lab in sg.extra]
        )
        if sg.schedule or sg.limits:
            p = Policy(all_kids=True, enabled=sg.enabled, created_at=now)
            p.schedule = [
                ScheduleEntry(weekdays=ALL_DAYS, start=s, end=e, action=a) for s, e, a in sg.schedule
            ]
            p.limits = [
                UsageLimit(period=per, challenge_after_minutes=c, block_after_minutes=b)
                for per, c, b in sg.limits
            ]
            g.policies = [p]
        db.add(g)
        created.append(sg.name)
    if new_keys != list(settings.seeded_keys or []):
        settings.seeded_keys = new_keys
    db.flush()
    return created
