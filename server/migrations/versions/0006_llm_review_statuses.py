"""Widen llm_answer.decision for allow_notify and block_ask statuses

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-05 22:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("llm_answer") as batch:
        batch.alter_column(
            "decision",
            existing_type=sa.String(10),
            type_=sa.String(20),
            existing_nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("llm_answer") as batch:
        batch.alter_column(
            "decision",
            existing_type=sa.String(20),
            type_=sa.String(10),
            existing_nullable=False,
        )
