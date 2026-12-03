"""Unlock codes: a parent turns off protection on a kid device for some minutes

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-03 22:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import pcserver.db

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("device") as b:
        b.add_column(sa.Column("unlocked_until", pcserver.db.UTCDateTime(), nullable=True))
    op.create_table(
        "unlock_code",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kid_id", sa.String(36), sa.ForeignKey("kid.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("minutes", sa.Integer(), nullable=False),
        sa.Column(
            "created_by_adult_id",
            sa.String(36),
            sa.ForeignKey("adult.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", pcserver.db.UTCDateTime(), nullable=False),
        sa.Column("expires_at", pcserver.db.UTCDateTime(), nullable=False),
        sa.Column("used_at", pcserver.db.UTCDateTime(), nullable=True),
        sa.Column(
            "used_device_id", sa.String(36), sa.ForeignKey("device.id", ondelete="SET NULL"), nullable=True
        ),
    )
    op.create_index("ix_unlock_code_kid_id", "unlock_code", ["kid_id"])
    op.create_index("ix_unlock_code_code_hash", "unlock_code", ["code_hash"])


def downgrade() -> None:
    op.drop_index("ix_unlock_code_code_hash", "unlock_code")
    op.drop_index("ix_unlock_code_kid_id", "unlock_code")
    op.drop_table("unlock_code")
    with op.batch_alter_table("device") as b:
        b.drop_column("unlocked_until")
