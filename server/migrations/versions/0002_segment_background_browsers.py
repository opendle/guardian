"""segment background, other browsers matchers

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-03 12:55:09.353367
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copy of seed.OTHER_BROWSERS_EXTRA at this revision (a migration must not change when the seed changes).
OTHER_BROWSERS = [
    ("browser", "*", "Any other browser"),
    ("app", "com.google.Chrome.app.*", "Chrome web apps"),
    ("app", "com.apple.Safari.WebApp.*", "Safari web apps"),
    ("app", "com.microsoft.edgemac.*", "Edge channels and web apps"),
    ("app", "com.brave.Browser.*", "Brave channels and web apps"),
    ("app", "com.operasoftware.*", "Opera (all)"),
    ("app", "com.vivaldi.*", "Vivaldi (all)"),
    ("app", "org.chromium.*", "Chromium builds"),
    ("app", "org.mozilla.nightly", None),
    ("app", "io.gitlab.librewolf-community", None),
    ("app", "net.waterfox.waterfox", None),
    ("app", "com.duckduckgo.macos.browser", None),
    ("app", "com.sigmaos.sigmaos.macos", None),
    ("app", "ru.yandex.desktop.yandex-browser", None),
]


def upgrade() -> None:
    with op.batch_alter_table("segment", schema=None) as batch_op:
        batch_op.add_column(sa.Column("background", sa.Boolean(), server_default="0", nullable=False))

    # Unfiltered web access: add the new browser matchers to an existing seeded group.
    conn = op.get_bind()
    gid = conn.execute(sa.text("SELECT id FROM \"group\" WHERE seed_key = 'other_browsers'")).scalar()
    if gid is None:
        return
    for kind, value, label in OTHER_BROWSERS:
        conn.execute(
            sa.text(
                "INSERT OR IGNORE INTO matcher (id, group_id, kind, value, label) "
                "VALUES (:id, :g, :k, :v, :l)"
            ),
            {"id": str(uuid.uuid4()), "g": gid, "k": kind, "v": value, "l": label},
        )


def downgrade() -> None:
    with op.batch_alter_table("segment", schema=None) as batch_op:
        batch_op.drop_column("background")
