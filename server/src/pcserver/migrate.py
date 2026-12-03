from __future__ import annotations

from alembic import command
from alembic.config import Config as AlembicConfig

from .config import SERVER_DIR


def alembic_config(db_url: str) -> AlembicConfig:
    cfg = AlembicConfig(str(SERVER_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def upgrade(db_url: str) -> None:
    command.upgrade(alembic_config(db_url), "head")
