"""ids are never reused: archived and live rows must not share numbers

Revision ID: b7c1e9a20f02
Revises: a1f0c2d4b801
"""

from alembic import op

revision = "b7c1e9a20f02"
down_revision = "a1f0c2d4b801"
branch_labels = None
depends_on = None

TABLES = ("agent_sessions", "topics", "messages")


def _rebuild(autoincrement: bool) -> None:
    # SQLite не меняет это через ALTER: таблица пересоздаётся с копированием строк
    for table in TABLES:
        with op.batch_alter_table(
            table, recreate="always", table_kwargs={"sqlite_autoincrement": autoincrement}
        ):
            pass


def upgrade() -> None:
    _rebuild(True)


def downgrade() -> None:
    _rebuild(False)
