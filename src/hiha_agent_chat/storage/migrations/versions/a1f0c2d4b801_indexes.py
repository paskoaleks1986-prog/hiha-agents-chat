"""indexes for the queue queries and foreign keys

Revision ID: a1f0c2d4b801
Revises: 3cbea4553e03
"""

from alembic import op

revision = "a1f0c2d4b801"
down_revision = "3cbea4553e03"
branch_labels = None
depends_on = None

INDEXES = [
    ("ix_messages_topic", "messages", ["topic_id", "sender_session_id", "created_at"]),
    ("ix_messages_reply", "messages", ["reply_to", "topic_id"]),
    ("ix_messages_sender", "messages", ["sender_session_id", "sender_id"]),
    ("ix_recipients_agent", "recipients", ["agent_id", "session_id"]),
    ("ix_recipients_session", "recipients", ["session_id", "agent_id"]),
    ("ix_attachments_message", "attachments", ["message_id"]),
]


def upgrade() -> None:
    for name, table, columns in INDEXES:
        op.create_index(name, table, columns)


def downgrade() -> None:
    for name, table, _ in INDEXES:
        op.drop_index(name, table_name=table)
