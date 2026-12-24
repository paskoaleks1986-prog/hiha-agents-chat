"""Контракты чтения чата из БД: письма и темы. Их отдают CLI, монитор и HTTP API."""

from hiha_agent_chat.schemas.base import ReadModel, UtcDatetime


class RecipientOut(ReadModel):
    agent_id: str
    session_id: int | None = None  # сессия, которая взяла письмо; пусто — письмо свободно
    read_at: UtcDatetime | None = None


class AttachmentOut(ReadModel):
    kind: str
    target: str


class MessageOut(ReadModel):
    id: int
    topic_id: int
    reply_to: int | None
    sender_id: str
    sender_session_id: int
    text_msg: str
    tokens: int
    created_at: UtcDatetime
    recipients: list[RecipientOut]
    attachments: list[AttachmentOut]


class TopicOut(ReadModel):
    id: int
    title: str
    status: str
    priority: str
    opened_by: str
    created_at: UtcDatetime
    closed_at: UtcDatetime | None = None
