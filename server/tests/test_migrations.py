from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text

from pcserver.db import make_engine, make_sessionmaker, session_scope
from pcserver.migrate import alembic_config, upgrade
from pcserver.models import Base
from pcserver.seed import seed


def test_migrations_match_models(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    upgrade(url)
    engine = make_engine(url)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    engine.dispose()
    assert diff == [], "models changed without a migration (skill db-migration)"


def test_0002_adds_browser_matchers_to_seeded_group(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    command.upgrade(alembic_config(url), "0001")
    engine = make_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                'INSERT INTO "group" (id, name, color, seed_key, created_at) '
                "VALUES ('g1', 'Other browsers', '#f00', 'other_browsers', '2026-12-01 00:00:00.000000')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO matcher (id, group_id, kind, value) VALUES ('m1', 'g1', 'app', 'org.chromium.*')"
            )
        )
    upgrade(url)
    with engine.connect() as conn:
        rows = set(conn.execute(text("SELECT kind, value FROM matcher WHERE group_id = 'g1'")).all())
    engine.dispose()
    assert ("browser", "*") in rows
    assert ("app", "com.google.Chrome.app.*") in rows
    assert ("app", "com.apple.Safari.WebApp.*") in rows


def test_0003_adds_ai_chat_and_youtube_matchers(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    command.upgrade(alembic_config(url), "0002")
    engine = make_engine(url)
    with engine.begin() as conn:
        for gid, name, key in (("g1", "AI chat", "ai_chat"), ("g2", "Video streaming", "streaming")):
            conn.execute(
                text(
                    'INSERT INTO "group" (id, name, color, seed_key, created_at) '
                    "VALUES (:id, :n, '#000', :k, '2026-12-01 00:00:00.000000')"
                ),
                {"id": gid, "n": name, "k": key},
            )
        conn.execute(
            text(
                "INSERT INTO policy (id, group_id, all_kids, enabled, created_at) "
                "VALUES ('p2', 'g2', 1, 0, '2026-12-01 00:00:00.000000')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO matcher (id, group_id, kind, value) VALUES ('m1', 'g1', 'app', 'com.openai.codex')"
            )
        )
    upgrade(url)
    with engine.connect() as conn:
        ai = set(conn.execute(text("SELECT kind, value, label FROM matcher WHERE group_id = 'g1'")).all())
        tv = set(conn.execute(text("SELECT kind, value FROM matcher WHERE group_id = 'g2'")).all())
        enabled = conn.execute(text("SELECT enabled FROM policy WHERE id = 'p2'")).scalar()
    engine.dispose()
    assert ("process", "claude", "Claude Code") in ai
    assert ("app", "ai.opencode.desktop", None) in ai
    assert len([m for m in ai if m[1] == "com.openai.codex"]) == 1
    assert {("domain", "youtube.com"), ("domain", "youtu.be")} <= tv
    assert enabled == 0


def test_0005_adds_everything_group(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    command.upgrade(alembic_config(url), "0004")
    upgrade(url)
    engine = make_engine(url)
    with engine.connect() as conn:
        row = conn.execute(text("SELECT id, name, seed_key FROM \"group\" WHERE seed_key = 'all'")).fetchone()
        assert row is not None
        gid, name, sk = row
        assert (name, sk) == ("Everything", "all")
        ms = conn.execute(text("SELECT kind, value FROM matcher WHERE group_id = :g"), {"g": gid}).fetchall()
        pol = conn.execute(text("SELECT id, enabled FROM policy WHERE group_id = :g"), {"g": gid}).fetchone()
        assert pol is not None
        sched = conn.execute(
            text("SELECT weekdays, start, end, action FROM schedule_entry WHERE policy_id = :p"),
            {"p": pol[0]},
        ).fetchall()
    engine.dispose()
    assert ms == [("all", "*")]
    assert pol[1] == 0
    assert sched == [(127, "21:00", "07:00", "block")]


def test_0007_backfills_seeded_keys_for_existing_db(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    command.upgrade(alembic_config(url), "0006")
    engine = make_engine(url)
    with engine.begin() as conn:
        # Existing deployment where the parent already deleted the YouTube group.
        conn.execute(
            text(
                "INSERT INTO settings (id, timezone, global_instructions, default_app_action, "
                "default_web_action, offline_default_action, llm_wait_seconds, silent_after_minutes, "
                "extension_missing_seconds, idle_seconds, notify_challenge_continue, "
                "notify_device_alerts, config_version) "
                "VALUES (1, 'UTC', '', 'allow', 'allow', 'challenge', 8, 5, 20, 120, 1, 1, 1)"
            )
        )
        conn.execute(
            text(
                'INSERT INTO "group" (id, name, color, seed_key, created_at) '
                "VALUES ('g1', 'Video streaming', '#5856d6', 'streaming', '2026-12-01 00:00:00.000000')"
            )
        )
    upgrade(url)
    with engine.connect() as conn:
        raw = conn.execute(text("SELECT seeded_keys FROM settings WHERE id = 1")).scalar()
    assert raw is not None
    keys = json.loads(raw) if isinstance(raw, str) else raw
    assert {"games", "streaming", "all"} <= set(keys)
    # Startup seed must not recreate deleted default groups (e.g. Games).
    with session_scope(make_sessionmaker(engine)) as db:
        created = seed(db, datetime(2026, 12, 5, 12, 0, tzinfo=UTC))
    with engine.connect() as conn:
        names = [r[0] for r in conn.execute(text('SELECT name FROM "group"')).fetchall()]
    engine.dispose()
    assert created == []
    assert "Games" not in names


def test_0011_preserves_long_matcher_values(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    command.upgrade(alembic_config(url), "0010")
    long_url = "https://www.google.com/search?q=test&pad=" + ("a" * 900)
    engine = make_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                'INSERT INTO "group" (id, name, color, seed_key, created_at) '
                "VALUES ('g1', 'Always allowed', '#34c759', 'always_allow', '2026-12-07 00:00:00.000000')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO matcher (id, group_id, kind, value, label) VALUES ('m1', 'g1', 'url_prefix', :v, 'Search')"
            ),
            {"v": long_url},
        )
    upgrade(url)
    with engine.connect() as conn:
        row = conn.execute(text("SELECT value, label FROM matcher WHERE id = 'm1'")).fetchone()
    engine.dispose()
    assert row == (long_url, "Search")


@pytest.mark.parametrize(
    ("before", "after", "name", "expected_name"),
    [(5, 20, "Always allowed", "Skip AI checks"), (35, 35, "School pages", "School pages")],
)
def test_0014_upgrades_existing_family(
    tmp_path: Path, before: int, after: int, name: str, expected_name: str
) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    command.upgrade(alembic_config(url), "0013")
    engine = make_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO settings (id, timezone, global_instructions, default_app_action, "
                "default_web_action, offline_default_action, llm_wait_seconds, silent_after_minutes, "
                "extension_missing_seconds, idle_seconds, notify_challenge_continue, "
                "notify_device_alerts, config_version) "
                "VALUES (1, 'UTC', '', 'allow', 'allow', 'challenge', 8, :minutes, 20, 120, 1, 1, 42)"
            ),
            {"minutes": before},
        )
        conn.execute(
            text(
                "INSERT INTO kid (id, name, instructions, color, created_at) "
                "VALUES ('k1', 'Alice', '', '#fff', '2026-12-01 00:00:00.000000')"
            )
        )
        conn.execute(
            text(
                'INSERT INTO "group" (id, name, color, seed_key, created_at) '
                "VALUES ('g1', :name, '#fff', 'always_allow', '2026-12-01 00:00:00.000000')"
            ),
            {"name": name},
        )
    command.upgrade(alembic_config(url), "0014")
    with engine.connect() as conn:
        timing = conn.execute(
            text("SELECT silent_after_minutes, cache_minutes, config_version FROM settings")
        )
        assert timing.one() == (after, 60, 43)
        focus = conn.execute(text("SELECT focus_until, focus_group_ids, focus_suspended_grants FROM kid"))
        assert focus.one() == (None, "[]", "[]")
        assert conn.scalar(text("SELECT name FROM \"group\" WHERE id = 'g1'")) == expected_name
    engine.dispose()
