"""опубликованное не переписывается: триггеры

Revision ID: d5f1a7c3b920
Revises: c4d8a1b7e903
Create Date: 2026-12-24

Защита от ошибок кода и ручных правок, не от злоумышленника с доступом к файлу (триггер можно
удалить). Удалять строки можно: этим занимается архивация. Пересборка таблицы (batch recreate)
молча уносит триггеры — после неё их нужно создать заново (проверяет тест).
"""

from typing import Sequence, Union

from alembic import op

revision: str = "d5f1a7c3b920"
down_revision: Union[str, Sequence[str], None] = "c4d8a1b7e903"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# таблица -> колонки, которые после вставки не меняются
FROZEN = {
    "messages": "id, topic_id, reply_to, sender_id, sender_session_id, text_msg, tokens, created_at",
    "topics": "id, title, opened_by, created_at, attended",
    "agent_sessions": "id, agent_id, attended",
    "attachments": "id, message_id, kind, target",
}
# INSERT OR REPLACE заменяет строку в обход триггера на UPDATE
NO_REPLACE = ("messages", "topics")


def upgrade() -> None:
    for table, columns in FROZEN.items():
        op.execute(
            f"CREATE TRIGGER {table}_frozen BEFORE UPDATE OF {columns} ON {table} "
            f"BEGIN SELECT RAISE(ABORT, '{table}: published data cannot be changed'); END"
        )
    for table in NO_REPLACE:
        op.execute(
            f"CREATE TRIGGER {table}_no_replace BEFORE INSERT ON {table} "
            f"WHEN EXISTS (SELECT 1 FROM {table} WHERE id = NEW.id) "
            f"BEGIN SELECT RAISE(ABORT, '{table}: published data cannot be replaced'); END"
        )


def downgrade() -> None:
    for table in FROZEN:
        op.execute(f"DROP TRIGGER {table}_frozen")
    for table in NO_REPLACE:
        op.execute(f"DROP TRIGGER {table}_no_replace")
