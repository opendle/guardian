"""Track seeded groups so deleted default groups stay deleted

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-05 23:43:41.147829
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copy of seed keys at this revision (a migration must not change when the seed changes).
SEED_KEYS = [
    "all",
    "system",
    "other_browsers",
    "youtube",
    "ai_chat",
    "games",
    "social",
    "streaming",
    "education",
    "dev_tools",
]


def upgrade() -> None:
    with op.batch_alter_table("settings", schema=None) as batch_op:
        batch_op.add_column(sa.Column("seeded_keys", sa.JSON(), server_default="[]", nullable=False))

    conn = op.get_bind()
    if conn.execute(sa.text("SELECT id FROM settings WHERE id = 1")).scalar() is not None:
        # Existing database: mark all current seed keys as seeded so groups a parent deleted stay deleted.
        existing = [
            row[0] for row in conn.execute(sa.text('SELECT seed_key FROM "group" WHERE seed_key IS NOT NULL'))
        ]
        keys = list(dict.fromkeys([*SEED_KEYS, *existing]))
        conn.execute(
            sa.text("UPDATE settings SET seeded_keys = :keys WHERE id = 1"),
            {"keys": json.dumps(keys)},
        )


def downgrade() -> None:
    with op.batch_alter_table("settings", schema=None) as batch_op:
        batch_op.drop_column("seeded_keys")
