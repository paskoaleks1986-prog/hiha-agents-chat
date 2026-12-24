"""attended: сессия, где работает человек, и тема, открытая из неё

Revision ID: c4d8a1b7e903
Revises: b7c1e9a20f02
Create Date: 2026-12-24

Колонки добавляются и удаляются обычным ALTER TABLE: пересборка таблицы (batch recreate) молча
потеряла бы AUTOINCREMENT.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4d8a1b7e903"
down_revision: Union[str, Sequence[str], None] = "b7c1e9a20f02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("agent_sessions", "topics")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table, sa.Column("attended", sa.Boolean(), server_default=sa.false(), nullable=False)
        )


def downgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "attended")
