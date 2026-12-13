"""add focus and cache settings

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-13 09:58:45.348511
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import pcserver.db

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("kid", schema=None) as batch_op:
        batch_op.add_column(sa.Column("focus_until", pcserver.db.UTCDateTime(), nullable=True))
        batch_op.add_column(sa.Column("focus_group_ids", sa.JSON(), server_default="[]", nullable=False))
        batch_op.add_column(
            sa.Column("focus_suspended_grants", sa.JSON(), server_default="[]", nullable=False)
        )

    with op.batch_alter_table("settings", schema=None) as batch_op:
        batch_op.add_column(sa.Column("cache_minutes", sa.Integer(), server_default="60", nullable=False))

    op.execute(
        """UPDATE "group" SET name = 'Skip AI checks'
           WHERE seed_key = 'always_allow' AND name = 'Always allowed'
           AND NOT EXISTS (SELECT 1 FROM "group" WHERE name = 'Skip AI checks')"""
    )
    op.execute("UPDATE settings SET silent_after_minutes = 20 WHERE silent_after_minutes = 5")
    op.execute("UPDATE settings SET config_version = config_version + 1")


def downgrade() -> None:
    with op.batch_alter_table("settings", schema=None) as batch_op:
        batch_op.drop_column("cache_minutes")

    with op.batch_alter_table("kid", schema=None) as batch_op:
        batch_op.drop_column("focus_suspended_grants")
        batch_op.drop_column("focus_group_ids")
        batch_op.drop_column("focus_until")
