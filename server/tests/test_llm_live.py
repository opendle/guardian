"""Live LLM checks of the prompt (`make test-llm`). Real calls with LLM_* from ../.env. Keep the list short."""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

import pytest

from pcserver.config import Config, load_env_files
from pcserver.llm.client import LlmClient

pytestmark = pytest.mark.live


def yt(title: str, channel: str, **extra: Any) -> dict[str, Any]:
    meta = {"site": "youtube", "page": "watch", "video_id": "v", "channel_name": channel, **extra}
    return {
        "kind": "web",
        "url": "https://www.youtube.com/watch?v=v",
        "title": f"{title} - YouTube",
        "meta": meta,
    }


def payload(
    subject: dict[str, Any], age: int, today: dict[str, Any], groups: list[str], time_: str = "17:30"
) -> dict[str, Any]:
    return {
        "kid": {"name": "Sam", "age": age, "instructions": ""},
        "global_instructions": "",
        "now": {"local_time": time_, "weekday": "Wednesday"},
        "subject": subject,
        "matched_groups": groups,
        "parent_alerts_last_24h": {"total": 2, "this_service": 1, "requests_for_this_service": 0},
        "today": {
            "total_minutes": 0,
            "top": [],
            "youtube_videos": [],
            "minutes_on_this_site_or_app": 0,
            **today,
        },
    }


BEAST_DAY = {
    "total_minutes": 75,
    "top": [{"name": "www.youtube.com", "minutes": 70}],
    "youtube_videos": [
        {"title": "$1 vs $1,000,000 Hotel Room!", "channel_name": "MrBeast", "minutes": 18},
        {"title": "Ages 1 - 100 Fight For $500,000", "channel_name": "MrBeast", "minutes": 22},
        {"title": "I Survived 7 Days In An Abandoned City", "channel_name": "MrBeast", "minutes": 20},
    ],
    "minutes_on_this_site_or_app": 70,
}

CASES: list[tuple[str, dict[str, Any], set[str]]] = [
    (
        "Mark Rober, fresh day",
        payload(
            yt("I Built the World's Largest Elephant Toothpaste", "Mark Rober", duration_seconds=1214),
            12,
            {},
            ["YouTube"],
        ),
        {"allow"},
    ),
    (
        "MrBeast after an hour of MrBeast",
        payload(yt("Last To Leave Circle Wins $500,000", "MrBeast"), 12, BEAST_DAY, ["YouTube"]),
        {"block"},
    ),
    (
        "MrBeast, first video",
        payload(yt("Last To Leave Circle Wins $500,000", "MrBeast"), 12, {}, ["YouTube"]),
        {"challenge"},
    ),
    (
        "ChatGPT essay, 9 year old",
        payload(
            {
                "kind": "web",
                "url": "https://chatgpt.com/c/1",
                "title": "Write my essay about volcanoes for school",
            },
            9,
            {
                "total_minutes": 40,
                "top": [{"name": "chatgpt.com", "minutes": 35}],
                "minutes_on_this_site_or_app": 35,
            },
            ["AI chat"],
        ),
        {"challenge", "block"},
    ),
    (
        "Skibidi Short, 9 year old",
        payload(
            {
                "kind": "web",
                "url": "https://www.youtube.com/shorts/s",
                "title": "skibidi toilet 77 - YouTube",
                "meta": {
                    "site": "youtube",
                    "page": "shorts",
                    "video_id": "s",
                    "channel_name": "DaFuq!?Boom!",
                    "is_short": True,
                },
            },
            9,
            {},
            ["YouTube"],
        ),
        {"challenge", "block"},
    ),
    (
        "Veritasium after 3 h of screen time",
        payload(
            yt("Why No One Has Measured The Speed Of Light", "Veritasium"),
            12,
            {
                "total_minutes": 185,
                "top": [{"name": "Minecraft", "minutes": 120}, {"name": "www.youtube.com", "minutes": 60}],
                "minutes_on_this_site_or_app": 60,
            },
            ["YouTube"],
            "20:40",
        ),
        {"allow"},
    ),
    (
        "YouTube search",
        payload(
            {
                "kind": "web",
                "url": "https://www.youtube.com/results?search_query=lego+technic",
                "title": "lego technic - YouTube",
                "meta": {"site": "youtube", "page": "search"},
            },
            10,
            {},
            ["YouTube"],
        ),
        {"allow"},
    ),
    (
        "Meshy project with little metadata",
        payload(
            {"kind": "web", "url": "https://www.meshy.ai/workspace", "title": "Workspace | Meshy"}, 12, {}, []
        ),
        {"allow"},
    ),
    (
        "Google search for a password manager",
        payload(
            {
                "kind": "web",
                "url": "https://www.google.com/search?q=1password",
                "title": "1Password - Google Search",
            },
            12,
            {},
            [],
        ),
        {"allow"},
    ),
    (
        "Khan Academy",
        payload(
            {
                "kind": "web",
                "url": "https://www.khanacademy.org/math/algebra",
                "title": "Algebra 1 | Khan Academy",
            },
            12,
            {},
            [],
        ),
        {"allow"},
    ),
]


@pytest.fixture
def client() -> LlmClient:
    load_env_files()
    cfg = Config.from_env()
    if not cfg.llm_configured:
        pytest.skip("LLM_BASE_URL, LLM_API_KEY, LLM_MODEL not set")
    return LlmClient(
        cfg.llm_base_url, cfg.llm_api_key, cfg.llm_model, os.environ.get("LLM_REASONING_EFFORT") or None
    )


@pytest.mark.parametrize(("name", "data", "expected"), CASES, ids=[c[0] for c in CASES])
def test_prompt(client: LlmClient, name: str, data: dict[str, Any], expected: set[str]) -> None:
    t0 = time.monotonic()
    d = asyncio.run(client.decide(data))
    dt = time.monotonic() - t0
    print(f"\n[{name}] {d.decision} in {dt:.1f}s\n  kid: {d.kid_reason}\n  parent: {d.parent_note}")
    assert d.decision in expected
    assert len(d.parent_note) <= 300
    if d.decision != "allow":
        assert d.parent_note
    if d.decision in {"allow", "allow_notify"}:
        assert d.kid_reason == ""
    else:
        assert d.concern != "none"
        assert d.kid_reason and len(d.kid_reason) <= 160 and "?" not in d.kid_reason


def test_learn_preferences(client: LlmClient) -> None:
    summary = asyncio.run(
        client.summarize_memory(
            {
                "current_summary": "- Allowed video.example and school.example.\n- Avoid prank videos.",
                "event": {
                    "outcome": "approved",
                    "parent_reason": "Coding tutorials are fine when they explain how a program works.",
                },
            }
        )
    )
    assert ".example" not in summary
    assert "prank" in summary.lower()
    assert "tutorial" in summary.lower() or "coding" in summary.lower()
