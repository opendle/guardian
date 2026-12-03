from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text

from pcserver.db import make_engine
from pcserver.migrate import alembic_config, upgrade
from pcserver.models import Base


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
