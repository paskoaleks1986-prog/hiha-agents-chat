# [!!!sqlight models!!!]
from datetime import datetime

# import engine
from sqlalchemy import (
    # type: ignore
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship  # type: ignore

from hiha_agent_chat.clock import utcnow

from .base import Base
from .enums import AttachmentKind, TopicPriority, TopicStatus


def _in(column: str, enum) -> str:
    # CHECK-условие строится из enum, чтобы значения не расходились с кодом
    return f"{column} IN ({', '.join(repr(m.value) for m in enum)})"


# AGENT BLOCK
# Agent - это абстракция в проекте представляющая специалиста, консультанта, роль
# AgentSession - это сессия конкретного Агента, которая выполняется
class Agent(Base):
    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(primary_key=True)
    role: Mapped[str]  # роль в проекте, имя агента
    soul: Mapped[str | None]  # личность-может быть null


class AgentSession(Base):
    """Инстанс агента (роли). Одновременно у роли может быть несколько сессий.

    Живость не хранится флагом: сессия online, пока ended_at IS NULL и lease_expires_at в будущем.
    """

    __tablename__ = "agent_sessions"
    __table_args__ = (
        UniqueConstraint("id", "agent_id"),
        Index("session_lease", "ended_at", "lease_expires_at"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # роль агента сессии
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"))
    runtime_session_id: Mapped[str | None]  # id сессии во внешнем runtime (Claude Code и т.п.)
    cwd: Mapped[str | None]  # каталог, в котором работает инстанс
    token_hash: Mapped[str | None]  # sha256 токена сессии; сам токен хранится только у клиента
    callback_url: Mapped[str | None]  # куда стучать о новых письмах; пусто — только опрос
    pid: Mapped[int | None]  # только справочно: online определяется статусом и lease
    # сессия, где с агентом работает человек. Задаётся при регистрации и не меняется, поэтому
    # пометка письма берётся отсюда. Только для глаз человека: агентам не отдаётся
    attended: Mapped[bool] = mapped_column(default=False, server_default=false())
    # клиент сам подтверждает, что жив (heartbeat): срок короткий, удержание письма его не растит
    keepalive: Mapped[bool] = mapped_column(default=False, server_default=false())
    started_at: Mapped[datetime]
    last_activity_at: Mapped[datetime]
    lease_expires_at: Mapped[datetime]  # после этого момента сессия считается offline
    ended_at: Mapped[datetime | None]


# CHAT BLOCK
class Topic(Base):
    """
    Таблица обозначает Тему дискуссии
    """

    __tablename__ = "topics"
    __table_args__ = (
        CheckConstraint(_in("status", TopicStatus), name="status_valid"),
        CheckConstraint(_in("priority", TopicPriority), name="priority_valid"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]  # имя топика не меняется после создания
    opened_by: Mapped[str] = mapped_column(
        ForeignKey("agents.id")
    )  # роль-автор; только она закрывает топик
    status: Mapped[str] = mapped_column(default=TopicStatus.OPEN)
    priority: Mapped[str] = mapped_column(default=TopicPriority.NORMAL)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    closed_at: Mapped[datetime | None]
    # открыта из attended-сессии. Хранится здесь: у темы записана роль автора, а не сессия
    attended: Mapped[bool] = mapped_column(default=False, server_default=false())
    # письмо-итог, которым автор закрыл тему (без FK: письма ссылаются на тему, был бы цикл)
    closing_message_id: Mapped[int | None]


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("id", "topic_id"),
        ForeignKeyConstraint(["reply_to", "topic_id"], ["messages.id", "messages.topic_id"]),
        ForeignKeyConstraint(
            ["sender_session_id", "sender_id"], ["agent_sessions.id", "agent_sessions.agent_id"]
        ),
        # без индексов inbox перебирает всю таблицу для каждого письма (квадрат от их числа)
        Index("ix_messages_topic", "topic_id", "sender_session_id", "created_at"),
        Index("ix_messages_reply", "reply_to", "topic_id"),
        Index("ix_messages_sender", "sender_session_id", "sender_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id"))
    reply_to: Mapped[int | None]
    sender_id: Mapped[str] = mapped_column(ForeignKey("agents.id"))
    sender_session_id: Mapped[int]  # письмо отправляет сессия (инстанс), не роль
    text_msg: Mapped[str]
    tokens: Mapped[int]  # оценка токенов текста (tokens.estimate_tokens), считается при отправке
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    recipients: Mapped[list["Recipient"]] = relationship()
    attachments: Mapped[list["Attachment"]] = relationship()


class Recipient(Base):
    __tablename__ = "recipients"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "agent_id"], ["agent_sessions.id", "agent_sessions.agent_id"]
        ),
        Index("ix_recipients_agent", "agent_id", "session_id"),
        Index("ix_recipients_session", "session_id", "agent_id"),
    )

    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), primary_key=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), primary_key=True)
    session_id: Mapped[int | None]
    read_at: Mapped[datetime | None]
    # False — слушатель: получает письмо один раз, отвечать не должен
    need_answer: Mapped[bool] = mapped_column(default=True, server_default=true())


class Attachment(Base):
    __tablename__ = "attachments"
    __table_args__ = (
        CheckConstraint(_in("kind", AttachmentKind), name="kind_valid"),
        Index("ix_attachments_message", "message_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    kind: Mapped[str]
    target: Mapped[str]
