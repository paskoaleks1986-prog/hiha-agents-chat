"""Контракты чтения из БД: то, что репозитории отдают CLI и монитору."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)


class RecipientOut(_Out):
    agent_id: str
    read_at: datetime | None = None


class AttachmentOut(_Out):
    kind: str
    target: str


class MessageOut(_Out):
    id: int
    topic_id: int
    reply_to: int | None
    sender_id: str
    text_msg: str
    created_at: datetime
    recipients: list[RecipientOut]
    attachments: list[AttachmentOut]


class TopicOut(_Out):
    id: int
    title: str
    status: str
    created_at: datetime
    closed_at: datetime | None = None


class AgentOut(_Out):
    id: str
    role: str
