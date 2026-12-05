"""Add the seeded Everything group for global schedules and limits

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-05 20:45:00.000000
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    conn = op.get_bind()
    existing = conn.execute(
        sa.text('SELECT id FROM "group" WHERE seed_key = :k OR lower(name) = :n'),
        {"k": "all", "n": "everything"},
    ).scalar()
    if existing is not None:
        return
    now = datetime.now(UTC).replace(tzinfo=None)
    gid = str(uuid.uuid4())
    pid = str(uuid.uuid4())
    conn.execute(
        sa.text(
            'INSERT INTO "group" (id, name, color, seed_key, created_at) '
            "VALUES (:id, :name, :color, :seed_key, :now)"
        ),
        {"id": gid, "name": "Everything", "color": "#636366", "seed_key": "all", "now": now},
    )
    conn.execute(
        sa.text("INSERT INTO matcher (id, group_id, kind, value, label) VALUES (:id, :g, :k, :v, :l)"),
        {"id": str(uuid.uuid4()), "g": gid, "k": "all", "v": "*", "l": "All apps and sites"},
    )
    conn.execute(
        sa.text(
            "INSERT INTO policy (id, group_id, all_kids, enabled, created_at) VALUES (:id, :g, 1, 0, :now)"
        ),
        {"id": pid, "g": gid, "now": now},
    )
    conn.execute(
        sa.text(
            "INSERT INTO schedule_entry (id, policy_id, weekdays, start, end, action) "
            "VALUES (:id, :p, 127, :s, :e, :a)"
        ),
        {"id": str(uuid.uuid4()), "p": pid, "s": "21:00", "e": "07:00", "a": "block"},
    )


def downgrade() -> None:
    pass
