"""Контракты чтения чата из БД: письма и темы. Их отдают CLI, монитор и HTTP API."""

from hiha_agent_chat.schemas.base import ReadModel, UtcDatetime


class RecipientOut(ReadModel):
    agent_id: str
    session_id: int | None = None  # сессия, которая взяла письмо; пусто — письмо свободно
    read_at: UtcDatetime | None = None
    need_answer: bool = True  # False — слушатель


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
    closing_message_id: int | None = None  # письмо-итог


# --- для человека (монитор, CLI). Агентам (API, MCP) эти поля не отдаются ---


class MessageView(MessageOut):
    attended: bool = False  # отправлено из attended-сессии
    attended_sessions: frozenset[int] = frozenset()  # какие из получателей — attended
    waiting: frozenset[str] = frozenset()  # какие роли не ответили, хотя ответ нужен
    closed: bool = False  # тема завершена: ответа от них уже не будет
    summary: bool = False  # это итог, которым тему закрыли


class TopicView(TopicOut):
    attended: bool
