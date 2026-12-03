"""AI chat apps and terminal commands, YouTube in Video streaming

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-03 16:00:00.000000
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copies of the seed at this revision (a migration must not change when the seed changes).
ADD: dict[str, list[tuple[str, str, str | None]]] = {
    "ai_chat": [
        ("app", "com.openai.codex", None),
        ("app", "ai.opencode.desktop", None),
        ("app", "ai.opencode.desktop.*", None),
        ("app", "com.t3tools.t3code", None),
        ("process", "claude", "Claude Code"),
        ("process", "codex", "Codex"),
        ("process", "opencode", "OpenCode"),
    ],
    # Policy stays as it is (off in the seed): no decision changes until a parent turns it on.
    "streaming": [
        ("domain", "youtube.com", None),
        ("domain", "youtu.be", None),
        ("domain", "youtube-nocookie.com", None),
    ],
}


def upgrade() -> None:
    conn = op.get_bind()
    added = False
    for key, matchers in ADD.items():
        gid = conn.execute(sa.text('SELECT id FROM "group" WHERE seed_key = :k'), {"k": key}).scalar()
        if gid is None:
            continue
        for kind, value, label in matchers:
            r = conn.execute(
                sa.text(
                    "INSERT OR IGNORE INTO matcher (id, group_id, kind, value, label) "
                    "VALUES (:id, :g, :k, :v, :l)"
                ),
                {"id": str(uuid.uuid4()), "g": gid, "k": kind, "v": value, "l": label},
            )
            added = added or r.rowcount > 0
    if added:
        # Devices refetch config and get the new `processes`.
        conn.execute(sa.text("UPDATE settings SET config_version = config_version + 1"))


def downgrade() -> None:
    pass
