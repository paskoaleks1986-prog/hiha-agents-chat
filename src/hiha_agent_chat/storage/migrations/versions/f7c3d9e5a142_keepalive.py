"""сессии с подтверждением жизни

Revision ID: f7c3d9e5a142
Revises: e6a2b8d4c031
Create Date: 2026-12-24
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f7c3d9e5a142"
down_revision: Union[str, Sequence[str], None] = "e6a2b8d4c031"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "agent_sessions",
        sa.Column("keepalive", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("agent_sessions", "keepalive")
