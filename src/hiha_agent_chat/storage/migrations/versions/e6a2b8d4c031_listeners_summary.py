"""слушатели и закрытие темы итогом

Revision ID: e6a2b8d4c031
Revises: d5f1a7c3b920
Create Date: 2026-12-24

Обычный ALTER TABLE: пересборка таблицы потеряла бы триггеры и AUTOINCREMENT.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e6a2b8d4c031"
down_revision: Union[str, Sequence[str], None] = "d5f1a7c3b920"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "recipients",
        sa.Column("need_answer", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    op.add_column("topics", sa.Column("closing_message_id", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("topics", "closing_message_id")
    op.drop_column("recipients", "need_answer")
